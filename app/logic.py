"""Business logic: reminders, recurring costs, key dates, fuel economy, cost of ownership, dashboard, export."""
import calendar
import csv
import io
import sqlite3
import zipfile
from datetime import date, timedelta

from . import db

SOON_DAYS = 14          # reminders and recurring payments
SOON_DISTANCE = 500
KEY_DATE_SOON_DAYS = 30
BOUGHT = ("ordered", "on_hand", "installed")
PERIOD_MONTHS = {"monthly": 1, "quarterly": 3, "semiannual": 6, "annual": 12}


# ---------------------------------------------------------------- reminders

def reminder_status(r, vehicle_odometer, today=None):
    """Return the reminder plus its next-due values and an ok/due_soon/overdue/unscheduled status."""
    today = today or date.today()
    due_odo = due_date = None
    if r.get("interval_distance") and r.get("last_done_odometer") is not None:
        due_odo = r["last_done_odometer"] + r["interval_distance"]
    if r.get("interval_days") and r.get("last_done_date"):
        due_date = date.fromisoformat(r["last_done_date"]) + timedelta(days=r["interval_days"])

    if due_odo is None and due_date is None:
        status = "unscheduled"
    elif (due_odo is not None and vehicle_odometer > due_odo) or (due_date and today > due_date):
        status = "overdue"
    elif (due_odo is not None and due_odo - vehicle_odometer <= SOON_DISTANCE) or \
         (due_date and (due_date - today).days <= SOON_DAYS):
        status = "due_soon"
    else:
        status = "ok"
    return {**r, "due_odometer": due_odo, "due_date": due_date.isoformat() if due_date else None,
            "status": status}


def reminders_with_status(conn, vehicle_id=None, today=None):
    odo = {v["id"]: v["odometer"] for v in db.list_rows(conn, "vehicles")}
    return [reminder_status(r, odo.get(r["vehicle_id"], 0), today)
            for r in db.list_rows(conn, "reminders", vehicle_id)]


def complete_reminder(conn, reminder_id, done_date=None, odometer=None, cost=0, notes=None):
    """Log a service entry for a reminder and reset its baseline."""
    r = db.get(conn, "reminders", reminder_id)
    if not r:
        return None
    vehicle = db.get(conn, "vehicles", r["vehicle_id"])
    done_date = done_date or date.today().isoformat()
    odometer = vehicle["odometer"] if odometer is None else odometer
    entry = db.insert(conn, "service_entries", {
        "vehicle_id": r["vehicle_id"], "date": done_date, "odometer": odometer,
        "task": r["task"], "cost": cost or 0, "notes": notes})
    db.update(conn, "reminders", reminder_id, {"last_done_date": done_date, "last_done_odometer": odometer})
    return {"service_entry": entry, "reminder": db.get(conn, "reminders", reminder_id)}


# ---------------------------------------------------------------- recurring costs

def add_months(d, n):
    year, month0 = divmod(d.month - 1 + n, 12)
    year, month = d.year + year, month0 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def period_months(r):
    f = r["frequency"]
    if f == "weekly":
        return 12 / 52
    if f == "custom":
        if not r.get("interval_months"):
            raise ValueError("custom frequency needs interval_months")
        return r["interval_months"]
    return PERIOD_MONTHS[f]


def annual_cost(r):
    return (r["amount"] or 0) * 12 / period_months(r)


def advance_due(d, r):
    return d + timedelta(days=7) if r["frequency"] == "weekly" else add_months(d, int(period_months(r)))


def recurring_status(r, today=None):
    today = today or date.today()
    due = date.fromisoformat(r["next_due_date"]) if r.get("next_due_date") else None
    end = date.fromisoformat(r["end_date"]) if r.get("end_date") else None
    if end and (today > end or (due and due > end)):
        status = "ended"   # past its end date: stop nagging and leave it out of totals
    elif due is None:
        status = "unscheduled"
    elif due < today:
        status = "overdue"
    elif (due - today).days <= SOON_DAYS:
        status = "due_soon"
    else:
        status = "ok"
    yearly = annual_cost(r)
    return {**r, "annual_cost": yearly, "monthly_cost": yearly / 12, "status": status}


