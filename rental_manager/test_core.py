"""Run:  python3 -m unittest -v"""
import datetime as dt
import unittest

import core


def fresh():
    con = core.connect(":memory:")
    a = con.execute("INSERT INTO buildings (name) VALUES ('A')").lastrowid
    b = con.execute("INSERT INTO buildings (name) VALUES ('B')").lastrowid
    con.execute("INSERT INTO units (building_id, name, base_rate) VALUES (?, 'A1', 100)", (a,))
    con.execute("INSERT INTO units (building_id, name, base_rate) VALUES (?, 'A2', 100)", (a,))
    con.execute("INSERT INTO units (building_id, name, base_rate) VALUES (?, 'B1', 100)", (b,))
    con.execute("INSERT INTO cleaners (name, home_building_id) VALUES ('Ann', ?)", (a,))
    con.execute("INSERT INTO cleaners (name, home_building_id) VALUES ('Bea', ?)", (b,))
    con.commit()
    return con


def cleaner_of(con, booking_id, kind):
    return con.execute("SELECT c.name FROM tasks t JOIN cleaners c ON c.id = t.cleaner_id "
                       "WHERE booking_id = ? AND kind = ?", (booking_id, kind)).fetchone()[0]


class Bookings(unittest.TestCase):
    def test_creates_move_in_and_move_out_jobs(self):
        con = fresh()
        bid = core.add_booking(con, 1, "Rossi", "2026-12-10", "2026-12-13", 300)
        days = con.execute("SELECT kind, day FROM tasks WHERE booking_id = ? ORDER BY day", (bid,)).fetchall()
        self.assertEqual([tuple(r) for r in days], [("move_in", "2026-12-10"), ("move_out", "2026-12-13")])

    def test_rejects_overlap_but_allows_same_day_turnover(self):
        con = fresh()
        core.add_booking(con, 1, "Rossi", "2026-12-10", "2026-12-13", 300)
        with self.assertRaises(core.BookingError):
            core.add_booking(con, 1, "Smith", "2026-12-12", "2026-12-15", 300)
        core.add_booking(con, 1, "Smith", "2026-12-13", "2026-12-15", 200)  # checks in as Rossi leaves

    def test_rejects_bad_dates(self):
        con = fresh()
        with self.assertRaises(core.BookingError):
            core.add_booking(con, 1, "Rossi", "2026-12-13", "2026-12-13", 100)

    def test_home_building_wins_when_workload_is_equal(self):
        con = fresh()
        self.assertEqual(cleaner_of(con, core.add_booking(con, 1, "x", "2026-12-01", "2026-12-03", 1), "move_in"), "Ann")
        con2 = fresh()
        self.assertEqual(cleaner_of(con2, core.add_booking(con2, 3, "x", "2026-12-01", "2026-12-03", 1), "move_in"), "Bea")

    def test_busy_cleaner_gets_relieved(self):
        con = fresh()
        core.add_booking(con, 1, "x", "2026-12-01", "2026-12-03", 1)  # Ann, building A
        bid = core.add_booking(con, 2, "y", "2026-12-01", "2026-12-04", 1)  # also building A, Ann busy
        self.assertEqual(cleaner_of(con, bid, "move_in"), "Bea")

    def test_turnover_is_one_person(self):
        con = fresh()
        first = core.add_booking(con, 1, "x", "2026-12-01", "2026-12-05", 1)
        second = core.add_booking(con, 1, "y", "2026-12-05", "2026-12-08", 1)
        self.assertEqual(cleaner_of(con, first, "move_out"), cleaner_of(con, second, "move_in"))

    def test_reassign_moves_whole_turnover(self):
        con = fresh()
        first = core.add_booking(con, 1, "x", "2026-12-01", "2026-12-05", 1)
        second = core.add_booking(con, 1, "y", "2026-12-05", "2026-12-08", 1)
        task = con.execute("SELECT id FROM tasks WHERE booking_id = ? AND kind = 'move_out'", (first,)).fetchone()[0]
        core.update_task(con, task, cleaner_id=2)
        self.assertEqual(cleaner_of(con, second, "move_in"), "Bea")


class Gaps(unittest.TestCase):
    def test_flags_1_to_3_night_gaps_only(self):
        con = fresh()
        core.add_booking(con, 1, "a", "2026-12-01", "2026-12-04", 1)
        core.add_booking(con, 1, "b", "2026-12-06", "2026-12-08", 1)  # 2-night gap
        core.add_booking(con, 1, "c", "2026-12-08", "2026-12-10", 1)  # back-to-back
        core.add_booking(con, 1, "d", "2026-12-20", "2026-12-22", 1)  # 10-night gap, not flagged
        gaps = core.find_gaps(con, today=dt.date(2026, 11, 1))
        self.assertEqual([(g["start"], g["end"], g["nights"]) for g in gaps], [("2026-12-04", "2026-12-06", 2)])
        self.assertEqual(gaps[0]["suggested_rate"], 80)


