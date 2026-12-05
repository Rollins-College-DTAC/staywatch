"""Create a fresh database: units from airbnb_listings.csv, 2 cleaners, sample bookings.

Run:  python3 seed.py           (with made-up sample bookings, wipes airbnb.db)
      python3 seed.py --empty   (units and cleaners only, no bookings, wipes airbnb.db)

To change unit names, buildings or rates later WITHOUT wiping bookings,
edit airbnb_listings.csv and run python3 listings.py instead.
"""
import datetime as dt
import random
import sys

import core
import listings

CLEANERS = [
    # (name, home building as written in the CSV's building column, or None)
    ("Jose", None),
    ("Miguel", None),
]

GUESTS = ["Rossi", "Smith", "Garcia", "Müller", "Nguyen", "Kim", "Johnson", "Bianchi", "Dubois",
          "Silva", "Kowalski", "Brown", "Ricci", "Tanaka", "Lopez", "Novak", "Murphy", "Costa",
          "Jensen", "Patel", "Okafor", "Russo", "Clark", "Ferrari", "Sato", "Walsh", "Moreau"]


def seed(empty=False, start=dt.date(2026, 10, 1), end=dt.date(2027, 3, 31)):
    core.DB_PATH.unlink(missing_ok=True)
    con = core.connect()
    listings.import_listings(con)
    for name, home in CLEANERS:
        row = con.execute("SELECT id FROM buildings WHERE name = ?", (home,)).fetchone() if home else None
        con.execute("INSERT INTO cleaners (name, home_building_id) VALUES (?, ?)", (name, row[0] if row else None))
    con.commit()

    if empty:
        return con

    rng = random.Random(42)
    for u in con.execute("SELECT id, base_rate FROM units").fetchall():
        day = start + dt.timedelta(days=rng.randint(0, 4))
        while day < end:
            stay = rng.choice([2, 2, 3, 3, 3, 4, 4, 5, 6, 7])
            rate = u["base_rate"] * rng.uniform(0.85, 1.25)
            check_out = day + dt.timedelta(days=stay)
            core.add_booking(con, u["id"], rng.choice(GUESTS), day.isoformat(), check_out.isoformat(),
                             round(rate * stay), rng.choice(["Airbnb", "Airbnb", "Airbnb", "Direct"]), commit=False)
            # Empty nights before the next guest: mostly back-to-back, some short gaps, a few long ones.
            day = check_out + dt.timedelta(days=rng.choice([0, 0, 0, 0, 1, 1, 2, 3, 5, 8]))
    con.commit()
    return con


if __name__ == "__main__":
    con = seed(empty="--empty" in sys.argv)
    n_units = con.execute("SELECT COUNT(*) FROM units").fetchone()[0]
    n_bookings = con.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
    print(f"Created {core.DB_PATH.name}: {n_units} units, {n_bookings} bookings")
