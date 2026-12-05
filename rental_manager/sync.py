"""Import bookings from calendar feeds (iCal / .ics links).

Airbnb: Listing > Availability > Connect calendars > Export calendar gives a link
like https://www.airbnb.com/calendar/ical/12345.ics?s=abc. VRBO and Booking.com
have the same kind of export link.

What a feed tells us: check-in, check-out, and a reservation code.
What it does NOT tell us: the price or the guest's name. Imported bookings get an
estimated price (base rate x nights) until you type in the real one.

Run once from the command line:  python3 sync.py
"""
import datetime as dt
import re
import urllib.parse
import urllib.request

import core

# Feed events with these words are owner blocks or "closed" dates, not guests.
BLOCK_WORDS = ("not available", "blocked", "closed", "unavailable")


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def _unescape(v):
    return v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _date(value):
    m = re.match(r"(\d{4})(\d{2})(\d{2})", value)
    if not m:
        raise ValueError(f"bad date {value!r}")
    return dt.date(int(m[1]), int(m[2]), int(m[3]))


def parse_ics(text):
    """Return a list of events: uid, start, end, summary, description, blocked, code."""
    text = re.sub(r"\r?\n[ \t]", "", text)  # long lines are folded onto the next line
    raw, cur = [], None
    for line in text.splitlines():
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT":
            if cur is not None:
                raw.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            name, value = line.split(":", 1)
            cur[name.split(";")[0].upper()] = _unescape(value)

    events = []
    for e in raw:
        try:
            start = _date(e["DTSTART"])
            end = _date(e["DTEND"]) if "DTEND" in e else start + dt.timedelta(days=1)
        except (KeyError, ValueError):
            continue
        summary = e.get("SUMMARY", "").strip()
        description = e.get("DESCRIPTION", "")
        code = re.search(r"/details/([A-Z0-9]+)", description)
        events.append({
            "uid": e.get("UID") or f"{start}-{end}-{summary}",
            "start": start, "end": end, "summary": summary, "description": description,
            "blocked": any(w in summary.lower() for w in BLOCK_WORDS),
            "code": code[1] if code else None,
        })
    return events


def guest_label(event, source):
    if event["code"]:
        return f"{source} {event['code']}"
    name = re.sub(r"^(reserved|booked)\s*[-:]?\s*", "", event["summary"], flags=re.I).strip()
    return name or f"{source} guest"


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------

def check_url(url):
    p = urllib.parse.urlparse((url or "").strip())
    local = p.hostname in ("localhost", "127.0.0.1")
    if not p.hostname or not (p.scheme == "https" or (p.scheme == "http" and local)):
        raise core.BookingError("Feed link must start with https://")
    return url.strip()


