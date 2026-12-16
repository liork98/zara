import tempfile
import unittest
from pathlib import Path
from unittest import mock

from zara_monitor import arrivals, zara
from zara_monitor.history import MAX_EVENTS, History
from zara_monitor.monitor import Monitor
from zara_monitor.state import State
from zara_monitor.wishlist import Item

ITEM = Item("11110810", ("41",), color="800")
WOMAN = arrivals.SECTIONS["woman"]
START = 1797440000  # 2026-12-16 16:53 UTC


def product(**stock):
    sizes = tuple((name[1:], state) for name, state in stock.items())
    color = zara.Color("559693793", "800", "Black", sizes)
    return zara.Product("11110810", "1", "BOOTS", (color,))


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.time = START
        self.history = History(clock=lambda: self.time)
        self.history.record_run([ITEM], [WOMAN])

    def observe(self, minutes=5, **stock):
        self.time += minutes * 60
        seen = product(**stock)
        before = len(self.history.data["events"])
        self.history.record_stock(ITEM, seen, seen.colors, "url")
        return self.history.data["events"][before:]

    def test_first_observation_is_not_a_restock(self):
        self.assertEqual(self.observe(s41="in_stock"), [])

    def test_restock_records_the_window_and_watched(self):
        self.observe(s41="out_of_stock", s42="out_of_stock")
        previous = self.time
        events = self.observe(s41="in_stock", s42="low_on_stock")
        self.assertEqual([e["type"] for e in events], ["restock", "restock"])
        self.assertEqual([e["watched"] for e in events], [True, False])
        self.assertEqual((events[0]["since"], events[0]["at"]), (previous, self.time))

    def test_sell_out_including_a_size_that_vanished(self):
        self.observe(s41="in_stock", s42="in_stock")
        self.assertEqual([e["type"] for e in self.observe(s41="out_of_stock")], ["soldout", "soldout"])

    def test_changes_without_effect_on_buying_are_not_events(self):
        self.observe(s41="in_stock", s42="out_of_stock")
        self.assertEqual(self.observe(s41="low_on_stock", s42="coming_soon"), [])

    def test_same_color_in_two_entries_is_counted_once(self):
        self.observe(s41="out_of_stock")
        self.assertEqual(len(self.observe(s41="in_stock")), 1)
        self.assertEqual(self.observe(minutes=0, s41="in_stock"), [])

    def test_untracked_item_leaves_the_dashboard_but_keeps_history(self):
        self.observe(s41="out_of_stock")
        self.observe(s41="in_stock")
        self.history.record_run([], [])
        self.assertEqual(self.history.data["items"], {})
        self.assertEqual(len(self.history.data["events"]), 1)

    def test_checks_are_counted_by_athens_day(self):
        self.time = 1797458400  # 22:00 UTC, which is already the 17th in Athens
        self.history.record_success()
        self.assertEqual(self.history.data["checks"], {"2026-12-17": 1})

    def test_events_are_capped(self):
        for number in range(MAX_EVENTS + 3):
            self.history.add_event(type="new", count=number)
        self.assertEqual(len(self.history.data["events"]), MAX_EVENTS)

    def test_damaged_file_does_not_stop_alerts(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch("builtins.print"):
            path = Path(folder) / "history.json"
            path.write_text("{broken")
            self.assertEqual(History(path).data["events"], [])

    def test_only_delivered_arrivals_are_recorded_once(self):
        notifier = mock.Mock()
        monitor = Monitor([], None, notifier, State(), sections=[WOMAN], history=self.history)
        saved = {"seen": [], "checked": START}
        new = [zara.Arrival("05536027", "JUMPER", "url", 3595, "in_stock")]
        with mock.patch("zara_monitor.monitor.log"):
            for delivered in (False, True, True):
                notifier.send.return_value = delivered
                monitor.handle_arrivals(WOMAN, saved, new)
        self.assertEqual([e["count"] for e in self.history.data["events"]], [1])
        self.assertEqual(len(self.history.data["arrivals"]), 1)

    def test_price_is_kept_per_size(self):
        sizes = (("Single", "in_stock"), ("Emperor", "in_stock"))
        color = zara.Color("1", "712", "Ecru", sizes, "", 5599, (3599, 5599))
        seen = zara.Product("40045089", "1", "SHEET", (color,))
        self.history.record_stock(ITEM, seen, seen.colors, "url")
        shown = self.history.data["items"][ITEM.key]["colors"][0]["sizes"]
        self.assertEqual([size["price"] for size in shown], [3599, 5599])

    def test_missing_photo_is_not_a_site_change(self):
        for media in (None, [], [{}], [{"extraInfo": None}], "text"):
            self.assertEqual(zara._image({"mainImgs": media}, "mainImgs"), "")


if __name__ == "__main__":
    unittest.main()