def recurring_with_status(conn, vehicle_id=None, today=None):
    return [recurring_status(r, today) for r in db.list_rows(conn, "recurring_costs", vehicle_id)]


def mark_paid(conn, recurring_id, paid_date=None, amount=None):
    """Log a payment as an expense and move the next due date forward by one period."""
    r = db.get(conn, "recurring_costs", recurring_id)
    if not r:
        return None
    paid = paid_date or date.today().isoformat()
    expense = db.insert(conn, "expenses", {
        "vehicle_id": r["vehicle_id"], "date": paid, "category": r["category"], "description": r["name"],
        "amount": r["amount"] if amount is None else amount, "recurring_id": r["id"]})
    base = date.fromisoformat(r["next_due_date"] or paid)
    db.update(conn, "recurring_costs", recurring_id, {"next_due_date": advance_due(base, r).isoformat()})
    return {"expense": expense, "recurring": recurring_status(db.get(conn, "recurring_costs", recurring_id))}


# ---------------------------------------------------------------- key dates

def key_date_status(k, today=None):
    today = today or date.today()
    d = date.fromisoformat(k["date"])
    status = "expired" if d < today else "due_soon" if (d - today).days <= KEY_DATE_SOON_DAYS else "ok"
    return {**k, "status": status}


def key_dates_with_status(conn, vehicle_id=None, today=None):
    return [key_date_status(k, today) for k in db.list_rows(conn, "key_dates", vehicle_id)]


# ---------------------------------------------------------------- fuel economy

def fuel_economy(entries):
    """Distance per volume between consecutive full-tank fills (partial fills are accumulated)."""
    rows = sorted((e for e in entries if e.get("odometer") is not None), key=lambda e: e["odometer"])
    results, prev_full, volume = [], None, 0.0
    for e in rows:
        volume += e["volume"] or 0
        if e["full_tank"]:
            if prev_full is not None and volume > 0:
                dist = e["odometer"] - prev_full
                results.append({"id": e["id"], "date": e["date"], "distance": dist,
                                "volume": volume, "economy": dist / volume})
            prev_full, volume = e["odometer"], 0.0
    return results


# ---------------------------------------------------------------- upcoming items and notifications

def upcoming(conn, today=None):
    """Everything needing attention for active vehicles: reminders, payments and key dates."""
    today = today or date.today()
    vehicles = {v["id"]: v for v in db.list_rows(conn, "vehicles")}
    active = {i for i, v in vehicles.items() if v["status"] == "active"}
    name = lambda vid: vehicles[vid]["name"] if vid in vehicles else None
    items = []
    for r in reminders_with_status(conn, None, today):
        if r["vehicle_id"] in active and r["status"] in ("overdue", "due_soon"):
            items.append({"kind": "reminder", "vehicle": name(r["vehicle_id"]), "title": r["task"],
                          "status": r["status"], "due_date": r["due_date"], "due_odometer": r["due_odometer"]})
    for r in recurring_with_status(conn, None, today):
        if (r["vehicle_id"] is None or r["vehicle_id"] in active) and r["status"] in ("overdue", "due_soon"):
            items.append({"kind": "payment", "vehicle": name(r["vehicle_id"]), "title": r["name"],
                          "status": r["status"], "due_date": r["next_due_date"], "amount": r["amount"]})
    for k in key_dates_with_status(conn, None, today):
        if k["vehicle_id"] in active and k["status"] in ("expired", "due_soon"):
            items.append({"kind": "date", "vehicle": name(k["vehicle_id"]), "title": f"{k['kind']}: {k['title']}",
                          "status": k["status"], "due_date": k["date"]})
    rank = {"overdue": 0, "expired": 0, "due_soon": 1}
    return sorted(items, key=lambda i: (rank[i["status"]], i["due_date"] or "9999"))


def due_messages(conn, today=None):
    words = {"overdue": "is overdue", "expired": "has expired", "due_soon": "is due soon"}
    return [f"{i['vehicle'] or 'Garage'}: {i['title']} {words[i['status']]}" for i in upcoming(conn, today)]