class Revenue(unittest.TestCase):
    def test_splits_stay_across_months(self):
        con = fresh()
        core.add_booking(con, 1, "a", "2026-12-30", "2027-01-03", 400)  # 2 nights Dec, 2 nights Jan
        dec = core.revenue_report(con, "2026-12")
        self.assertEqual(dec["total"]["revenue"], 200)
        self.assertEqual(dec["total"]["nights"], 2)
        self.assertEqual(dec["total"]["available"], 3 * 31)
        jan = next(m for m in dec["trend"] if m["month"] == "2027-01")
        self.assertEqual(jan["revenue"], 200)


AIRBNB_ICS = """BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Airbnb Inc//Hosting Calendar 1.0//EN\r
BEGIN:VEVENT\r
DTEND;VALUE=DATE:20261213\r
DTSTART;VALUE=DATE:20261210\r
UID:aaa@airbnb.com\r
DESCRIPTION:Reservation URL: https://www.airbnb.com/hosting/reservations/details/HMABC123\\nPhone Number (L\r
 ast 4 Digits): 1234\r
SUMMARY:Reserved\r
END:VEVENT\r
BEGIN:VEVENT\r
DTEND;VALUE=DATE:20261220\r
DTSTART;VALUE=DATE:20261215\r
UID:bbb@airbnb.com\r
SUMMARY:Airbnb (Not available)\r
END:VEVENT\r
{extra}END:VCALENDAR\r
"""
EXTRA = "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:{s}\r\nDTEND;VALUE=DATE:{e}\r\nUID:ccc@airbnb.com\r\nSUMMARY:Reserved\r\nEND:VEVENT\r\n"


class FeedSync(unittest.TestCase):
    def setUp(self):
        import sync
        self.sync = sync
        self.con = fresh()
        self.feed = sync.add_feed(self.con, 1, "https://www.airbnb.com/calendar/ical/1.ics?s=x")
        self.today = dt.date(2026, 12, 1)

    def run_sync(self, extra=""):
        return self.sync.sync_feed(self.con, self.feed, fetch=lambda url: AIRBNB_ICS.replace("{extra}", extra),
                                   today=self.today)

    def bookings(self):
        return [tuple(r) for r in self.con.execute(
            "SELECT guest, check_in, check_out, total, price_estimated FROM bookings ORDER BY check_in")]

    def test_imports_reservations_and_skips_blocks(self):
        r = self.run_sync()
        self.assertEqual(r["added"], 1)
        self.assertEqual(self.bookings(), [("Airbnb HMABC123", "2026-12-10", "2026-12-13", 300, 1)])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 2)

    def test_second_sync_changes_nothing(self):
        self.run_sync()
        r = self.run_sync()
        self.assertEqual((r["added"], r["moved"], r["cancelled"]), (0, 0, 0))

    def test_date_change_moves_booking_and_jobs(self):
        self.run_sync(EXTRA.format(s="20261221", e="20261223"))
        r = self.run_sync(EXTRA.format(s="20261222", e="20261225"))
        self.assertEqual(r["moved"], 1)
        self.assertIn(("Airbnb guest", "2026-12-22", "2026-12-25", 300, 1), self.bookings())
        days = [x[0] for x in self.con.execute("SELECT day FROM tasks ORDER BY day")]
        self.assertEqual(days, ["2026-12-10", "2026-12-13", "2026-12-22", "2026-12-25"])

    def test_cancelled_future_booking_is_removed_but_past_stays(self):
        self.run_sync(EXTRA.format(s="20261121", e="20261123"))  # finished before "today"
        r = self.run_sync()  # past stay drops out of the feed: keep it
        self.assertEqual(r["cancelled"], 0)
        self.assertEqual(len(self.bookings()), 2)
        self.run_sync(EXTRA.format(s="20261221", e="20261223").replace("ccc", "ddd"))  # future stay
        self.assertEqual(len(self.bookings()), 3)
        r = self.run_sync()  # future stay disappears: guest cancelled
        self.assertEqual(r["cancelled"], 1)
        self.assertEqual(len(self.bookings()), 2)

    def test_typed_price_survives_resync(self):
        self.run_sync()
        bid = self.con.execute("SELECT id FROM bookings").fetchone()[0]
        core.edit_booking(self.con, bid, total=450)
        self.run_sync()
        self.assertEqual(self.bookings()[0][3:], (450, 0))

    def test_overlap_with_hand_entered_booking_is_reported(self):
        core.add_booking(self.con, 1, "Walk-in", "2026-12-11", "2026-12-12", 100)
        r = self.run_sync()
        self.assertEqual(r["added"], 0)
        self.assertIn("Overlaps Walk-in", r["problems"][0])

    def test_rejects_non_https_links(self):
        with self.assertRaises(core.BookingError):
            self.sync.add_feed(self.con, 1, "http://example.com/cal.ics")


