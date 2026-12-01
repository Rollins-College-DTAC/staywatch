"""Makes fake Airbnb-style monthly performance reports for the repo (simulated data only).

Usage: uv run python scripts/make_sample_reports.py

Writes sample_data/airbnb_monthly_reports/staywatch_monthly_YYYY-MM.csv, one file per month,
in the same layout as a host's real "Monthly report" export: a title line, 21 columns,
quoted numbers, percentages, mostly-blank year-over-year columns and negative YoY values
written with a leading quote ('-25%).

This script never reads real exports. The ranges below are rounded by hand from the shape
of a real portfolio (bookings about 1-6 a month, nightly rate about $105-$225, and so on);
every listing, ID, name and number is invented.
"""
import calendar
import csv
import random
from datetime import date
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "sample_data" / "airbnb_monthly_reports"
SEED = 8
MONTHS = [(2025, m) for m in range(10, 13)] + [(2026, m) for m in range(1, 10)]   # 12 months

COLUMNS = ["Listing ID", "Listing title", "Internal name", "Region", "Currency", "Bookings", "Bookings YoY",
           "Booking value", "Booking value YoY", "Nights booked", "Nights booked YoY", "Average daily rate",
           "Average daily rate YoY", "Average length of stay", "Average length of stay YoY",
           "Average booking window", "Average booking window YoY", "View to contact rate",
           "View to contact rate YoY", "Contact to book rate", "Contact to book rate YoY"]

# Invented listings: (title, internal name, region, base nightly rate, popularity)
LISTINGS = [
    ("Seagrape Studio with Plunge Pool", "Seagrape 1", "Aruba", 118, 1.0),
    ("Seagrape Studio near Eagle Beach", "Seagrape 2", "Aruba", 115, 0.9),
    ("Coral Loft with Rooftop Hammock", "Coral Loft", "Aruba", 165, 0.8),
    ("Palm Court Villa, Private Pool", "Palm Court", "Curaçao", 290, 0.5),
    ("Flamingo Flat, King Bed & Patio", "Flamingo", "Curaçao", 135, 1.1),
    ("Trade Winds Cottage by the Bay", "Trade Winds", "Curaçao", 210, 0.6),
    ("Cactus Garden Studio", "Cactus 3", "Aruba", 105, 1.2),
    ("Sunset Deck Apartment", "Sunset 4", "Aruba", 145, 0.9),
    ("Divi Tree Guesthouse", "Divi 5", "Aruba", 125, 0.8),
    ("Blue Lagoon One-Bedroom", "Lagoon 6", "Curaçao", 155, 0.7),
    ("Mangrove Hideaway Studio", "Mangrove 7", "Curaçao", 112, 1.0),
    ("Lighthouse View Suite", "Lighthouse 8", "Aruba", 185, 0.6),
]
SEASON = {1: 1.25, 2: 1.3, 3: 1.25, 4: 1.1, 5: 0.9, 6: 0.85, 7: 1.0, 8: 0.95, 9: 0.75, 10: 0.8, 11: 0.95,
          12: 1.3}


def money(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".") if x else "0"


def pct(x: float) -> str:
    """Percent text the way the export writes it; negatives get a leading quote."""
    text = f"{x:.2f}".rstrip("0").rstrip(".") + "%"
    return f"'{text}" if x < 0 else text


def yoy(rng: random.Random, low: float, high: float) -> str:
    return pct(rng.uniform(low, high)) if rng.random() < 0.06 else ""     # ~94% blank, like the export


def listing_id(rng: random.Random, i: int) -> str:
    return f"SW-L{i + 1:03d}"      # clearly fake: real Airbnb IDs are long numbers


def row(rng: random.Random, i: int, listing: tuple, month: int) -> list[str]:
    title, internal, region, base_rate, popularity = listing
    bookings = max(0, round(rng.gauss(3.2 * popularity * SEASON[month], 1.6)))
    los = round(rng.uniform(2, 8), 2) if bookings else 0
    nights = round(bookings * los)
    adr = round(base_rate * SEASON[month] ** 0.5 * rng.gauss(1, 0.08), 2) if nights else None
    value = round(adr * nights, 2) if adr else 0
    window = round(rng.uniform(3, 45), 2) if bookings else None
    view_to_contact = round(rng.uniform(2, 11), 2)
    contact_to_book = round(min(100.0, rng.uniform(45, 105)), 2) if bookings else 0
    if adr is not None and rng.random() < 0.03:
        adr = None                                    # the export sometimes leaves it blank
    return [listing_id(rng, i), title, internal if rng.random() > 0.1 else "", region, "USD",
            str(bookings), yoy(rng, -20, 300), money(value), yoy(rng, 25, 900), str(nights), yoy(rng, 10, 600),
            money(adr) if adr else "", yoy(rng, -5, 50), money(los), yoy(rng, -50, 70),
            money(window) if window else "", yoy(rng, -80, 300), pct(view_to_contact), yoy(rng, -70, 600),
            pct(contact_to_book), yoy(rng, -55, 300)]


def main() -> None:
    rng = random.Random(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    for year, month in MONTHS:
        last = calendar.monthrange(year, month)[1]
        path = OUT / f"staywatch_monthly_{year}-{month:02d}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            f.write(f"Monthly report from {date(year, month, 1)} to {date(year, month, last)}\n")
            writer = csv.writer(f, quoting=csv.QUOTE_ALL)
            writer.writerow(COLUMNS)
            for i, listing in enumerate(LISTINGS):
                writer.writerow(row(rng, i, listing, month))
    print(f"wrote {len(MONTHS)} fake monthly reports to {OUT.relative_to(OUT.parents[1])}/")


if __name__ == "__main__":
    main()
