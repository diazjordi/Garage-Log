import io
import sqlite3
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from app import db, logic


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "t.db")
        self.car = db.insert(self.conn, "vehicles", {"name": "Truck", "type": "car", "subtype": "Truck",
                                                     "odometer": 1000})
        self.bike = db.insert(self.conn, "vehicles", {"name": "Bike", "type": "motorcycle", "subtype": "ADV",
                                                      "attributes": {"chain": "525"}})

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def add(self, table, **kw):
        return db.insert(self.conn, table, kw)


class DataLayerTests(Base):
    def test_attributes_round_trip(self):
        self.assertEqual(db.get(self.conn, "vehicles", self.bike["id"])["attributes"], {"chain": "525"})

    def test_unknown_fields_ignored_and_unknown_table_rejected(self):
        v = self.add("vehicles", name="X", bogus=1)
        self.assertNotIn("bogus", v)
        with self.assertRaises(KeyError):
            db.list_rows(self.conn, "sqlite_master")

    def test_required_field_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.add("service_entries", vehicle_id=self.car["id"], date="2026-01-01")

    def test_empty_values_fall_back_to_defaults(self):
        e = self.add("service_entries", vehicle_id=self.car["id"], date="2026-01-01", task="Check", cost="")
        self.assertEqual(e["cost"], 0)

    def test_vehicle_filter_ignored_for_vehicles_table(self):
        self.assertEqual(len(db.list_rows(self.conn, "vehicles", vehicle_id=1)), 2)

    def test_odometer_bumps_up_only(self):
        self.add("fuel_entries", vehicle_id=self.car["id"], date="2026-01-01", odometer=1500, volume=10)
        self.assertEqual(db.get(self.conn, "vehicles", self.car["id"])["odometer"], 1500)
        self.add("service_entries", vehicle_id=self.car["id"], date="2025-01-01", odometer=900, task="old")
        self.assertEqual(db.get(self.conn, "vehicles", self.car["id"])["odometer"], 1500)

    def test_vehicle_type_and_status_validation(self):
        for t, s in [("car", "Sedan"), ("car", "Coupe"), ("motorcycle", "Cruiser"), ("motorcycle", "Touring")]:
            self.assertEqual(self.add("vehicles", name="ok", type=t, subtype=s)["subtype"], s)
        for t, s in [("car", "Cruiser"), ("motorcycle", "Sedan"), ("boat", "Sedan"), ("car", None)]:
            with self.assertRaises(ValueError):
                self.add("vehicles", name="bad", type=t, subtype=s)
        with self.assertRaises(ValueError):
            db.update(self.conn, "vehicles", self.car["id"], {"type": "car", "subtype": "ADV"})
        with self.assertRaises(ValueError):
            db.update(self.conn, "vehicles", self.car["id"], {"status": "stolen"})
        self.assertEqual(self.car["status"], "active")

    def test_purchase_and_sale_fields(self):
        v = db.update(self.conn, "vehicles", self.car["id"], {
            "purchase_price": 18500, "purchase_date": "2024-05-01", "purchase_odometer": 40000,
            "status": "sold", "sale_price": 15000, "sale_date": "2026-06-01"})
        self.assertEqual((v["purchase_price"], v["status"], v["sale_price"]), (18500, "sold", 15000))

    def test_dates_must_be_iso(self):
        for bad in ("05/01/2026", "2026-13-01", "20260501", "tomorrow"):
            with self.assertRaises(ValueError):
                self.add("service_entries", vehicle_id=self.car["id"], date=bad, task="x")
        with self.assertRaises(ValueError):
            db.update(self.conn, "vehicles", self.car["id"], {"purchase_date": "last week"})

    def test_parts_validation_and_defaults(self):
        self.assertEqual(self.add("parts", name="Coilovers")["status"], "planned")
        ok = self.add("parts", name="Bushings", category="Suspension", status="ordered",
                      supplier_url="https://example.com/p/1", vendor="Shop", purchase_date="2026-03-01")
        self.assertEqual((ok["category"], ok["vendor"]), ("Suspension", "Shop"))
        for bad in ({"category": "Snacks"}, {"status": "lost"}, {"supplier_url": "javascript:alert(1)"}):
            with self.assertRaises(ValueError):
                self.add("parts", name="x", **bad)
        with self.assertRaises(ValueError):
            db.update(self.conn, "parts", ok["id"], {"supplier_url": "ftp://nope"})

    def test_expense_and_recurring_validation(self):
        self.add("expenses", vehicle_id=self.car["id"], date="2026-01-01", description="Toll", amount=4,
                 category="Tolls")
        with self.assertRaises(ValueError):
            self.add("expenses", date="2026-01-01", description="x", category="Snacks")
        with self.assertRaises(ValueError):
            self.add("recurring_costs", name="x", frequency="daily")
        with self.assertRaises(ValueError):
            self.add("recurring_costs", name="x", frequency="custom")          # needs interval_months
        with self.assertRaises(ValueError):
            self.add("recurring_costs", name="x", frequency="custom", interval_months=0)
        self.assertEqual(self.add("recurring_costs", name="x", frequency="custom", interval_months=4)["interval_months"], 4)
        with self.assertRaises(sqlite3.IntegrityError):  # unknown vehicle
            self.add("expenses", vehicle_id=999, date="2026-01-01", description="x")

    def test_quantity_validation(self):
        for bad in (0, -1, 1.5, "2"):
            with self.assertRaises(ValueError):
                self.add("parts", name="x", quantity=bad)
            with self.assertRaises(ValueError):
                self.add("supplies", name="x", quantity=bad)
        self.assertEqual(self.add("parts", name="x", quantity=4, total_cost=100)["total_cost"], 100)

    def test_supply_validation_and_defaults(self):
        s = self.add("supplies", name="Crimp tool")
        self.assertEqual((s["kind"], s["quantity"], s["total_cost"], s["count_toward_vehicle"]), ("Tool", 1, 0, 0))
        ok = self.add("supplies", name="Connectors", kind="Consumable", category="Electrical", quantity=100,
                      total_cost=25, purchase_date="2026-02-01", vehicle_id=self.car["id"], location="Drawer 3",
                      supplier_url="https://example.com/c", count_toward_vehicle=1)
        self.assertEqual((ok["category"], ok["location"], ok["count_toward_vehicle"]), ("Electrical", "Drawer 3", 1))
        for bad in ({"kind": "Gadget"}, {"category": "Snacks"}, {"supplier_url": "javascript:x"},
                    {"purchase_date": "soon"}):
            with self.assertRaises(ValueError):
                self.add("supplies", name="bad", **bad)
        db.delete(self.conn, "vehicles", self.car["id"])      # supplies outlive the vehicle they were bought for
        self.assertIsNone(db.get(self.conn, "supplies", ok["id"])["vehicle_id"])

    def test_inspiration_validation(self):
        i = self.add("inspiration", title="Pagani", source_url="https://example.com/p")
        self.assertEqual(i["kind"], "photo")
        for bad in ({"kind": "audio"}, {"source_url": "javascript:x"}, {"added_on": "yesterday"}):
            with self.assertRaises(ValueError):
                self.add("inspiration", title="x", **bad)

    def test_key_date_validation(self):
        self.add("key_dates", vehicle_id=self.car["id"], kind="Warranty", title="Powertrain", date="2030-01-01")
        with self.assertRaises(ValueError):
            self.add("key_dates", vehicle_id=self.car["id"], kind="Lunch", title="x", date="2030-01-01")

    def test_photo_set_replace_and_not_client_writable(self):
        self.assertIsNone(db.set_photo(self.conn, self.car["id"], "a.jpg"))
        self.assertEqual(db.set_photo(self.conn, self.car["id"], "b.jpg"), "a.jpg")
        self.assertNotIn("photo", db.COLUMNS["vehicles"])
        v = db.update(self.conn, "vehicles", self.car["id"], {"photo": "../../etc/passwd"})
        self.assertEqual(v["photo"], "b.jpg")

    def test_vehicle_delete_cascades_but_keeps_parts(self):
        self.add("fuel_entries", vehicle_id=self.car["id"], date="2026-01-01", volume=5)
        self.add("expenses", vehicle_id=self.car["id"], date="2026-01-01", description="Wash", amount=10)
        self.add("recurring_costs", vehicle_id=self.car["id"], name="Insurance", amount=100)
        shared = self.add("recurring_costs", name="Garage rent", amount=50)
        p = self.add("parts", vehicle_id=self.car["id"], name="Filter")
        db.delete(self.conn, "vehicles", self.car["id"])
        self.assertEqual(db.list_rows(self.conn, "fuel_entries"), [])
        self.assertEqual(db.list_rows(self.conn, "expenses"), [])
        self.assertEqual([r["id"] for r in db.list_rows(self.conn, "recurring_costs")], [shared["id"]])
        self.assertIsNone(db.get(self.conn, "parts", p["id"])["vehicle_id"])