def fetch_url(url):
    req = urllib.request.Request(check_url(url), headers={"User-Agent": "rental-manager/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read(5_000_000).decode("utf-8", "replace")


# --------------------------------------------------------------------------
# Feeds
# --------------------------------------------------------------------------

def guess_source(url):
    host = urllib.parse.urlparse(url).hostname or ""
    for key, name in (("airbnb", "Airbnb"), ("vrbo", "VRBO"), ("homeaway", "VRBO"), ("booking.com", "Booking.com")):
        if key in host:
            return name
    return "Calendar"


def list_feeds(con):
    return [dict(r) for r in con.execute(
        """SELECT f.*, u.name AS unit, bl.name AS building,
             (SELECT COUNT(*) FROM bookings b WHERE b.feed_id = f.id) AS bookings
           FROM feeds f JOIN units u ON u.id = f.unit_id JOIN buildings bl ON bl.id = u.building_id
           ORDER BY bl.name, u.name""")]


def add_feed(con, unit_id, url, source=None):
    url = check_url(url)
    if not con.execute("SELECT 1 FROM units WHERE id = ?", (unit_id,)).fetchone():
        raise core.BookingError("Unknown unit")
    if con.execute("SELECT 1 FROM feeds WHERE unit_id = ? AND url = ?", (unit_id, url)).fetchone():
        raise core.BookingError("That unit already has this feed")
    fid = con.execute("INSERT INTO feeds (unit_id, url, source) VALUES (?, ?, ?)",
                      (unit_id, url, source or guess_source(url))).lastrowid
    con.commit()
    return fid


def remove_feed(con, feed_id):
    """Stop syncing. Bookings already imported stay, as if typed in by hand."""
    con.execute("UPDATE bookings SET feed_id = NULL WHERE feed_id = ?", (feed_id,))
    con.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
    con.commit()


# --------------------------------------------------------------------------
# Sync
# --------------------------------------------------------------------------

def sync_feed(con, feed_id, fetch=fetch_url, today=None):
    """Bring one feed's bookings up to date. Returns counts and any problems.

    - New reservation in the feed: add it (cleaners get assigned).
    - Dates changed: move it (cleaning jobs are rebuilt).
    - Gone from the feed and not finished yet: cancelled, so delete it.
      Finished stays are kept, because feeds drop old reservations.
    """
    today = today or dt.date.today()
    feed = con.execute("SELECT f.*, u.base_rate FROM feeds f JOIN units u ON u.id = f.unit_id WHERE f.id = ?",
                       (feed_id,)).fetchone()
    result = {"feed_id": feed_id, "added": 0, "moved": 0, "cancelled": 0, "problems": []}
    try:
        events = parse_ics(fetch(feed["url"]))
    except Exception as e:  # network errors, bad links, etc.
        result["problems"].append(f"Couldn't read feed: {e}")
        _save_status(con, feed_id, result)
        return result

    existing = {r["external_uid"]: r for r in con.execute(
        "SELECT id, external_uid, check_in, check_out, guest FROM bookings WHERE feed_id = ?", (feed_id,))}
    seen = set()
    for ev in events:
        if ev["blocked"] or ev["end"] <= ev["start"]:
            continue
        seen.add(ev["uid"])
        ci, co = ev["start"].isoformat(), ev["end"].isoformat()
        old = existing.get(ev["uid"])
        try:
            if old is None:
                nights = (ev["end"] - ev["start"]).days
                core.add_booking(con, feed["unit_id"], guest_label(ev, feed["source"]), ci, co,
                                 round(feed["base_rate"] * nights), feed["source"], feed_id=feed_id,
                                 external_uid=ev["uid"], price_estimated=True, commit=False)
                result["added"] += 1
            elif (old["check_in"], old["check_out"]) != (ci, co):
                core.move_booking(con, old["id"], ci, co)
                # An estimated price follows the new length of stay. A price you typed in stays.
                con.execute("UPDATE bookings SET total = ? WHERE id = ? AND price_estimated = 1",
                            (round(feed["base_rate"] * (ev["end"] - ev["start"]).days), old["id"]))
                result["moved"] += 1
        except core.BookingError as e:
            result["problems"].append(f"{ci} to {co}: {e}")

    for uid, b in existing.items():
        if uid not in seen and core.parse_date(b["check_out"]) > today:
            con.execute("DELETE FROM bookings WHERE id = ?", (b["id"],))
            result["cancelled"] += 1

    con.commit()
    _save_status(con, feed_id, result)
    return result


def _save_status(con, feed_id, r):
    status = f"{r['added']} new, {r['moved']} changed, {r['cancelled']} cancelled"
    if r["problems"]:
        status += " | " + "; ".join(r["problems"])
    con.execute("UPDATE feeds SET last_sync = ?, status = ? WHERE id = ?",
                (dt.datetime.now().isoformat(timespec="minutes"), status, feed_id))
    con.commit()


def sync_all(con, fetch=fetch_url):
    return [sync_feed(con, f["id"], fetch) for f in con.execute("SELECT id FROM feeds").fetchall()]


if __name__ == "__main__":
    con = core.connect()
    feeds = {f["id"]: f for f in list_feeds(con)}
    if not feeds:
        print("No feeds yet. Add them in the Feeds tab.")
    for r in sync_all(con):
        f = feeds[r["feed_id"]]
        print(f"{f['building']} {f['unit']} ({f['source']}): {r['added']} new, {r['moved']} changed, "
              f"{r['cancelled']} cancelled" + "".join(f"\n  ! {p}" for p in r["problems"]))
