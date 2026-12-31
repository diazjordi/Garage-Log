"""FastAPI app: JSON API plus the static single-page UI."""
import asyncio
import mimetypes
import os
import sqlite3
import tempfile
import uuid
from datetime import date
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import catalog, db, logic, manuals, notify

MAX_UPLOAD = int(os.environ.get("MAX_UPLOAD_MB", "500")) * 1024 * 1024
ALLOWED_EXT = {".pdf", ".epub", ".png", ".jpg", ".jpeg", ".webp", ".txt"}
MANUAL_EDITABLE = ("title", "category", "vehicle_id")
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}
MAX_PHOTO = 10 * 1024 * 1024
INSPIRATION_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_INSPIRATION = int(os.environ.get("INSPIRATION_MAX_MB", "25")) * 1024 * 1024
INSPIRATION_EDITABLE = ("title", "notes", "source_url")


def manual_dir() -> Path:
    return db.DATA_DIR / "manuals"


def photo_dir() -> Path:
    return db.DATA_DIR / "photos"


def inspiration_dir() -> Path:
    return db.DATA_DIR / "inspiration"


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def write(fn, *args):
    """Run a write and turn validation/constraint failures into HTTP 422."""
    try:
        return fn(*args)
    except (sqlite3.IntegrityError, ValueError) as exc:
        raise HTTPException(422, f"invalid data: {exc}")


def index_in_background(manual_id: int, path: str):
    conn = db.connect()
    try:
        manuals.index_manual(conn, manual_id, path)
    finally:
        conn.close()


async def notify_loop():
    hours = float(os.environ.get("NOTIFY_INTERVAL_HOURS", "24"))
    while True:
        try:
            await asyncio.to_thread(notify.run_once, os.environ["NTFY_URL"])
        except Exception as exc:  # keep the loop alive if the notifier is unreachable
            print(f"notification failed: {exc}")
        await asyncio.sleep(hours * 3600)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(notify_loop()) if os.environ.get("NTFY_URL") else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="GarageLog", lifespan=lifespan)


# --- Specific routes first: they must be registered before the generic /api/{table} ones. ---

@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/config")
def config():
    return {"distance_unit": os.environ.get("DISTANCE_UNIT", "mi"),
            "volume_unit": os.environ.get("VOLUME_UNIT", "gal"),
            "currency": os.environ.get("CURRENCY_SYMBOL", "$")}


@app.get("/api/options")
def options():
    return {"vehicle_types": db.VEHICLE_TYPES, "vehicle_statuses": db.VEHICLE_STATUSES,
            "part_categories": db.PART_CATEGORIES, "part_statuses": db.PART_STATUSES,
            "expense_categories": db.EXPENSE_CATEGORIES, "frequencies": db.FREQUENCIES,
            "key_date_kinds": db.KEY_DATE_KINDS, "supply_kinds": db.SUPPLY_KINDS, "inspiration_kinds": db.INSPIRATION_KINDS}


@app.get("/api/catalog")
def vehicle_catalog():
    return catalog.load_catalog()


@app.get("/api/dashboard")
def dashboard(conn=Depends(get_conn)):
    return logic.dashboard(conn)


@app.get("/api/export/json")
def export_json(conn=Depends(get_conn)):
    return logic.export_all(conn)