class MigrationTests(Base):
    def make_old(self, name, *statements):
        path = Path(self.tmp.name) / name
        raw = sqlite3.connect(path)
        for s in statements:
            raw.execute(s)
        raw.commit()
        raw.close()
        return path

    def test_migrates_first_release_database(self):
        old = self.make_old(
            "old.db",
            """CREATE TABLE vehicles (id INTEGER PRIMARY KEY, name TEXT NOT NULL,
               type TEXT NOT NULL DEFAULT 'car', make TEXT, model TEXT, year INTEGER, vin TEXT,
               odometer REAL NOT NULL DEFAULT 0, notes TEXT, attributes TEXT NOT NULL DEFAULT '{}')""",
            "INSERT INTO vehicles (name, type) VALUES ('Hauler', 'truck'), ('Scooter', 'motorcycle')",
            """CREATE TABLE parts (id INTEGER PRIMARY KEY, project_id INTEGER, vehicle_id INTEGER,
               name TEXT NOT NULL, part_number TEXT, status TEXT NOT NULL DEFAULT 'wishlist',
               quantity INTEGER NOT NULL DEFAULT 1, cost REAL NOT NULL DEFAULT 0, supplier_url TEXT)""",
            "INSERT INTO parts (name, status, quantity, cost) VALUES ('Filter', 'wishlist', 3, 10)",
            """CREATE TABLE manuals (id INTEGER PRIMARY KEY, vehicle_id INTEGER, title TEXT NOT NULL,
               category TEXT, filename TEXT, stored_name TEXT)""",
            "INSERT INTO manuals (title) VALUES ('Old manual')")
        conn = db.connect(old)
        vehicles = {v["name"]: v for v in db.list_rows(conn, "vehicles")}
        part = db.list_rows(conn, "parts")[0]
        manual = db.list_rows(conn, "manuals")[0]
        conn.close()
        self.assertEqual((vehicles["Hauler"]["type"], vehicles["Hauler"]["subtype"]), ("car", "Truck"))
        self.assertEqual(vehicles["Scooter"]["status"], "active")
        self.assertIn("purchase_price", vehicles["Scooter"])
        self.assertEqual(part["status"], "planned")
        self.assertIn("vendor", part)
        self.assertEqual(part["total_cost"], 30)      # 3 units at 10 each became a 30 total
        self.assertIsNone(manual["text_status"])

    def test_total_cost_migration_runs_only_once(self):
        old = self.make_old("old_parts.db",
            "CREATE TABLE parts (id INTEGER PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'planned', "
            "quantity INTEGER NOT NULL DEFAULT 1, cost REAL NOT NULL DEFAULT 0)",
            "INSERT INTO parts (name, quantity, cost) VALUES ('Plug', 4, 5)")
        for _ in range(2):
            db._READY.discard(str(old))
            conn = db.connect(old)
            total = db.list_rows(conn, "parts")[0]["total_cost"]
            conn.close()
            self.assertEqual(total, 20)

    def test_reconnecting_is_idempotent(self):
        path = Path(self.tmp.name) / "t.db"
        db._READY.discard(str(path))
        db.connect(path).close()
        db._READY.discard(str(path))
        db.connect(path).close()


