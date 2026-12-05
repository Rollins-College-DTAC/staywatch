"""Core logic: database, cleaner assignment, gap detection, revenue.

No third-party packages. Python standard library + SQLite only.
"""
import calendar
import datetime as dt
import sqlite3
from collections import defaultdict
from pathlib import Path

DB_PATH = Path(__file__).with_name("airbnb.db")

# Empty stretches between two bookings of this many nights get flagged.
GAP_MIN_NIGHTS = 1
GAP_MAX_NIGHTS = 3
# Suggested discount off the unit's base rate. Shorter gaps are harder to fill.
GAP_DISCOUNT = {1: 0.25, 2: 0.20, 3: 0.15}

SCHEMA = """
CREATE TABLE IF NOT EXISTS buildings (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS units (
  id INTEGER PRIMARY KEY,
  building_id INTEGER NOT NULL REFERENCES buildings(id),
  name TEXT NOT NULL,
  base_rate REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cleaners (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  home_building_id INTEGER REFERENCES buildings(id)
);
CREATE TABLE IF NOT EXISTS bookings (
  id INTEGER PRIMARY KEY,
  unit_id INTEGER NOT NULL REFERENCES units(id),
  guest TEXT NOT NULL,
  check_in TEXT NOT NULL,
  check_out TEXT NOT NULL,
  total REAL NOT NULL,
  source TEXT NOT NULL DEFAULT 'Airbnb'
);
CREATE INDEX IF NOT EXISTS bookings_unit ON bookings(unit_id, check_in);
CREATE TABLE IF NOT EXISTS feeds (
  id INTEGER PRIMARY KEY,
  unit_id INTEGER NOT NULL REFERENCES units(id),
  url TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'Airbnb',
  last_sync TEXT,
  status TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY,
  booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
  unit_id INTEGER NOT NULL REFERENCES units(id),
  day TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('move_in', 'move_out')),
  cleaner_id INTEGER REFERENCES cleaners(id),
  done INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tasks_day ON tasks(day);
"""


class BookingError(ValueError):
    """Raised when a booking can't be saved (bad dates, overlap, etc.)."""


def connect(path=DB_PATH):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    _migrate(con)
    return con


def _migrate(con):
    """Add columns that older databases don't have yet."""
    have = {r["name"] for r in con.execute("PRAGMA table_info(bookings)")}
    for col, ddl in (("feed_id", "INTEGER REFERENCES feeds(id)"),
                     ("external_uid", "TEXT"),
                     ("price_estimated", "INTEGER NOT NULL DEFAULT 0")):
        if col not in have:
            con.execute(f"ALTER TABLE bookings ADD COLUMN {col} {ddl}")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS bookings_feed_uid ON bookings(feed_id, external_uid)")
    have = {r["name"] for r in con.execute("PRAGMA table_info(units)")}
    for col in ("airbnb_id", "title"):
        if col not in have:
            con.execute(f"ALTER TABLE units ADD COLUMN {col} TEXT")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS units_airbnb_id ON units(airbnb_id)")
    con.commit()


def parse_date(s):
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        raise BookingError(f"Not a valid date: {s!r} (use YYYY-MM-DD)")


# --------------------------------------------------------------------------
# Setup data
# --------------------------------------------------------------------------

def setup(con):
    return {
        "buildings": [dict(r) for r in con.execute("SELECT * FROM buildings ORDER BY name")],
        "units": [dict(r) for r in con.execute(
            "SELECT u.*, b.name AS building FROM units u JOIN buildings b ON b.id = u.building_id "
            "ORDER BY b.name, u.name")],
        "cleaners": [dict(r) for r in con.execute("SELECT * FROM cleaners ORDER BY id")],
        "gap": {"min": GAP_MIN_NIGHTS, "max": GAP_MAX_NIGHTS, "discount": GAP_DISCOUNT},
    }


