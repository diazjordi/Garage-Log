"""SQLite data layer: schema, migrations, validation and generic CRUD."""
import json
import os
import re
import sqlite3
from datetime import date
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'car',
    subtype TEXT,
    make TEXT, model TEXT, year INTEGER, vin TEXT,
    odometer REAL NOT NULL DEFAULT 0,
    notes TEXT,
    attributes TEXT NOT NULL DEFAULT '{}',
    photo TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    purchase_price REAL, purchase_date TEXT, purchase_odometer REAL,
    sale_price REAL, sale_date TEXT
);
CREATE TABLE IF NOT EXISTS service_entries (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    odometer REAL,
    task TEXT NOT NULL,
    cost REAL NOT NULL DEFAULT 0,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS fuel_entries (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    odometer REAL,
    volume REAL NOT NULL,
    cost REAL NOT NULL DEFAULT 0,
    full_tank INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
    task TEXT NOT NULL,
    interval_distance REAL,
    interval_days INTEGER,
    last_done_date TEXT,
    last_done_odometer REAL
);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned',
    notes TEXT
);
CREATE TABLE IF NOT EXISTS parts (
    id INTEGER PRIMARY KEY,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    part_number TEXT,
    category TEXT,
    status TEXT NOT NULL DEFAULT 'planned',
    quantity INTEGER NOT NULL DEFAULT 1,
    total_cost REAL NOT NULL DEFAULT 0,
    vendor TEXT,
    purchase_date TEXT,
    expected_date TEXT,
    supplier_url TEXT
);
CREATE TABLE IF NOT EXISTS manuals (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    category TEXT,
    filename TEXT,
    stored_name TEXT,
    text_status TEXT,
    page_count INTEGER
);
CREATE TABLE IF NOT EXISTS recurring_costs (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    category TEXT,
    amount REAL NOT NULL DEFAULT 0,
    frequency TEXT NOT NULL DEFAULT 'annual',
    interval_months INTEGER,
    next_due_date TEXT,
    end_date TEXT,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    category TEXT,
    description TEXT NOT NULL,
    amount REAL NOT NULL DEFAULT 0,
    notes TEXT,
    recurring_id INTEGER REFERENCES recurring_costs(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS key_dates (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'Other',
    title TEXT NOT NULL,
    date TEXT NOT NULL,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS supplies (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'Tool',
    category TEXT,
    quantity INTEGER NOT NULL DEFAULT 1,
    total_cost REAL NOT NULL DEFAULT 0,
    purchase_date TEXT,
    vendor TEXT,
    supplier_url TEXT,
    location TEXT,
    count_toward_vehicle INTEGER NOT NULL DEFAULT 0,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS inspiration (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'photo',
    title TEXT NOT NULL,
    notes TEXT,
    source_url TEXT,
    filename TEXT,
    stored_name TEXT,
    added_on TEXT
);
"""

# Whitelist of client-writable columns per table (also the set of valid table names).
COLUMNS = {
    "vehicles": ["name", "type", "subtype", "make", "model", "year", "vin", "odometer", "notes", "attributes",
                 "status", "purchase_price", "purchase_date", "purchase_odometer", "sale_price", "sale_date"],
    "service_entries": ["vehicle_id", "date", "odometer", "task", "cost", "notes"],
    "fuel_entries": ["vehicle_id", "date", "odometer", "volume", "cost", "full_tank"],
    "reminders": ["vehicle_id", "task", "interval_distance", "interval_days", "last_done_date", "last_done_odometer"],
    "projects": ["vehicle_id", "name", "status", "notes"],
    "parts": ["project_id", "vehicle_id", "name", "part_number", "category", "status", "quantity", "total_cost",
              "vendor", "purchase_date", "expected_date", "supplier_url"],
    "manuals": ["vehicle_id", "title", "category", "filename", "stored_name"],
    "recurring_costs": ["vehicle_id", "name", "category", "amount", "frequency", "interval_months",
                        "next_due_date", "end_date", "notes"],
    "expenses": ["vehicle_id", "date", "category", "description", "amount", "notes", "recurring_id"],
    "key_dates": ["vehicle_id", "kind", "title", "date", "notes"],
    "supplies": ["vehicle_id", "name", "kind", "category", "quantity", "total_cost", "purchase_date", "vendor",
                 "supplier_url", "location", "count_toward_vehicle", "notes"],
    "inspiration": ["kind", "title", "notes", "source_url", "filename", "stored_name", "added_on"],
}
ORDER = {
    "service_entries": "date DESC, id DESC",
    "fuel_entries": "date DESC, id DESC",
    "expenses": "date DESC, id DESC",
    "key_dates": "date, id",
    "recurring_costs": "next_due_date IS NULL, next_due_date, id",
    "supplies": "purchase_date DESC, id DESC",
    "inspiration": "id DESC",
}
ODOMETER_TABLES = {"service_entries", "fuel_entries"}

# Columns added after the first release: (table -> {column: declaration}).
NEW_COLUMNS = {
    "vehicles": {"subtype": "TEXT", "photo": "TEXT", "status": "TEXT NOT NULL DEFAULT 'active'",
                 "purchase_price": "REAL", "purchase_date": "TEXT", "purchase_odometer": "REAL",
                 "sale_price": "REAL", "sale_date": "TEXT"},
    "parts": {"category": "TEXT", "vendor": "TEXT", "purchase_date": "TEXT", "expected_date": "TEXT"},
    "manuals": {"text_status": "TEXT", "page_count": "INTEGER"},
}

# Allowed values (single source of truth, also served to the UI).
VEHICLE_TYPES = {
    "car": ["Sedan", "SUV", "Truck", "Wagon", "Coupe"],
    "motorcycle": ["Street", "ADV", "Cruiser", "Touring"],
}
VEHICLE_STATUSES = ["active", "sold"]
PART_STATUSES = ["planned", "ordered", "on_hand", "installed"]  # planned = future expected purchase
PART_CATEGORIES = ["Engine", "Drivetrain", "Suspension", "Brakes", "Wheels & Tires", "Electrical", "Lighting",
                   "Audio & Electronics", "Interior", "Exterior & Body", "Exhaust", "Intake & Fuel", "Cooling",
                   "Maintenance", "Tools & Shop", "Other"]
EXPENSE_CATEGORIES = ["Insurance", "Registration", "Inspection & Emissions", "Loan & Financing",
                      "Storage & Parking", "Membership", "Taxes", "Tolls", "Tickets & Fines",
                      "Cleaning & Detailing", "Accessories", "Other"]
FREQUENCIES = ["weekly", "monthly", "quarterly", "semiannual", "annual", "custom"]
KEY_DATE_KINDS = ["Warranty", "Inspection", "Registration", "Insurance", "Other"]
SUPPLY_KINDS = ["Tool", "Equipment", "Consumable"]
INSPIRATION_KINDS = ["photo"]   # room to grow: "video_link", "video"

DATE_FIELDS = {
    "vehicles": ["purchase_date", "sale_date"], "service_entries": ["date"], "fuel_entries": ["date"],
    "reminders": ["last_done_date"], "parts": ["purchase_date", "expected_date"], "expenses": ["date"],
    "recurring_costs": ["next_due_date", "end_date"], "key_dates": ["date"], "supplies": ["purchase_date"], "inspiration": ["added_on"],
}
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_READY = set()


# ---------------------------------------------------------------- validation

def _validate_vehicle(row, creating):
    if "type" in row or "subtype" in row:
        t, s = row.get("type"), row.get("subtype")
        if t not in VEHICLE_TYPES or s not in VEHICLE_TYPES[t]:
            raise ValueError(f"invalid vehicle type/subtype: {t!r}/{s!r}")
    if "status" in row and row["status"] not in VEHICLE_STATUSES:
        raise ValueError(f"invalid vehicle status: {row['status']!r}")


def _check_quantity(row):
    q = row.get("quantity")
    if "quantity" in row and (not isinstance(q, int) or isinstance(q, bool) or q < 1):
        raise ValueError("quantity must be a whole number, 1 or more")


def _check_url(row, key="supplier_url"):
    if row.get(key) and not re.match(r"^https?://", row[key], re.I):
        raise ValueError(f"{key} must start with http:// or https://")


def _validate_inspiration(row, creating):
    if "kind" in row and row["kind"] not in INSPIRATION_KINDS:
        raise ValueError(f"invalid kind: {row['kind']!r}")
    _check_url(row, "source_url")


def _validate_supply(row, creating):
    if "kind" in row and row["kind"] not in SUPPLY_KINDS:
        raise ValueError(f"invalid kind: {row['kind']!r}")
    if row.get("category") is not None and row["category"] not in PART_CATEGORIES:
        raise ValueError(f"invalid category: {row['category']!r}")
    _check_quantity(row)
    _check_url(row)


def _validate_part(row, creating):
    _check_quantity(row)
    if "status" in row and row["status"] not in PART_STATUSES:
        raise ValueError(f"invalid part status: {row['status']!r}")
    if row.get("category") is not None and row["category"] not in PART_CATEGORIES:
        raise ValueError(f"invalid part category: {row['category']!r}")
    _check_url(row)


def _validate_expense(row, creating):
    if row.get("category") is not None and row["category"] not in EXPENSE_CATEGORIES:
        raise ValueError(f"invalid category: {row['category']!r}")


def _validate_recurring(row, creating):
    _validate_expense(row, creating)
    if "frequency" in row and row["frequency"] not in FREQUENCIES:
        raise ValueError(f"invalid frequency: {row['frequency']!r}")
    months = row.get("interval_months")
    if months is not None and (not isinstance(months, int) or isinstance(months, bool) or months < 1):
        raise ValueError("interval_months must be a whole number of months, 1 or more")
    if row.get("frequency") == "custom" and (creating or "interval_months" in row) and not months:
        raise ValueError("custom frequency needs interval_months")


def _validate_key_date(row, creating):
    if "kind" in row and row["kind"] not in KEY_DATE_KINDS:
        raise ValueError(f"invalid kind: {row['kind']!r}")


_VALIDATORS = {"vehicles": _validate_vehicle, "parts": _validate_part, "expenses": _validate_expense,
               "recurring_costs": _validate_recurring, "key_dates": _validate_key_date,
               "supplies": _validate_supply, "inspiration": _validate_inspiration}


def _validate(table, row, creating):
    for f in DATE_FIELDS.get(table, []):
        v = row.get(f)
        if v is not None:
            try:
                if not isinstance(v, str) or not _ISO.match(v):
                    raise ValueError
                date.fromisoformat(v)
            except ValueError:
                raise ValueError(f"{f} must be a date like 2026-01-31") from None
    if table in _VALIDATORS:
        _VALIDATORS[table](row, creating)


# ---------------------------------------------------------------- connection and migrations

def _columns(conn, table):
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def _migrate(conn):
    """Upgrade databases created by earlier versions."""
    had_subtype = "subtype" in _columns(conn, "vehicles")
    part_cols = _columns(conn, "parts")
    if "total_cost" not in part_cols:   # earlier versions stored a per-unit cost
        conn.execute("ALTER TABLE parts ADD COLUMN total_cost REAL NOT NULL DEFAULT 0")
        if "cost" in part_cols:
            conn.execute("UPDATE parts SET total_cost = cost * quantity")
    for table, cols in NEW_COLUMNS.items():
        have = _columns(conn, table)
        for col, decl in cols.items():
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    if not had_subtype:
        conn.execute("UPDATE vehicles SET type = 'car', subtype = 'Truck' WHERE lower(type) = 'truck'")
    conn.execute("UPDATE parts SET status = 'planned' WHERE status = 'wishlist'")
    try:  # full-text index for manuals; skipped silently if this SQLite build lacks FTS5
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS manual_fts USING fts5(manual_id UNINDEXED, page UNINDEXED, text)")
    except sqlite3.OperationalError:
        pass
    conn.commit()


def connect(path=None):
    path = Path(path) if path else DATA_DIR / "tracker.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    # FastAPI may set up a dependency in one worker thread and run the endpoint in another.
    # Each request owns its own connection and uses it serially, so this is safe.
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) not in _READY:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _migrate(conn)
        _READY.add(str(path))
    return conn


# ---------------------------------------------------------------- CRUD

def _row(r):
    d = dict(r)
    if "attributes" in d:
        try:
            d["attributes"] = json.loads(d["attributes"] or "{}")
        except ValueError:
            d["attributes"] = {}
    return d


def _clean(table, data):
    if table not in COLUMNS:
        raise KeyError(f"unknown table: {table}")
    out = {k: v for k, v in data.items() if k in COLUMNS[table]}
    if "attributes" in out and not isinstance(out["attributes"], str):
        out["attributes"] = json.dumps(out["attributes"] or {})
    return {k: (None if v == "" else v) for k, v in out.items()}


def _bump_odometer(conn, vehicle_id, odometer):
    """Keep the vehicle's odometer at the highest reading logged against it."""
    if vehicle_id is not None and odometer is not None:
        conn.execute("UPDATE vehicles SET odometer = ? WHERE id = ? AND odometer < ?",
                     (odometer, vehicle_id, odometer))


def get(conn, table, row_id):
    _clean(table, {})
    r = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    return _row(r) if r else None


def list_rows(conn, table, vehicle_id=None):
    _clean(table, {})
    sql, args = f"SELECT * FROM {table}", []
    if vehicle_id is not None and "vehicle_id" in COLUMNS[table]:
        sql += " WHERE vehicle_id = ?"
        args.append(vehicle_id)
    sql += " ORDER BY " + ORDER.get(table, "id")
    return [_row(r) for r in conn.execute(sql, args)]


def insert(conn, table, data):
    # Drop empty values so column defaults apply; required columns still fail NOT NULL.
    row = {k: v for k, v in _clean(table, data).items() if v is not None}
    if not row:
        raise ValueError("no valid fields supplied")
    if table == "parts":
        row.setdefault("status", "planned")
    _validate(table, row, True)
    marks = ", ".join("?" * len(row))
    cur = conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})", list(row.values()))
    if table in ODOMETER_TABLES:
        _bump_odometer(conn, row.get("vehicle_id"), row.get("odometer"))
    conn.commit()
    return get(conn, table, cur.lastrowid)


def update(conn, table, row_id, data):
    row = _clean(table, data)
    if not row:
        return get(conn, table, row_id)
    _validate(table, row, False)
    sets = ", ".join(f"{k} = ?" for k in row)
    cur = conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", [*row.values(), row_id])
    if cur.rowcount == 0:
        return None
    current = get(conn, table, row_id)
    if table in ODOMETER_TABLES:
        _bump_odometer(conn, current["vehicle_id"], current["odometer"])
    conn.commit()
    return current


def set_photo(conn, vehicle_id, filename):
    """Set (or clear, with None) a vehicle's photo file. Returns the previous filename."""
    row = conn.execute("SELECT photo FROM vehicles WHERE id = ?", (vehicle_id,)).fetchone()
    if row is None:
        return None
    conn.execute("UPDATE vehicles SET photo = ? WHERE id = ?", (filename, vehicle_id))
    conn.commit()
    return row["photo"]


def set_manual_index(conn, manual_id, status, page_count=None):
    conn.execute("UPDATE manuals SET text_status = ?, page_count = ? WHERE id = ?", (status, page_count, manual_id))
    conn.commit()


def delete(conn, table, row_id):
    _clean(table, {})
    cur = conn.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
    if table == "manuals" and cur.rowcount:
        try:
            conn.execute("DELETE FROM manual_fts WHERE manual_id = ?", (row_id,))
        except sqlite3.OperationalError:
            pass
    conn.commit()
    return cur.rowcount > 0
