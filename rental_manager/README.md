# Rental Manager

Calendar, cleaner scheduling, gap pricing and revenue for 35 units in 2 buildings.
Python standard library + SQLite. Nothing to install.

## Run

```bash
python3 app.py
```

Open http://localhost:8000. The first run creates `airbnb.db` with sample bookings.

## Units come from `airbnb_listings.csv`

The 44 listings were collected from the host's public Airbnb profile. Edit the first three columns:

- `name`: short label shown on the calendar (e.g. `Studio 01`, `A-101`)
- `building`: which building it's in. Everything starts as `Unassigned`.
- `base_rate`: nightly rate used for gap pricing and for estimating feed bookings. **These are placeholders** (studio 140, 1BR 170, apartment 160, villa 350).

Then run `python3 listings.py`. It matches rows by `listing_id`, so bookings and cleaning jobs are kept.
Delete rows for listings you don't manage before you start, or run `python3 seed.py --empty` to wipe everything and start clean (removes the sample bookings too).

## Demo mode (simulated Airbnb)

For demos before the real links are in: **Feeds** tab → **Start demo**, or `python3 demo.py`.

- Every room gets connected to a fake Airbnb built into the app (`/demo/airbnb/calendar/ical/<listing id>.ics`). It serves calendar feeds in the same format as Airbnb's Export calendar link, so the app syncs them with the same code it will use for real ones.
- **Simulate Airbnb activity** makes 3 new bookings, 1 cancellation and 1 extension happen on the fake Airbnb. Then **⟳ Sync** pulls them in and assigns cleaners.
- A pink **DEMO DATA** badge shows in the header while it's on.
- Starting the demo deletes every booking and feed in the app. Prices are estimates (base rate × nights), just like real feeds.

Going live: **Turn off demo** (or `python3 demo.py --off`), then add each room's real Airbnb link.

## Pull bookings from Airbnb automatically

1. In Airbnb, open a listing: **Availability** → **Connect calendars** → **Export calendar**. Copy the link.
2. In the app, open **Feeds**, pick the unit, paste the link, click **Add & sync**.
3. Repeat for each unit (VRBO and Booking.com export links work too; a unit can have several).

The app re-checks every feed every 60 minutes while it's running (`SYNC_MINUTES=15 python3 app.py` to change it, `0` to turn it off), or on demand with **⟳ Sync**, or from the command line with `python3 sync.py`.

- New reservation: added, cleaners assigned.
- Dates changed: moved, cleaning jobs rebuilt (any manual reassignment for that stay is reset).
- Gone from the feed before check-out: treated as cancelled and deleted. Finished stays are kept.
- Owner blocks ("Not available") are skipped.
- Overlaps with a booking you typed in by hand are not imported; they show as a problem on the Feeds tab.

Limits: Airbnb's feed has dates and a reservation code only. **No price and no guest name.** Imported bookings get an estimated price (base rate × nights), marked "estimated", until you click the booking and type the real total. The Revenue tab tells you how many estimates are in the month. Airbnb also updates its export feed on its own schedule (often every few hours), so a brand-new booking can take a while to show up.

## How it works

- **Cleaner assignment** (`core.pick_cleaner`): every booking creates a move-in job (check-in day) and a move-out job (check-out day).
  If the same unit already has a job that day, it's a turnover and the same person does both.
  Otherwise the job goes to whoever has fewer units that day, then whoever's home building it is, then whoever has fewer jobs that week.
  You can reassign any job from the Cleaning tab or by clicking a booking.
- **Gaps** (`core.find_gaps`): 1–3 empty nights between two bookings. Suggested price is the base rate minus 25% / 20% / 15% for 1 / 2 / 3 nights. Change `GAP_DISCOUNT` in `core.py`.
- **Revenue** (`core.revenue_report`): each booking's total is spread evenly over its nights, so a stay across month-end is split between months. Occupancy = booked nights / (units × days).
- Currency: `CURRENCY` at the top of the `<script>` in `static/index.html`.

## Test

```bash
python3 -m unittest -v
```
