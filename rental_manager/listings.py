"""Load units from airbnb_listings.csv.

Edit the first three columns of the CSV (name, building, base_rate), then run:

    python3 listings.py

Units are matched by Airbnb listing ID, so this updates names, buildings and
rates without touching bookings or cleaning jobs. New rows become new units.
Units missing from the CSV are left alone (and listed, so you can decide).
"""
import csv
from pathlib import Path

import core

CSV_PATH = Path(__file__).with_name("airbnb_listings.csv")


def read_csv(path=CSV_PATH):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    problems = []
    for n, r in enumerate(rows, start=2):  # row 1 is the header
        if not (r.get("listing_id") or "").strip():
            problems.append(f"row {n}: missing listing_id")
        if not (r.get("name") or "").strip():
            problems.append(f"row {n}: missing name")
        try:
            float(r.get("base_rate") or "")
        except ValueError:
            problems.append(f"row {n}: base_rate {r.get('base_rate')!r} is not a number")
    if problems:
        raise core.BookingError("Fix airbnb_listings.csv first:\n  " + "\n  ".join(problems))
    return rows


def csv_metadata(path=CSV_PATH):
    """Read optional listing metadata (type, rating, reviews) from the CSV by listing_id."""
    p = Path(path)
    if not p.exists():
        return {}
    meta = {}
    try:
        with open(p, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                lid = (r.get("listing_id") or "").strip()
                if not lid:
                    continue
                rating = (r.get("rating") or "").strip()
                reviews = (r.get("reviews") or "").strip()
                meta[lid] = {
                    "type": (r.get("type") or "").strip() or None,
                    "rating": float(rating) if rating else None,
                    "reviews": int(reviews) if reviews.isdigit() else 0,
                }
    except (OSError, ValueError):
        return {}
    return meta


def import_listings(con, path=CSV_PATH):
    rows = read_csv(path)
    added = updated = 0
    for r in rows:
        building = (r.get("building") or "").strip() or "Unassigned"
        con.execute("INSERT OR IGNORE INTO buildings (name) VALUES (?)", (building,))
        building_id = con.execute("SELECT id FROM buildings WHERE name = ?", (building,)).fetchone()[0]
        values = (building_id, r["name"].strip(), float(r["base_rate"]), r.get("title", "").strip())
        listing_id = r["listing_id"].strip()
        if con.execute("SELECT 1 FROM units WHERE airbnb_id = ?", (listing_id,)).fetchone():
            con.execute("UPDATE units SET building_id = ?, name = ?, base_rate = ?, title = ? WHERE airbnb_id = ?",
                        (*values, listing_id))
            updated += 1
        else:
            con.execute("INSERT INTO units (building_id, name, base_rate, title, airbnb_id) VALUES (?, ?, ?, ?, ?)",
                        (*values, listing_id))
            added += 1
    # Buildings nobody uses any more (e.g. "Unassigned" after you fill in the column)
    con.execute("UPDATE cleaners SET home_building_id = NULL WHERE home_building_id NOT IN "
                "(SELECT DISTINCT building_id FROM units)")
    con.execute("DELETE FROM buildings WHERE id NOT IN (SELECT DISTINCT building_id FROM units)")
    con.commit()
    ids = {r["listing_id"].strip() for r in rows}
    extra = [u["name"] for u in con.execute("SELECT name, airbnb_id FROM units") if u["airbnb_id"] not in ids]
    return {"added": added, "updated": updated, "not_in_csv": extra}


def update_unit(con, unit_id, name, building, base_rate, path=CSV_PATH):
    """Edit a room from the app. The CSV is updated too, so listings.py won't undo it."""
    name, building = (name or "").strip(), (building or "").strip() or "Unassigned"
    if not name:
        raise core.BookingError("Room name can't be empty")
    try:
        base_rate = float(base_rate)
    except (TypeError, ValueError):
        raise core.BookingError("Nightly rate must be a number")
    if base_rate < 0:
        raise core.BookingError("Nightly rate can't be negative")
    unit = con.execute("SELECT airbnb_id FROM units WHERE id = ?", (unit_id,)).fetchone()
    if not unit:
        raise core.BookingError("Unknown room")

    con.execute("INSERT OR IGNORE INTO buildings (name) VALUES (?)", (building,))
    building_id = con.execute("SELECT id FROM buildings WHERE name = ?", (building,)).fetchone()[0]
    con.execute("UPDATE units SET name = ?, building_id = ?, base_rate = ? WHERE id = ?",
                (name, building_id, base_rate, unit_id))
    con.execute("UPDATE cleaners SET home_building_id = NULL WHERE home_building_id NOT IN "
                "(SELECT DISTINCT building_id FROM units)")
    con.execute("DELETE FROM buildings WHERE id NOT IN (SELECT DISTINCT building_id FROM units)")
    con.commit()

    if unit["airbnb_id"] and Path(path).exists():
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fields, rows = reader.fieldnames, list(reader)
        for r in rows:
            if r["listing_id"].strip() == unit["airbnb_id"]:
                r.update(name=name, building=building, base_rate=f"{base_rate:g}")
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    con = core.connect()
    try:
        r = import_listings(con)
    except core.BookingError as e:
        raise SystemExit(str(e))
    print(f"{r['added']} units added, {r['updated']} updated.")
    if r["not_in_csv"]:
        print(f"In the app but not in the CSV (left alone): {', '.join(r['not_in_csv'])}")