@app.get("/api/export/csv")
def export_csv(conn=Depends(get_conn)):
    return Response(logic.export_csv_zip(conn), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="garagelog-csv.zip"'})


@app.get("/api/backup")
def backup(conn=Depends(get_conn)):
    """Download a consistent SQLite snapshot (manuals and photos are files and need copying separately)."""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    logic.backup_to(conn, tmp)
    return FileResponse(tmp, media_type="application/x-sqlite3", filename="garagelog-backup.db",
                        background=BackgroundTask(os.unlink, tmp))


@app.get("/api/vehicles/{vehicle_id}/fuel-economy")
def fuel_economy(vehicle_id: int, conn=Depends(get_conn)):
    if not db.get(conn, "vehicles", vehicle_id):
        raise HTTPException(404, "vehicle not found")
    return logic.fuel_economy(db.list_rows(conn, "fuel_entries", vehicle_id))


@app.post("/api/vehicles/{vehicle_id}/photo")
def upload_photo(vehicle_id: int, file: UploadFile = File(...), conn=Depends(get_conn)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in PHOTO_EXT:
        raise HTTPException(415, f"unsupported image type; allowed: {', '.join(sorted(PHOTO_EXT))}")
    if not db.get(conn, "vehicles", vehicle_id):
        raise HTTPException(404, "vehicle not found")
    data = file.file.read(MAX_PHOTO + 1)
    if len(data) > MAX_PHOTO:
        raise HTTPException(413, "photo is larger than 10 MB")
    photo_dir().mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{ext}"
    (photo_dir() / stored).write_bytes(data)
    old = db.set_photo(conn, vehicle_id, stored)
    if old:
        (photo_dir() / Path(old).name).unlink(missing_ok=True)
    return db.get(conn, "vehicles", vehicle_id)


@app.get("/api/vehicles/{vehicle_id}/photo")
def get_photo(vehicle_id: int, conn=Depends(get_conn)):
    v = db.get(conn, "vehicles", vehicle_id)
    path = photo_dir() / Path(v["photo"]).name if v and v["photo"] else None
    if not path or not path.is_file():
        raise HTTPException(404, "no photo")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.delete("/api/vehicles/{vehicle_id}/photo", status_code=204)
def delete_photo(vehicle_id: int, conn=Depends(get_conn)):
    if not db.get(conn, "vehicles", vehicle_id):
        raise HTTPException(404, "vehicle not found")
    old = db.set_photo(conn, vehicle_id, None)
    if old:
        (photo_dir() / Path(old).name).unlink(missing_ok=True)
    return Response(status_code=204)


@app.post("/api/inspiration/upload", status_code=201)
def upload_inspiration(title: str = Form(""), notes: str = Form(""), source_url: str = Form(""),
                       file: UploadFile = File(...), conn=Depends(get_conn)):
    name = Path(file.filename or "").name
    ext = Path(name).suffix.lower()
    if ext not in INSPIRATION_EXT:
        raise HTTPException(415, f"unsupported image type; allowed: {', '.join(sorted(INSPIRATION_EXT))}")
    data = file.file.read(MAX_INSPIRATION + 1)
    if len(data) > MAX_INSPIRATION:
        raise HTTPException(413, f"image is larger than {MAX_INSPIRATION // 1024 // 1024} MB")
    inspiration_dir().mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{ext}"
    dest = inspiration_dir() / stored
    dest.write_bytes(data)
    try:
        return write(db.insert, conn, "inspiration", {
            "title": title.strip() or Path(name).stem or "Untitled", "notes": notes, "source_url": source_url,
            "filename": name, "stored_name": stored, "added_on": date.today().isoformat()})
    except BaseException:
        dest.unlink(missing_ok=True)   # don't leave an orphan file when the row was rejected
        raise


@app.get("/api/inspiration/{item_id}/file")
def inspiration_file(item_id: int, conn=Depends(get_conn)):
    item = db.get(conn, "inspiration", item_id)
    path = inspiration_dir() / Path(item["stored_name"] or "").name if item else None
    if not path or not path.is_file():
        raise HTTPException(404, "image not found")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.post("/api/reminders/{reminder_id}/complete")
def complete_reminder(reminder_id: int, body: dict | None = Body(default=None), conn=Depends(get_conn)):
    body = body or {}
    result = write(logic.complete_reminder, conn, reminder_id, body.get("date"), body.get("odometer"),
                   body.get("cost") or 0, body.get("notes"))
    if not result:
        raise HTTPException(404, "reminder not found")
    return result


@app.post("/api/recurring_costs/{recurring_id}/pay")
def pay_recurring(recurring_id: int, body: dict | None = Body(default=None), conn=Depends(get_conn)):
    body = body or {}
    result = write(logic.mark_paid, conn, recurring_id, body.get("date"), body.get("amount"))
    if not result:
        raise HTTPException(404, "recurring cost not found")
    return result


@app.get("/api/manuals/search")
def search_manuals(q: str = "", conn=Depends(get_conn)):
    try:
        return manuals.search(conn, q)
    except sqlite3.OperationalError:
        raise HTTPException(501, "full-text search is not available in this SQLite build")


@app.post("/api/manuals/upload", status_code=201)
def upload_manual(background: BackgroundTasks, title: str = Form(...), category: str = Form(""),
                  vehicle_id: int | None = Form(None), file: UploadFile = File(...), conn=Depends(get_conn)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(415, f"unsupported file type; allowed: {', '.join(sorted(ALLOWED_EXT))}")
    if vehicle_id is not None and not db.get(conn, "vehicles", vehicle_id):
        raise HTTPException(404, "vehicle not found")
    manual_dir().mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{ext}"
    dest, size = manual_dir() / stored, 0
    try:
        with open(dest, "wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, f"file exceeds the {MAX_UPLOAD // 1024 // 1024} MB limit")
                out.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    row = db.insert(conn, "manuals", {"vehicle_id": vehicle_id, "title": title, "category": category,
                                      "filename": Path(file.filename).name, "stored_name": stored})
    searchable = ext in manuals.INDEXABLE
    db.set_manual_index(conn, row["id"], "pending" if searchable else "skipped")
    if searchable:
        background.add_task(index_in_background, row["id"], str(dest))
    return db.get(conn, "manuals", row["id"])


@app.post("/api/manuals/{manual_id}/reindex")
def reindex_manual(manual_id: int, background: BackgroundTasks, conn=Depends(get_conn)):
    m = db.get(conn, "manuals", manual_id)
    path = manual_dir() / Path(m["stored_name"] or "").name if m else None
    if not m or not path or not path.is_file():
        raise HTTPException(404, "manual file not found")
    if path.suffix.lower() not in manuals.INDEXABLE:
        db.set_manual_index(conn, manual_id, "skipped")
    else:
        db.set_manual_index(conn, manual_id, "pending")
        background.add_task(index_in_background, manual_id, str(path))
    return db.get(conn, "manuals", manual_id)


@app.get("/api/manuals/{manual_id}/file")
def manual_file(manual_id: int, conn=Depends(get_conn)):
    m = db.get(conn, "manuals", manual_id)
    if not m or not m["stored_name"]:
        raise HTTPException(404, "manual not found")
    path = manual_dir() / Path(m["stored_name"]).name  # .name guards against path tricks
    if not path.is_file():
        raise HTTPException(404, "file missing on disk")
    media = mimetypes.guess_type(m["filename"] or path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media, filename=m["filename"], content_disposition_type="inline")


# --- Generic CRUD for every table in db.COLUMNS ---

def known(table: str) -> str:
    if table not in db.COLUMNS:
        raise HTTPException(404, "unknown resource")
    return table


@app.get("/api/{table}")
def list_rows(table: str, vehicle_id: int | None = None, conn=Depends(get_conn)):
    known(table)
    if table == "reminders":
        return logic.reminders_with_status(conn, vehicle_id)
    if table == "recurring_costs":
        return logic.recurring_with_status(conn, vehicle_id)
    if table == "key_dates":
        return logic.key_dates_with_status(conn, vehicle_id)
    return db.list_rows(conn, table, vehicle_id)


@app.get("/api/{table}/{row_id}")
def get_row(table: str, row_id: int, conn=Depends(get_conn)):
    row = db.get(conn, known(table), row_id)
    if not row:
        raise HTTPException(404, "not found")
    return row


@app.post("/api/{table}", status_code=201)
def create_row(table: str, body: dict = Body(...), conn=Depends(get_conn)):
    if known(table) == "manuals":
        raise HTTPException(405, "use POST /api/manuals/upload")
    if table == "inspiration":
        raise HTTPException(405, "use POST /api/inspiration/upload")
    return write(db.insert, conn, table, body)


@app.put("/api/{table}/{row_id}")
def update_row(table: str, row_id: int, body: dict = Body(...), conn=Depends(get_conn)):
    if known(table) == "manuals":  # never let clients repoint stored files
        body = {k: v for k, v in body.items() if k in MANUAL_EDITABLE}
    if table == "inspiration":
        body = {k: v for k, v in body.items() if k in INSPIRATION_EDITABLE}
    row = write(db.update, conn, table, row_id, body)
    if not row:
        raise HTTPException(404, "not found")
    return row


@app.delete("/api/{table}/{row_id}", status_code=204)
def delete_row(table: str, row_id: int, conn=Depends(get_conn)):
    known(table)
    manual = db.get(conn, "manuals", row_id) if table == "manuals" else None
    vehicle = db.get(conn, "vehicles", row_id) if table == "vehicles" else None
    picture = db.get(conn, "inspiration", row_id) if table == "inspiration" else None
    if not db.delete(conn, table, row_id):
        raise HTTPException(404, "not found")
    if vehicle and vehicle["photo"]:
        (photo_dir() / Path(vehicle["photo"]).name).unlink(missing_ok=True)
    if manual and manual["stored_name"]:
        (manual_dir() / Path(manual["stored_name"]).name).unlink(missing_ok=True)
    if picture and picture["stored_name"]:
        (inspiration_dir() / Path(picture["stored_name"]).name).unlink(missing_ok=True)
    return Response(status_code=204)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