def rename_cleaner(con, cleaner_id, name):
    name = (name or "").strip()
    if not name:
        raise BookingError("Name can't be empty")
    con.execute("UPDATE cleaners SET name = ? WHERE id = ?", (name, cleaner_id))
    con.commit()


# --------------------------------------------------------------------------
# Bookings + cleaner assignment
# --------------------------------------------------------------------------

def pick_cleaner(con, unit_id, day):
    """Choose who cleans `unit_id` on `day`.

    1. If that unit already has a job that day (a turnover: someone moves out,
       someone else moves in), the same person does both.
    2. Otherwise, whoever has the fewest units to clean that day.
    3. Tie: the cleaner whose home building this is.
    4. Tie: fewest units across the surrounding week (keeps it fair).
    """
    same_unit = con.execute(
        "SELECT cleaner_id FROM tasks WHERE unit_id = ? AND day = ? AND cleaner_id IS NOT NULL LIMIT 1",
        (unit_id, day)).fetchone()
    if same_unit:
        return same_unit[0]

    building_id = con.execute("SELECT building_id FROM units WHERE id = ?", (unit_id,)).fetchone()[0]
    d = parse_date(day)
    week_start = (d - dt.timedelta(days=3)).isoformat()
    week_end = (d + dt.timedelta(days=3)).isoformat()
    rows = con.execute(
        """SELECT c.id, c.home_building_id,
             (SELECT COUNT(DISTINCT t.unit_id) FROM tasks t WHERE t.cleaner_id = c.id AND t.day = ?) AS today,
             (SELECT COUNT(*) FROM tasks t WHERE t.cleaner_id = c.id AND t.day BETWEEN ? AND ?) AS week
           FROM cleaners c""",
        (day, week_start, week_end)).fetchall()
    if not rows:
        return None
    best = min(rows, key=lambda r: (r["today"], r["home_building_id"] != building_id, r["week"], r["id"]))
    return best["id"]


def _check_total(total):
    try:
        total = float(total)
    except (TypeError, ValueError):
        raise BookingError("Total price must be a number")
    if total < 0:
        raise BookingError("Total price can't be negative")
    return total


def check_overlap(con, unit_id, check_in, check_out, ignore_id=None):
    clash = con.execute(
        "SELECT guest, check_in, check_out FROM bookings "
        "WHERE unit_id = ? AND check_in < ? AND check_out > ? AND id IS NOT ?",
        (unit_id, check_out, check_in, ignore_id)).fetchone()
    if clash:
        raise BookingError(f"Overlaps {clash['guest']} ({clash['check_in']} to {clash['check_out']})")


def _create_tasks(con, booking_id, unit_id, check_in, check_out):
    for kind, day in (("move_in", check_in), ("move_out", check_out)):
        con.execute(
            "INSERT INTO tasks (booking_id, unit_id, day, kind, cleaner_id) VALUES (?, ?, ?, ?, ?)",
            (booking_id, unit_id, day, kind, pick_cleaner(con, unit_id, day)))


def add_booking(con, unit_id, guest, check_in, check_out, total, source="Airbnb",
                feed_id=None, external_uid=None, price_estimated=False, commit=True):
    ci, co = parse_date(check_in), parse_date(check_out)
    if co <= ci:
        raise BookingError("Check-out must be after check-in")
    guest = (guest or "").strip()
    if not guest:
        raise BookingError("Guest name is required")
    total = _check_total(total)
    if not con.execute("SELECT 1 FROM units WHERE id = ?", (unit_id,)).fetchone():
        raise BookingError("Unknown unit")
    check_overlap(con, unit_id, ci.isoformat(), co.isoformat())

    cur = con.execute(
        "INSERT INTO bookings (unit_id, guest, check_in, check_out, total, source, feed_id, external_uid, price_estimated) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (unit_id, guest, ci.isoformat(), co.isoformat(), total, source or "Airbnb",
         feed_id, external_uid, 1 if price_estimated else 0))
    booking_id = cur.lastrowid
    _create_tasks(con, booking_id, unit_id, ci.isoformat(), co.isoformat())
    if commit:
        con.commit()
    return booking_id