class ReminderAndFuelTests(Base):
    def test_reminder_statuses(self):
        today = date(2026, 6, 1)
        base = {"interval_distance": 5000, "interval_days": 180,
                "last_done_date": "2026-05-01", "last_done_odometer": 1000}
        self.assertEqual(logic.reminder_status(base, 2000, today)["status"], "ok")
        self.assertEqual(logic.reminder_status(base, 5800, today)["status"], "due_soon")
        self.assertEqual(logic.reminder_status(base, 6100, today)["status"], "overdue")
        late = {**base, "last_done_date": "2025-10-01"}
        self.assertEqual(logic.reminder_status(late, 2000, today)["status"], "overdue")
        self.assertEqual(logic.reminder_status({"task": "x"}, 0, today)["status"], "unscheduled")

    def test_fuel_economy_with_partial_fill(self):
        for odo, vol, full in [(1000, 10, 1), (1300, 10, 1), (1400, 5, 0), (1600, 10, 1)]:
            self.add("fuel_entries", vehicle_id=self.car["id"], date="2026-01-01", odometer=odo,
                     volume=vol, full_tank=full)
        res = logic.fuel_economy(db.list_rows(self.conn, "fuel_entries", self.car["id"]))
        self.assertEqual([round(r["economy"], 2) for r in res], [30.0, 20.0])

    def test_complete_reminder_logs_service_and_resets(self):
        r = self.add("reminders", vehicle_id=self.car["id"], task="Oil", interval_distance=5000)
        res = logic.complete_reminder(self.conn, r["id"], "2026-02-01", 1200, cost=45)
        self.assertEqual(res["reminder"]["last_done_odometer"], 1200)
        self.assertEqual(res["service_entry"]["task"], "Oil")
        self.assertEqual(db.get(self.conn, "vehicles", self.car["id"])["odometer"], 1200)