# ---------------------------------------------------------------- dashboard and cost of ownership

def ownership_costs(v, service, fuel, parts, expenses, supplies=()):
    """Purchase price plus running costs, net of any sale, with cost per distance when the odometer is known."""
    running = (sum(s["cost"] for s in service) + sum(f["cost"] for f in fuel) + sum(e["amount"] for e in expenses)
               + sum(p["total_cost"] for p in parts if p["status"] in BOUGHT)
               + sum(s["total_cost"] for s in supplies))
    price = v["purchase_price"] or 0
    total = price + running
    net = total - (v["sale_price"] or 0) if v["status"] == "sold" else total
    distance = None
    if v["purchase_odometer"] is not None and v["odometer"] > v["purchase_odometer"]:
        distance = v["odometer"] - v["purchase_odometer"]
    return {"purchase_price": v["purchase_price"], "running": running, "total": total, "net": net,
            "distance": distance,
            "cost_per_distance": net / distance if distance else None,
            "running_per_distance": running / distance if distance else None}


def dashboard(conn, today=None):
    today = today or date.today()
    since = (today - timedelta(days=365)).isoformat()
    recurring = recurring_with_status(conn, None, today)
    supplies_all = db.list_rows(conn, "supplies")
    cards = []
    for v in db.list_rows(conn, "vehicles"):
        service = db.list_rows(conn, "service_entries", v["id"])
        fuel = db.list_rows(conn, "fuel_entries", v["id"])
        parts = db.list_rows(conn, "parts", v["id"])
        expenses = db.list_rows(conn, "expenses", v["id"])
        # tools and supplies only count toward a vehicle when flagged; otherwise they are garage-wide
        counted = [s for s in supplies_all if s["vehicle_id"] == v["id"] and s["count_toward_vehicle"]]
        rems = reminders_with_status(conn, v["id"], today) if v["status"] == "active" else []
        econ = fuel_economy(fuel)
        dist, vol = sum(e["distance"] for e in econ), sum(e["volume"] for e in econ)
        cards.append({
            "vehicle": v,
            "reminders": [r for r in rems if r["status"] in ("overdue", "due_soon")],
            "overdue": sum(r["status"] == "overdue" for r in rems),
            "due_soon": sum(r["status"] == "due_soon" for r in rems),
            "service_12m": sum(s["cost"] for s in service if s["date"] >= since),
            "fuel_12m": sum(f["cost"] for f in fuel if f["date"] >= since),
            "expenses_12m": sum(e["amount"] for e in expenses if e["date"] >= since),
            "parts_spend": sum(p["total_cost"] for p in parts if p["status"] in BOUGHT),
            "parts_planned": sum(p["total_cost"] for p in parts if p["status"] == "planned"),
            "annual_recurring": sum(r["annual_cost"] for r in recurring
                                    if r["vehicle_id"] == v["id"] and r["status"] != "ended"),
            "avg_economy": dist / vol if vol else None,
            "last_service": service[0]["date"] if service else None,
            "ownership": ownership_costs(v, service, fuel, parts, expenses, counted),
        })
    yearly = sum(r["annual_cost"] for r in recurring if r["status"] != "ended")
    return {"vehicles": cards, "upcoming": upcoming(conn, today),
            "garage": {"annual_recurring": yearly, "monthly_recurring": yearly / 12,
                       "supplies_total": sum(s["total_cost"] for s in supplies_all)}}


# ---------------------------------------------------------------- export and backup

def export_all(conn):
    return {table: db.list_rows(conn, table) for table in db.COLUMNS}


def export_csv_zip(conn):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for table, rows in export_all(conn).items():
            out = io.StringIO()
            w = csv.DictWriter(out, fieldnames=["id", *db.COLUMNS[table]], extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow({k: (str(v) if isinstance(v, dict) else v) for k, v in r.items()})
            z.writestr(f"{table}.csv", out.getvalue())
    return buf.getvalue()


def backup_to(conn, dest):
    """Consistent snapshot of the database using SQLite's online backup API."""
    target = sqlite3.connect(dest)
    try:
        conn.backup(target)
    finally:
        target.close()