def move_booking(con, booking_id, check_in, check_out):
    """Change a booking's dates. Its cleaning jobs are rebuilt and reassigned."""
    b = con.execute("SELECT unit_id FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if parse_date(check_out) <= parse_date(check_in):
        raise BookingError("Check-out must be after check-in")
    check_overlap(con, b["unit_id"], check_in, check_out, ignore_id=booking_id)
    con.execute("UPDATE bookings SET check_in = ?, check_out = ? WHERE id = ?", (check_in, check_out, booking_id))
    con.execute("DELETE FROM tasks WHERE booking_id = ?", (booking_id,))
    _create_tasks(con, booking_id, b["unit_id"], check_in, check_out)


def edit_booking(con, booking_id, guest=None, total=None):
    """Fix the guest name or the price (feeds don't include the price)."""
    if guest is not None:
        guest = guest.strip()
        if not guest:
            raise BookingError("Guest name is required")
        con.execute("UPDATE bookings SET guest = ? WHERE id = ?", (guest, booking_id))
    if total is not None:
        con.execute("UPDATE bookings SET total = ?, price_estimated = 0 WHERE id = ?",
                    (_check_total(total), booking_id))
    con.commit()


def delete_booking(con, booking_id):
    con.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
    con.commit()


def list_bookings(con, start, end):
    """Bookings with at least one night in [start, end)."""
    rows = [dict(r) for r in con.execute(
        """SELECT b.*, u.name AS unit, bl.name AS building
           FROM bookings b JOIN units u ON u.id = b.unit_id JOIN buildings bl ON bl.id = u.building_id
           WHERE b.check_in < ? AND b.check_out > ? ORDER BY b.check_in""", (end, start))]
    by_id = {b["id"]: b for b in rows}
    if by_id:
        marks = ",".join("?" * len(by_id))
        for t in con.execute(f"SELECT * FROM tasks WHERE booking_id IN ({marks})", list(by_id)):
            by_id[t["booking_id"]][t["kind"]] = dict(t)
    return rows


def update_task(con, task_id, cleaner_id=None, done=None):
    """Reassign or tick off a job. A turnover (same unit, same day) moves together."""
    t = con.execute("SELECT unit_id, day FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not t:
        raise BookingError("Unknown task")
    if cleaner_id is not None:
        con.execute("UPDATE tasks SET cleaner_id = ? WHERE unit_id = ? AND day = ?",
                    (cleaner_id, t["unit_id"], t["day"]))
    if done is not None:
        con.execute("UPDATE tasks SET done = ? WHERE unit_id = ? AND day = ?",
                    (1 if done else 0, t["unit_id"], t["day"]))
    con.commit()


def list_tasks(con, start, end):
    """Cleaning jobs from start to end (inclusive)."""
    return [dict(r) for r in con.execute(
        """SELECT t.*, u.name AS unit, bl.name AS building, b.guest
           FROM tasks t JOIN units u ON u.id = t.unit_id JOIN buildings bl ON bl.id = u.building_id
           JOIN bookings b ON b.id = t.booking_id
           WHERE t.day BETWEEN ? AND ?
           ORDER BY t.day, bl.name, u.name, t.kind DESC""", (start, end))]


# --------------------------------------------------------------------------
# Gaps
# --------------------------------------------------------------------------

def find_gaps(con, today=None):
    """Short empty stretches (GAP_MIN..GAP_MAX nights) between two bookings."""
    today = today or dt.date.today()
    rows = con.execute(
        """SELECT b.unit_id, b.check_in, b.check_out, u.name AS unit, u.base_rate, bl.name AS building
           FROM bookings b JOIN units u ON u.id = b.unit_id JOIN buildings bl ON bl.id = u.building_id
           ORDER BY b.unit_id, b.check_in""").fetchall()
    gaps = []
    prev = None
    for r in rows:
        if prev is not None and prev["unit_id"] == r["unit_id"]:
            start, end = parse_date(prev["check_out"]), parse_date(r["check_in"])
            nights = (end - start).days
            if GAP_MIN_NIGHTS <= nights <= GAP_MAX_NIGHTS:
                discount = GAP_DISCOUNT.get(nights, 0)
                gaps.append({
                    "unit_id": r["unit_id"], "unit": r["unit"], "building": r["building"],
                    "start": start.isoformat(), "end": end.isoformat(), "nights": nights,
                    "base_rate": r["base_rate"], "discount": discount,
                    "suggested_rate": round(r["base_rate"] * (1 - discount)),
                    "upcoming": end > today,
                })
        prev = r
    gaps.sort(key=lambda g: (g["start"], g["building"], g["unit"]))
    return gaps


# --------------------------------------------------------------------------
# Revenue
# --------------------------------------------------------------------------

def _add_months(d, n):
    m = d.month - 1 + n
    return dt.date(d.year + m // 12, m % 12 + 1, 1)


def revenue_report(con, month):
    """Revenue for `month` (YYYY-MM) plus a 12-month trend.

    A booking's total is spread evenly over its nights, so a stay from
    Jan 30 to Feb 3 counts 2 nights in January and 2 in February.
    """
    try:
        first = dt.date.fromisoformat(month + "-01")
    except ValueError:
        raise BookingError("Month must be YYYY-MM")

    units = [dict(r) for r in con.execute(
        "SELECT u.id, u.name, u.building_id, bl.name AS building FROM units u "
        "JOIN buildings bl ON bl.id = u.building_id ORDER BY bl.name, u.name")]
    buildings = sorted({u["building"] for u in units})
    months = [_add_months(first, k).strftime("%Y-%m") for k in range(-5, 7)]
    wanted = set(months)

    by_month = defaultdict(lambda: [0.0, 0])
    by_unit = defaultdict(lambda: [0.0, 0])
    for b in con.execute("SELECT unit_id, check_in, check_out, total FROM bookings"):
        ci, co = parse_date(b["check_in"]), parse_date(b["check_out"])
        nights = (co - ci).days
        rate = b["total"] / nights
        for i in range(nights):
            key = (ci + dt.timedelta(days=i)).strftime("%Y-%m")
            if key in wanted:
                by_month[key][0] += rate
                by_month[key][1] += 1
                if key == month:
                    by_unit[b["unit_id"]][0] += rate
                    by_unit[b["unit_id"]][1] += 1

    def summary(revenue, nights, available):
        return {
            "revenue": round(revenue, 2),
            "nights": nights,
            "available": available,
            "occupancy": round(nights / available, 4) if available else 0,
            "adr": round(revenue / nights, 2) if nights else 0,  # average daily rate
        }

    def days_in(key):
        y, m = map(int, key.split("-"))
        return calendar.monthrange(y, m)[1]

    trend = [{"month": k, **summary(*by_month[k], len(units) * days_in(k))} for k in months]

    days = days_in(month)
    unit_rows = []
    per_building = defaultdict(lambda: [0.0, 0, 0])
    for u in units:
        rev, nights = by_unit[u["id"]]
        unit_rows.append({"unit": u["name"], "building": u["building"], **summary(rev, nights, days)})
        pb = per_building[u["building"]]
        pb[0] += rev
        pb[1] += nights
        pb[2] += days
    building_rows = [{"building": b, **summary(*per_building[b])} for b in buildings]

    month_end = _add_months(first, 1).isoformat()
    estimated = con.execute(
        "SELECT COUNT(*) FROM bookings WHERE price_estimated = 1 AND check_in < ? AND check_out > ?",
        (month_end, first.isoformat())).fetchone()[0]

    return {
        "month": month,
        "estimated_bookings": estimated,
        "total": summary(*by_month[month], len(units) * days),
        "trend": trend,
        "buildings": building_rows,
        "units": sorted(unit_rows, key=lambda r: -r["revenue"]),
    }
