"""Fake Airbnb for demos.

Pretends to be Airbnb: keeps its own list of reservations for every listing and
serves them as calendar feeds in the same format Airbnb's "Export calendar"
link uses. The app connects to these feeds and syncs them exactly the way it
will sync real ones, so nothing in the sync code is faked.

    python3 demo.py          start (or restart) the demo: wipes ALL bookings and feeds
    python3 demo.py --off    remove demo feeds and demo bookings (before going live)

While the app runs, the Feeds tab has a "Simulate Airbnb activity" button that
makes new bookings, a cancellation and a date change appear on the fake Airbnb.
Then ⟳ Sync pulls them in.

Like the real feed, the demo feed has no prices or guest names.
"""
import datetime as dt
import os
import random
import re
import string

import core
import sync

DEMO_PATH = "/demo/airbnb/calendar/ical/"

SCHEMA = """
CREATE TABLE IF NOT EXISTS demo_reservations (
  id INTEGER PRIMARY KEY,
  listing_id TEXT NOT NULL,
  uid TEXT NOT NULL UNIQUE,
  code TEXT,
  check_in TEXT NOT NULL,
  check_out TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'reserved',   -- 'reserved' or 'blocked' (owner block)
  cancelled INTEGER NOT NULL DEFAULT 0,
  phone4 TEXT
);
"""


def _setup(con):
    con.executescript(SCHEMA)


def feed_url(listing_id, port=None):
    port = port or int(os.environ.get("PORT", 8000))
    return f"http://localhost:{port}{DEMO_PATH}{listing_id}.ics"


def is_demo_url(url):
    return DEMO_PATH in (url or "")


def _code(rng):
    return "HM" + "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(8))


def _uid(rng):
    return "".join(rng.choice("0123456789abcdef") for _ in range(12)) + "-" + \
        "".join(rng.choice("0123456789abcdef") for _ in range(32)) + "@airbnb.com"


def _add(con, rng, listing_id, check_in, check_out, kind="reserved"):
    con.execute(
        "INSERT INTO demo_reservations (listing_id, uid, code, check_in, check_out, kind, phone4) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (listing_id, _uid(rng), _code(rng) if kind == "reserved" else None,
         check_in.isoformat(), check_out.isoformat(), kind, f"{rng.randint(0, 9999):04d}"))


def _is_free(con, listing_id, check_in, check_out):
    return not con.execute(
        "SELECT 1 FROM demo_reservations WHERE listing_id = ? AND cancelled = 0 "
        "AND check_in < ? AND check_out > ?",
        (listing_id, check_out.isoformat(), check_in.isoformat())).fetchone()


# --------------------------------------------------------------------------
# The fake Airbnb's data
# --------------------------------------------------------------------------

def generate(con, today=None, seed=None):
    """Fill the fake Airbnb with ~6 months of reservations per listing."""
    _setup(con)
    today = today or dt.date.today()
    rng = random.Random(seed)
    con.execute("DELETE FROM demo_reservations")
    listings = [r[0] for r in con.execute("SELECT airbnb_id FROM units WHERE airbnb_id IS NOT NULL")]
    for lid in listings:
        day = today - dt.timedelta(days=45 - rng.randint(0, 3))
        while day < today + dt.timedelta(days=150):
            if rng.random() < 0.04:  # owner blocks the calendar (maintenance, friends)
                end = day + dt.timedelta(days=rng.randint(2, 5))
                _add(con, rng, lid, day, end, "blocked")
            else:
                end = day + dt.timedelta(days=rng.choice([2, 3, 3, 4, 4, 5, 6, 7, 10]))
                _add(con, rng, lid, day, end)
            gap = rng.choice([0, 0, 0, 0, 1, 1, 2, 3, 4, 6, 9])
            if end > today + dt.timedelta(days=60):  # far-out dates aren't booked up yet
                gap += rng.randint(0, 8)
            day = end + dt.timedelta(days=gap)
    con.commit()
    return len(listings)