class Listings(unittest.TestCase):
    def test_csv_edits_update_units_and_keep_bookings(self):
        import csv, tempfile, listings
        con = core.connect(":memory:")
        con.execute("INSERT INTO cleaners (name) VALUES ('Ann')")
        with tempfile.TemporaryDirectory() as d:
            path = f"{d}/l.csv"
            def write(building, rate):
                with open(path, "w", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(["name", "building", "base_rate", "listing_id", "title"])
                    w.writerow(["Studio 01", building, rate, "111", "Nice studio"])
            write("", 140)
            self.assertEqual(listings.import_listings(con, path)["added"], 1)
            core.add_booking(con, 1, "x", "2026-12-01", "2026-12-03", 280)
            write("Building A", 150)
            r = listings.import_listings(con, path)
            self.assertEqual((r["added"], r["updated"]), (0, 1))
            u = con.execute("SELECT u.base_rate, b.name FROM units u JOIN buildings b ON b.id = u.building_id").fetchone()
            self.assertEqual(tuple(u), (150, "Building A"))
            self.assertEqual(con.execute("SELECT COUNT(*) FROM bookings").fetchone()[0], 1)
            self.assertEqual([r[0] for r in con.execute("SELECT name FROM buildings")], ["Building A"])

    def test_rename_in_app_writes_csv_so_import_keeps_it(self):
        import csv, tempfile, listings
        con = core.connect(":memory:")
        with tempfile.TemporaryDirectory() as d:
            path = f"{d}/l.csv"
            with open(path, "w", newline="") as f:
                csv.writer(f).writerows([["name", "building", "base_rate", "listing_id", "title"],
                                         ["Nice studio", "", "140", "111", "Nice studio"]])
            listings.import_listings(con, path)
            listings.update_unit(con, 1, "Casa Flamingo", "Building A", 155, path)
            listings.import_listings(con, path)  # re-import must not undo the rename
            u = con.execute("SELECT u.name, u.base_rate, b.name FROM units u JOIN buildings b ON b.id = u.building_id").fetchone()
            self.assertEqual(tuple(u), ("Casa Flamingo", 155, "Building A"))
            with self.assertRaises(core.BookingError):
                listings.update_unit(con, 1, "  ", "A", 1, path)

    def test_bad_rate_is_reported(self):
        import csv, tempfile, listings
        with tempfile.TemporaryDirectory() as d:
            path = f"{d}/l.csv"
            with open(path, "w", newline="") as f:
                csv.writer(f).writerows([["name", "building", "base_rate", "listing_id"], ["S1", "A", "cheap", "1"]])
            with self.assertRaises(core.BookingError):
                listings.read_csv(path)


class Demo(unittest.TestCase):
    def setUp(self):
        import demo
        self.demo = demo
        self.con = fresh()
        for i, lid in ((1, "111"), (2, "222"), (3, "333")):
            self.con.execute("UPDATE units SET airbnb_id = ? WHERE id = ?", (lid, i))
        self.con.commit()

    def test_start_imports_through_the_real_sync(self):
        results = self.demo.start(self.con, seed=1)
        self.assertEqual(len(results), 3)
        self.assertTrue(all(not r["problems"] for r in results))
        n = self.con.execute("SELECT COUNT(*) FROM bookings WHERE price_estimated = 1 AND feed_id IS NOT NULL").fetchone()[0]
        self.assertGreater(n, 30)
        blocks = self.con.execute("SELECT COUNT(*) FROM demo_reservations WHERE kind = 'blocked'").fetchone()[0]
        reserved = self.con.execute("SELECT COUNT(*) FROM demo_reservations WHERE kind = 'reserved' "
                                    "AND check_out >= date('now', '-60 days')").fetchone()[0]
        self.assertEqual(n, reserved)  # every reservation imported, no owner blocks
        self.assertGreaterEqual(blocks, 0)

    def test_activity_shows_up_after_sync(self):
        import sync
        self.demo.start(self.con, seed=1)
        events = self.demo.simulate_activity(self.con, new=2, seed=2)
        self.assertTrue(any(e.startswith("Cancelled") for e in events))
        results = sync.sync_all(self.con, fetch=self.demo.local_fetch(self.con))
        total = {k: sum(r[k] for r in results) for k in ("added", "moved", "cancelled")}
        self.assertEqual(total["cancelled"], 1)
        self.assertEqual(total["added"], sum(e.startswith("New booking") for e in events))
        self.assertEqual(total["moved"], sum(e.startswith("Extended") for e in events))

    def test_feed_looks_like_airbnb(self):
        import sync
        self.demo.start(self.con, seed=1)
        ics = self.demo.ics_for(self.con, "111")
        self.assertIn("PRODID:-//Airbnb Inc//Hosting Calendar 1.0//EN", ics)
        self.assertTrue(all(len(line) <= 75 for line in ics.split("\r\n")))
        self.assertTrue(any(e["code"] for e in sync.parse_ics(ics)))

    def test_stop_removes_demo_bookings(self):
        self.demo.start(self.con, seed=1)
        core.add_booking(self.con, 1, "Real guest", "2030-01-01", "2030-01-03", 300)
        self.demo.stop(self.con)
        self.assertEqual([r[0] for r in self.con.execute("SELECT guest FROM bookings")], ["Real guest"])


if __name__ == "__main__":
    unittest.main()