class RecurringTests(Base):
    def test_add_months_clamps_and_wraps(self):
        self.assertEqual(logic.add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(logic.add_months(date(2026, 11, 15), 3), date(2027, 2, 15))
        self.assertEqual(logic.add_months(date(2024, 1, 31), 1), date(2024, 2, 29))

    def test_annualized_cost_per_frequency(self):
        cases = [("monthly", None, 100, 1200), ("quarterly", None, 100, 400), ("semiannual", None, 600, 1200),
                 ("annual", None, 90, 90), ("custom", 4, 100, 300), ("weekly", None, 10, 520)]
        for freq, months, amount, expected in cases:
            r = {"frequency": freq, "interval_months": months, "amount": amount}
            self.assertAlmostEqual(logic.annual_cost(r), expected, msg=freq)

    def test_status_values(self):
        today = date(2026, 6, 1)
        base = {"frequency": "annual", "amount": 100, "interval_months": None, "end_date": None}
        st = lambda due, **kw: logic.recurring_status({**base, "next_due_date": due, **kw}, today)["status"]
        self.assertEqual(st("2026-05-01"), "overdue")
        self.assertEqual(st("2026-06-10"), "due_soon")
        self.assertEqual(st("2026-09-01"), "ok")
        self.assertEqual(st(None), "unscheduled")
        self.assertEqual(st("2027-06-01", end_date="2026-12-31"), "ended")
        self.assertEqual(st("2026-05-01", end_date="2026-05-15"), "ended")   # end date already passed
        self.assertEqual(st("2026-06-10", end_date="2026-12-31"), "due_soon")

    def test_mark_paid_logs_expense_and_advances(self):
        r = self.add("recurring_costs", vehicle_id=self.car["id"], name="Insurance", category="Insurance",
                     amount=600, frequency="semiannual", next_due_date="2026-07-15")
        res = logic.mark_paid(self.conn, r["id"], "2026-07-10")
        self.assertEqual(res["recurring"]["next_due_date"], "2027-01-15")
        e = res["expense"]
        self.assertEqual((e["amount"], e["category"], e["description"], e["recurring_id"]),
                         (600, "Insurance", "Insurance", r["id"]))
        self.assertEqual(logic.mark_paid(self.conn, r["id"], "2027-01-10", amount=640)["expense"]["amount"], 640)

    def test_mark_paid_weekly_custom_and_missing_due_date(self):
        w = self.add("recurring_costs", name="Parking", amount=5, frequency="weekly", next_due_date="2026-01-01")
        self.assertEqual(logic.mark_paid(self.conn, w["id"], "2026-01-01")["recurring"]["next_due_date"], "2026-01-08")
        c = self.add("recurring_costs", name="Club", amount=30, frequency="custom", interval_months=2,
                     next_due_date="2026-01-31")
        self.assertEqual(logic.mark_paid(self.conn, c["id"], "2026-01-31")["recurring"]["next_due_date"], "2026-03-31")
        n = self.add("recurring_costs", name="Tax", amount=10, frequency="monthly")
        self.assertEqual(logic.mark_paid(self.conn, n["id"], "2026-02-10")["recurring"]["next_due_date"], "2026-03-10")
        self.assertIsNone(logic.mark_paid(self.conn, 999))

    def test_key_date_status(self):
        today = date(2026, 6, 1)
        st = lambda d: logic.key_date_status({"date": d}, today)["status"]
        self.assertEqual((st("2026-05-31"), st("2026-06-20"), st("2026-12-01")), ("expired", "due_soon", "ok"))


class DashboardTests(Base):
    def test_upcoming_and_messages_cover_all_sources(self):
        today = date(2026, 6, 1)
        self.add("reminders", vehicle_id=self.car["id"], task="Oil", interval_distance=500, last_done_odometer=0)
        self.add("recurring_costs", vehicle_id=self.car["id"], name="Registration", amount=120,
                 next_due_date="2026-06-10")
        self.add("recurring_costs", name="Garage rent", amount=50, next_due_date="2026-05-01")
        self.add("key_dates", vehicle_id=self.bike["id"], kind="Warranty", title="Factory", date="2026-05-01")
        self.add("key_dates", vehicle_id=self.bike["id"], kind="Inspection", title="Annual", date="2027-05-01")
        msgs = logic.due_messages(self.conn, today)
        self.assertEqual(sorted(msgs), sorted([
            "Truck: Oil is overdue", "Truck: Registration is due soon", "Garage: Garage rent is overdue",
            "Bike: Warranty: Factory has expired"]))

    def test_sold_vehicles_are_left_out_of_upcoming(self):
        today = date(2026, 6, 1)
        self.add("key_dates", vehicle_id=self.car["id"], kind="Warranty", title="Old", date="2020-01-01")
        db.update(self.conn, "vehicles", self.car["id"], {"status": "sold"})
        self.assertEqual(logic.due_messages(self.conn, today), [])

    def test_dashboard_shape_and_totals(self):
        today = date(2026, 6, 1)
        v = self.car["id"]
        db.update(self.conn, "vehicles", v, {"purchase_price": 20000, "purchase_odometer": 0, "odometer": 10000})
        self.add("service_entries", vehicle_id=v, date="2026-05-20", task="Oil", cost=50)
        self.add("fuel_entries", vehicle_id=v, date="2026-05-21", volume=10, cost=40)
        self.add("expenses", vehicle_id=v, date="2026-05-22", description="Wash", amount=10)
        self.add("parts", vehicle_id=v, name="A", status="installed", total_cost=20, quantity=2)
        self.add("parts", vehicle_id=v, name="B", total_cost=5)
        self.add("recurring_costs", vehicle_id=v, name="Insurance", amount=100, frequency="monthly")
        self.add("recurring_costs", name="Garage", amount=600, frequency="annual")
        self.add("recurring_costs", vehicle_id=v, name="Old loan", amount=999, frequency="monthly",
                 next_due_date="2025-01-01", end_date="2025-06-01")
        d = logic.dashboard(self.conn, today)
        truck = next(c for c in d["vehicles"] if c["vehicle"]["name"] == "Truck")
        self.assertEqual((truck["service_12m"], truck["fuel_12m"], truck["expenses_12m"]), (50, 40, 10))
        self.assertEqual((truck["parts_spend"], truck["parts_planned"]), (20, 5))
        self.assertEqual(truck["annual_recurring"], 1200)           # ended loan excluded
        self.assertEqual(d["garage"]["annual_recurring"], 1800)     # includes garage-wide cost
        self.assertEqual(d["garage"]["monthly_recurring"], 150)
        o = truck["ownership"]
        self.assertEqual((o["running"], o["total"], o["net"]), (120, 20120, 20120))
        self.assertEqual(o["distance"], 10000)
        self.assertAlmostEqual(o["cost_per_distance"], 2.012)
        self.assertAlmostEqual(o["running_per_distance"], 0.012)

    def test_supplies_count_toward_vehicle_only_when_flagged(self):
        v = self.car["id"]
        self.add("supplies", name="Crimper", vehicle_id=v, total_cost=45)                           # shared, garage-wide
        self.add("supplies", name="Connectors", vehicle_id=v, total_cost=25, count_toward_vehicle=1)
        self.add("supplies", name="Jack stands", total_cost=100)
        d = logic.dashboard(self.conn, date(2026, 6, 1))
        truck = next(c for c in d["vehicles"] if c["vehicle"]["id"] == v)
        self.assertEqual(truck["ownership"]["running"], 25)
        self.assertEqual(d["garage"]["supplies_total"], 170)

    def test_ownership_net_of_sale_and_missing_data(self):
        v = db.update(self.conn, "vehicles", self.car["id"], {
            "purchase_price": 20000, "status": "sold", "sale_price": 14000, "purchase_odometer": 1000})
        self.add("expenses", vehicle_id=v["id"], date="2026-01-01", description="Fix", amount=500)
        o = logic.dashboard(self.conn, date(2026, 6, 1))["vehicles"][0]["ownership"]
        self.assertEqual((o["total"], o["net"]), (20500, 6500))
        self.assertIsNone(o["distance"])          # odometer hasn't moved since purchase
        self.assertIsNone(o["cost_per_distance"])
        bike = logic.dashboard(self.conn)["vehicles"][1]["ownership"]
        self.assertEqual((bike["total"], bike["distance"]), (0, None))

    def test_export_and_backup(self):
        self.add("recurring_costs", name="Garage", amount=5)
        z = zipfile.ZipFile(io.BytesIO(logic.export_csv_zip(self.conn)))
        self.assertTrue({"vehicles.csv", "expenses.csv", "recurring_costs.csv", "key_dates.csv"} <= set(z.namelist()))
        dest = Path(self.tmp.name) / "backup.db"
        logic.backup_to(self.conn, dest)
        copy = sqlite3.connect(dest)
        self.assertEqual(copy.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0], 2)
        copy.close()


if __name__ == "__main__":
    unittest.main()