def simulate_activity(con, today=None, new=3, seed=None):
    """What might happen on Airbnb in an afternoon: new bookings, a cancellation, a date change."""
    _setup(con)
    today = today or dt.date.today()
    rng = random.Random(seed)
    names = {r["airbnb_id"]: r["name"] for r in con.execute("SELECT airbnb_id, name FROM units WHERE airbnb_id IS NOT NULL")}
    if not names:
        return []
    events = []

    for _ in range(new):
        for _attempt in range(200):
            lid = rng.choice(list(names))
            start = today + dt.timedelta(days=rng.randint(1, 120))
            end = start + dt.timedelta(days=rng.randint(2, 6))
            if _is_free(con, lid, start, end):
                _add(con, rng, lid, start, end)
                events.append(f"New booking: {names[lid]}, {start:%b %d} to {end:%b %d}")
                break

    future = con.execute(
        "SELECT * FROM demo_reservations WHERE cancelled = 0 AND kind = 'reserved' AND check_in > ?",
        (today.isoformat(),)).fetchall()
    if future:
        r = rng.choice(future)
        con.execute("UPDATE demo_reservations SET cancelled = 1 WHERE id = ?", (r["id"],))
        events.append(f"Cancelled: {names.get(r['listing_id'], r['listing_id'])}, "
                      f"{core.parse_date(r['check_in']):%b %d} to {core.parse_date(r['check_out']):%b %d}")
        for r in rng.sample(future, min(len(future), 20)):
            if r["cancelled"]:
                continue
            ci, co = core.parse_date(r["check_in"]), core.parse_date(r["check_out"])
            new_co = co + dt.timedelta(days=1)  # guest stays one more night
            if _is_free(con, r["listing_id"], co, new_co):
                con.execute("UPDATE demo_reservations SET check_out = ? WHERE id = ?", (new_co.isoformat(), r["id"]))
                events.append(f"Extended: {names.get(r['listing_id'], r['listing_id'])} now checks out {new_co:%b %d}")
                break
    con.commit()
    return events


# --------------------------------------------------------------------------
# The feed itself, in Airbnb's format
# --------------------------------------------------------------------------

def _fold(line):
    """iCal lines longer than 75 characters continue on the next line, starting with a space."""
    out = []
    while len(line) > 75:
        out.append(line[:75])
        line = " " + line[75:]
    out.append(line)
    return "\r\n".join(out)


def ics_for(con, listing_id, today=None):
    _setup(con)
    today = today or dt.date.today()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "PRODID:-//Airbnb Inc//Hosting Calendar 1.0//EN",
             "CALSCALE:GREGORIAN", "VERSION:2.0"]
    rows = con.execute(
        "SELECT * FROM demo_reservations WHERE listing_id = ? AND cancelled = 0 AND check_out >= ? ORDER BY check_in",
        (listing_id, (today - dt.timedelta(days=60)).isoformat()))
    for r in rows:
        lines += ["BEGIN:VEVENT", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{r['check_in'].replace('-', '')}",
                  f"DTEND;VALUE=DATE:{r['check_out'].replace('-', '')}"]
        if r["kind"] == "reserved":
            lines += ["SUMMARY:Reserved", f"UID:{r['uid']}",
                      _fold("DESCRIPTION:Reservation URL: https://www.airbnb.com/hosting/reservations/details/"
                            f"{r['code']}\\nPhone Number (Last 4 Digits): {r['phone4']}")]
        else:
            lines += ["SUMMARY:Airbnb (Not available)", f"UID:{r['uid']}"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def local_fetch(con):
    """A fetch function that reads demo feeds straight from the database (no web server needed)."""
    def fetch(url):
        m = re.search(re.escape(DEMO_PATH) + r"(\d+)\.ics", url)
        return ics_for(con, m[1]) if m else sync.fetch_url(url)
    return fetch


# --------------------------------------------------------------------------
# Turning the demo on and off
# --------------------------------------------------------------------------

def start(con, seed=None):
    """Wipe all bookings and feeds, connect every listing to its demo feed, and sync."""
    con.execute("DELETE FROM bookings")  # cleaning jobs go with them
    con.execute("DELETE FROM feeds")
    con.commit()
    generate(con, seed=seed)
    for u in con.execute("SELECT id, airbnb_id FROM units WHERE airbnb_id IS NOT NULL").fetchall():
        con.execute("INSERT INTO feeds (unit_id, url, source) VALUES (?, ?, 'Airbnb')",
                    (u["id"], feed_url(u["airbnb_id"])))
    con.commit()
    return sync.sync_all(con, fetch=local_fetch(con))


def stop(con):
    """Remove demo feeds and everything they imported."""
    ids = [r["id"] for r in con.execute("SELECT id, url FROM feeds") if is_demo_url(r["url"])]
    for fid in ids:
        con.execute("DELETE FROM bookings WHERE feed_id = ?", (fid,))
        con.execute("DELETE FROM feeds WHERE id = ?", (fid,))
    con.execute("DROP TABLE IF EXISTS demo_reservations")
    con.commit()
    return len(ids)


if __name__ == "__main__":
    import sys
    con = core.connect()
    if "--off" in sys.argv:
        print(f"Removed {stop(con)} demo feeds and their bookings.")
    else:
        results = start(con)
        added = sum(r["added"] for r in results)
        problems = sum(len(r["problems"]) for r in results)
        print(f"Demo on: {len(results)} listings connected to the fake Airbnb, {added} bookings imported"
              + (f", {problems} problems" if problems else "") + ".")
