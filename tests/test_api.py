import io
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from app import db, main
    HAVE_API = True
except ImportError:  # dev dependencies not installed
    HAVE_API = False

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")


def make_pdf(text):
    """Build a one-page PDF containing the given text, without any PDF library."""
    stream = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return out


@unittest.skipUnless(HAVE_API, "install requirements-dev.txt to run API tests")
class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_dir, db.DATA_DIR = db.DATA_DIR, Path(self.tmp.name)
        self.client = TestClient(main.app)
        r = self.client.post("/api/vehicles", json={"name": "Himalayan", "type": "motorcycle", "subtype": "ADV",
                                                    "make": "Royal Enfield", "odometer": 1000})
        self.vid = r.json()["id"]

    def tearDown(self):
        db.DATA_DIR = self.old_dir
        self.tmp.cleanup()

    def post(self, path, **body):
        return self.client.post(f"/api/{path}", json=body)

    def test_basics_and_static_ui(self):
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})
        self.assertEqual(self.client.get("/api/config").json()["distance_unit"], "mi")
        o = self.client.get("/api/options").json()
        self.assertIn("Suspension", o["part_categories"])
        self.assertEqual(o["vehicle_types"]["motorcycle"], ["Street", "ADV", "Cruiser", "Touring"])
        self.assertIn("Insurance", o["expense_categories"])
        self.assertEqual(o["vehicle_statuses"], ["active", "sold"])
        self.assertEqual(o["supply_kinds"], ["Tool", "Equipment", "Consumable"])
        self.assertIn("Toyota", self.client.get("/api/catalog").json()["car"])
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("GarageLog", page.text)

    def test_crud_and_validation_errors(self):
        r = self.post("vehicles", name="Truck", type="car", subtype="Truck", purchase_price=25000,
                      purchase_date="2025-01-15", purchase_odometer=12000)
        self.assertEqual(r.status_code, 201)
        vid = r.json()["id"]
        self.assertEqual(self.client.put(f"/api/vehicles/{vid}", json={"status": "sold", "sale_price": 20000}).json()["status"], "sold")
        self.assertEqual(self.post("vehicles", name="Bad", type="car", subtype="Cruiser").status_code, 422)
        self.assertEqual(self.post("service_entries", vehicle_id=vid, date="05/01/2026", task="x").status_code, 422)
        self.assertEqual(self.post("service_entries", vehicle_id=vid, date="2026-01-01").status_code, 422)
        self.assertEqual(self.post("parts", name="x", supplier_url="javascript:alert(1)").status_code, 422)
        self.assertEqual(self.post("nonsense", name="x").status_code, 404)
        self.assertEqual(self.client.get("/api/vehicles/9999").status_code, 404)
        self.assertEqual(self.client.put("/api/vehicles/9999", json={"name": "x"}).status_code, 404)
        self.assertEqual(self.client.delete("/api/vehicles/9999").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/vehicles/{vid}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/vehicles/{vid}").status_code, 404)

    def test_service_fuel_and_economy(self):
        for odo, vol in [(1000, 5), (1200, 4), (1400, 4)]:
            self.assertEqual(self.post("fuel_entries", vehicle_id=self.vid, date="2026-01-01", odometer=odo, volume=vol).status_code, 201)
        eco = self.client.get(f"/api/vehicles/{self.vid}/fuel-economy").json()
        self.assertEqual([round(e["economy"], 1) for e in eco], [50.0, 50.0])
        self.assertEqual(self.client.get("/api/vehicles/999/fuel-economy").status_code, 404)
        self.assertEqual(self.client.get(f"/api/fuel_entries?vehicle_id={self.vid}").json()[0]["odometer"], 1400)

    def test_reminders_complete(self):
        rid = self.post("reminders", vehicle_id=self.vid, task="Chain lube", interval_distance=500,
                        last_done_odometer=0).json()["id"]
        listed = self.client.get(f"/api/reminders?vehicle_id={self.vid}").json()
        self.assertEqual(listed[0]["status"], "overdue")
        done = self.client.post(f"/api/reminders/{rid}/complete", json={"odometer": 1000, "cost": 5}).json()
        self.assertEqual(done["reminder"]["last_done_odometer"], 1000)
        self.assertEqual(self.client.get("/api/reminders").json()[0]["status"], "due_soon")  # next due at 1500
        self.client.put(f"/api/reminders/{rid}", json={"interval_distance": 5000})
        self.assertEqual(self.client.get("/api/reminders").json()[0]["status"], "ok")
        self.assertEqual(self.client.post("/api/reminders/999/complete", json={}).status_code, 404)
        self.assertEqual(self.client.post(f"/api/reminders/{rid}/complete").status_code, 200)  # body optional

    def test_recurring_costs_flow(self):
        due = (date.today() + timedelta(days=5)).isoformat()
        rid = self.post("recurring_costs", vehicle_id=self.vid, name="Insurance", category="Insurance",
                        amount=300, frequency="quarterly", next_due_date=due).json()["id"]
        row = self.client.get("/api/recurring_costs").json()[0]
        self.assertEqual((row["annual_cost"], row["status"]), (1200, "due_soon"))
        self.assertEqual(self.post("recurring_costs", name="x", frequency="custom").status_code, 422)
        paid = self.client.post(f"/api/recurring_costs/{rid}/pay", json={"amount": 310}).json()
        self.assertEqual(paid["expense"]["amount"], 310)
        self.assertGreater(paid["recurring"]["next_due_date"], due)
        self.assertEqual(len(self.client.get(f"/api/expenses?vehicle_id={self.vid}").json()), 1)
        self.assertEqual(self.client.post("/api/recurring_costs/999/pay").status_code, 404)
        d = self.client.get("/api/dashboard").json()
        self.assertEqual(d["garage"]["annual_recurring"], 1200)
        self.assertEqual(d["vehicles"][0]["ownership"]["running"], 310)

    def test_parts_total_cost_and_supplies(self):
        p = self.post("parts", name="Spark plugs", quantity=4, total_cost=100)
        self.assertEqual((p.status_code, p.json()["total_cost"]), (201, 100))
        self.assertEqual(self.post("parts", name="x", quantity=0).status_code, 422)
        s = self.post("supplies", name="Heat-shrink connectors", kind="Consumable", category="Electrical",
                      quantity=100, total_cost=25, vehicle_id=self.vid, count_toward_vehicle=1, location="Drawer 3")
        self.assertEqual(s.status_code, 201, s.text)
        self.assertEqual(self.post("supplies", name="x", kind="Gadget").status_code, 422)
        self.assertEqual(len(self.client.get(f"/api/supplies?vehicle_id={self.vid}").json()), 1)
        dash = self.client.get("/api/dashboard").json()
        self.assertEqual(dash["garage"]["supplies_total"], 25)
        self.assertEqual(dash["vehicles"][0]["ownership"]["running"], 25)
        self.assertEqual(self.client.delete(f"/api/supplies/{s.json()['id']}").status_code, 204)

    def test_key_dates_and_dashboard_upcoming(self):
        self.post("key_dates", vehicle_id=self.vid, kind="Warranty", title="Factory", date="2020-01-01")
        self.assertEqual(self.client.get("/api/key_dates").json()[0]["status"], "expired")
        up = self.client.get("/api/dashboard").json()["upcoming"]
        self.assertEqual((up[0]["kind"], up[0]["status"]), ("date", "expired"))
        self.assertEqual(self.post("key_dates", vehicle_id=self.vid, kind="Lunch", title="x", date="2030-01-01").status_code, 422)

    def test_manual_upload_index_search_and_delete(self):
        pdf = make_pdf("Rear axle nut torque 110 Nm")
        r = self.client.post("/api/manuals/upload", data={"title": "Workshop", "category": "Service", "vehicle_id": self.vid},
                             files={"file": ("shop.pdf", pdf, "application/pdf")})
        self.assertEqual(r.status_code, 201, r.text)
        mid = r.json()["id"]
        self.assertEqual(r.json()["text_status"], "pending")      # indexing runs after the response
        row = self.client.get(f"/api/manuals/{mid}").json()
        self.assertEqual((row["text_status"], row["page_count"]), ("indexed", 1))
        hits = self.client.get("/api/manuals/search", params={"q": "axle torq"}).json()
        self.assertEqual((hits[0]["manual_id"], hits[0]["page"], hits[0]["title"]), (mid, 1, "Workshop"))
        self.assertIn("\x01", hits[0]["snippet"])
        self.assertEqual(self.client.get("/api/manuals/search", params={"q": "zzzzzz"}).json(), [])
        self.assertEqual(self.client.get("/api/manuals/search", params={"q": "  "}).json(), [])
        self.assertEqual(self.client.get("/api/manuals/search", params={"q": '"; DROP TABLE x --'}).status_code, 200)
        f = self.client.get(f"/api/manuals/{mid}/file")
        self.assertEqual((f.status_code, f.headers["content-type"]), (200, "application/pdf"))
        self.assertTrue(f.headers["content-disposition"].startswith("inline"))
        # clients can't repoint the stored file or rename it on disk
        upd = self.client.put(f"/api/manuals/{mid}", json={"title": "Renamed", "stored_name": "../../etc/passwd"}).json()
        self.assertEqual(upd["title"], "Renamed")
        self.assertNotIn("..", upd["stored_name"])
        self.assertEqual(self.post("manuals", title="x").status_code, 405)
        # reindex, then delete removes the file and the search rows
        self.assertEqual(self.client.post(f"/api/manuals/{mid}/reindex").json()["text_status"], "pending")
        self.assertEqual(self.client.get(f"/api/manuals/{mid}").json()["text_status"], "indexed")
        self.assertEqual(self.client.delete(f"/api/manuals/{mid}").status_code, 204)
        self.assertEqual(list((Path(self.tmp.name) / "manuals").iterdir()), [])
        self.assertEqual(self.client.get("/api/manuals/search", params={"q": "axle"}).json(), [])

    def test_manual_upload_edge_cases(self):
        up = lambda name, data, **form: self.client.post("/api/manuals/upload", data={"title": "T", **form},
                                                         files={"file": (name, data, "application/octet-stream")})
        status = lambda r: self.client.get(f"/api/manuals/{r.json()['id']}").json()["text_status"]
        self.assertEqual(status(up("notes.txt", b"valve clearance is 0.10 mm")), "indexed")
        self.assertEqual(status(up("book.epub", b"x")), "skipped")
        self.assertEqual(status(up("scan.pdf", make_pdf(""))), "no_text")
        self.assertEqual(status(up("broken.pdf", b"not really a pdf")), "failed")
        self.assertEqual(up("virus.exe", b"x").status_code, 415)
        self.assertEqual(up("a.txt", b"x", vehicle_id="999").status_code, 404)
        self.assertEqual(self.client.get("/api/manuals/search", params={"q": "clearance"}).json()[0]["page"], 1)
        old = main.MAX_UPLOAD
        main.MAX_UPLOAD = 10
        try:
            self.assertEqual(up("big.txt", b"x" * 50).status_code, 413)
        finally:
            main.MAX_UPLOAD = old
        files = list((Path(self.tmp.name) / "manuals").iterdir())
        self.assertEqual(len(files), 4)  # the rejected upload left nothing behind

    def test_photo_upload_replace_delete(self):
        self.assertEqual(self.client.get(f"/api/vehicles/{self.vid}/photo").status_code, 404)
        up = lambda name, data: self.client.post(f"/api/vehicles/{self.vid}/photo", files={"file": (name, data, "image/png")})
        first = up("p.png", PNG)
        self.assertEqual(first.status_code, 200, first.text)
        got = self.client.get(f"/api/vehicles/{self.vid}/photo")
        self.assertEqual((got.status_code, got.content[:4]), (200, b"\x89PNG"))
        up("p2.png", PNG)
        self.assertEqual(len(list((Path(self.tmp.name) / "photos").iterdir())), 1)  # old one removed
        self.assertEqual(up("p.gif", b"GIF89a").status_code, 415)
        self.assertEqual(self.client.post("/api/vehicles/999/photo", files={"file": ("p.png", PNG, "image/png")}).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/vehicles/{self.vid}/photo").status_code, 204)
        self.assertEqual(list((Path(self.tmp.name) / "photos").iterdir()), [])
        up("p.png", PNG)
        self.client.delete(f"/api/vehicles/{self.vid}")
        self.assertEqual(list((Path(self.tmp.name) / "photos").iterdir()), [])  # deleted with the vehicle

    def test_inspiration_upload_view_edit_delete(self):
        up = lambda name, data=PNG, **form: self.client.post("/api/inspiration/upload", data=form,
                                                              files={"file": (name, data, "image/png")})
        r = up("Mazda RX-7 FD.PNG", title="Rotary dream", notes="Pop-ups next", source_url="https://example.com/rx7")
        self.assertEqual(r.status_code, 201, r.text)
        item = r.json()
        self.assertEqual((item["title"], item["kind"], item["added_on"], item["filename"]),
                         ("Rotary dream", "photo", date.today().isoformat(), "Mazda RX-7 FD.PNG"))
        self.assertEqual(up("1969 Camaro.jpg", PNG).json()["title"], "1969 Camaro")      # blank title -> file name
        got = self.client.get(f"/api/inspiration/{item['id']}/file")
        self.assertEqual((got.status_code, got.content[:4]), (200, b"\x89PNG"))
        self.assertEqual([i["title"] for i in self.client.get("/api/inspiration").json()], ["1969 Camaro", "Rotary dream"])
        # only title, notes and the source link are editable; the stored file can't be repointed
        upd = self.client.put(f"/api/inspiration/{item['id']}", json={"title": "FD3S", "stored_name": "../../x", "kind": "video"}).json()
        self.assertEqual((upd["title"], upd["kind"]), ("FD3S", "photo"))
        self.assertNotIn("..", upd["stored_name"])
        self.assertEqual(self.client.put(f"/api/inspiration/{item['id']}", json={"source_url": "javascript:x"}).status_code, 422)
        self.assertEqual(self.post("inspiration", title="x").status_code, 405)
        self.assertEqual(up("notes.txt", b"x").status_code, 415)
        self.assertEqual(up("bad.png", PNG, source_url="ftp://nope").status_code, 422)
        files = list((Path(self.tmp.name) / "inspiration").iterdir())
        self.assertEqual(len(files), 2)                                                    # the rejected upload left nothing behind
        old = main.MAX_INSPIRATION
        main.MAX_INSPIRATION = 10
        try:
            self.assertEqual(up("big.png", PNG).status_code, 413)
        finally:
            main.MAX_INSPIRATION = old
        self.assertEqual(self.client.delete(f"/api/inspiration/{item['id']}").status_code, 204)
        self.assertEqual(len(list((Path(self.tmp.name) / "inspiration").iterdir())), 1)
        self.assertEqual(self.client.get(f"/api/inspiration/{item['id']}/file").status_code, 404)
        self.assertEqual(len(self.client.get("/api/export/json").json()["inspiration"]), 1)

    def test_export_and_backup(self):
        self.post("expenses", vehicle_id=self.vid, date="2026-01-01", description="Toll", amount=3)
        j = self.client.get("/api/export/json").json()
        self.assertEqual((len(j["vehicles"]), len(j["expenses"])), (1, 1))
        z = zipfile.ZipFile(io.BytesIO(self.client.get("/api/export/csv").content))
        self.assertIn("recurring_costs.csv", z.namelist())
        bk = self.client.get("/api/backup")
        self.assertEqual(bk.status_code, 200)
        self.assertTrue(bk.content.startswith(b"SQLite format 3"))

    def test_route_order_does_not_shadow_specific_endpoints(self):
        # these paths look like /api/{table}/{id} but must hit their own handlers
        self.assertEqual(self.client.get("/api/manuals/search", params={"q": "a"}).status_code, 200)
        self.assertEqual(self.client.get("/api/export/json").status_code, 200)
        self.assertEqual(self.client.get("/api/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/api/options").status_code, 200)


if __name__ == "__main__":
    unittest.main()
