import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

import main
from zara_monitor import wishlist, zara
from zara_monitor.browser import Browser
from zara_monitor.monitor import Monitor
from zara_monitor.state import State
from zara_monitor.telegram import Telegram
from zara_monitor.wishlist import Item

CODE = "02142295"
URL = f"https://www.zara.com/gr/en/soft-knit-jumper-p{CODE}.html"
PRODUCT = json.loads((Path(__file__).parent / "product.json").read_text())


def page(stock=None, **changes):
    """A real product page, with the Chocolate sizes' stock optionally replaced."""
    payload = copy.deepcopy(PRODUCT)
    for size in payload["product"]["detail"]["colors"][1]["sizes"]:
        if stock is not None:
            size["availability"] = stock.get(size["name"], "out_of_stock")
    values = dict(url=URL, status=200, ready=True, title="Jumper", payload=payload)
    return zara.Page(**{**values, **changes})


class FakeBrowser:
    def __init__(self):
        self.page, self.fetches = page(), 0

    def fetch(self, url):
        self.fetches += 1
        current = self.page.pop(0) if isinstance(self.page, list) else self.page
        if isinstance(current, Exception):
            raise current
        return current

    def close(self):
        pass


class FakeTelegram:
    def __init__(self):
        self.sent, self.working = [], True

    def send(self, text):
        if self.working:
            self.sent.append(text)
        return self.working


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.browser, self.telegram = FakeBrowser(), FakeTelegram()
        self.sleeps = []
        quiet = mock.patch("zara_monitor.monitor.log")
        quiet.start()
        self.addCleanup(quiet.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state_path = Path(folder.name) / "state.json"
        self.watch(Item(CODE, ("XS",), color="717"))

    def watch(self, *items):
        self.monitor = Monitor(
            list(items), self.browser, self.telegram, State(self.state_path), self.sleeps.append
        )

    def check(self, new_page=None):
        if new_page is not None:
            self.browser.page = new_page
        before = len(self.telegram.sent)
        self.monitor.check_all()
        return self.telegram.sent[before:]

    def test_restock_alerts_once(self):
        self.check(page({}))
        alert = self.check(page({"XS": "in_stock"}))
        self.assertEqual(len(alert), 1)
        self.assertIn("BACK IN STOCK", alert[0])
        self.assertEqual(self.check(), [])

    def test_other_sizes_never_alert(self):
        self.check(page({}))
        others = {size: "in_stock" for size in ("S", "M", "L", "XL")}
        self.assertEqual(self.check(page(others)), [])

    def test_other_color_never_alerts(self):
        # Pink XS is in stock in the fixture throughout
        self.check(page({}))
        self.assertEqual(self.check(page({})), [])

    def test_low_stock_alerts(self):
        self.check(page({}))
        self.assertIn("few left", self.check(page({"XS": "low_on_stock"}))[0])

    def test_coming_soon_is_not_available(self):
        self.check(page({}))
        self.assertEqual(self.check(page({"XS": "coming_soon"})), [])
        self.assertEqual(self.check(page({"XS": "back_soon"})), [])

    def test_second_restock_alerts_again(self):
        self.check(page({"XS": "in_stock"}))
        self.check(page({}))
        self.assertEqual(len(self.check(page({"XS": "in_stock"}))), 1)

    def test_already_available_is_not_called_back(self):
        messages = self.check(page({"XS": "in_stock"}))
        self.assertIn("Watching", messages[0])
        self.assertIn("Available now", messages[1])

    def test_restart_does_not_repeat_alert(self):
        self.check(page({"XS": "in_stock"}))
        self.watch(Item(CODE, ("XS",), color="717"))
        self.assertEqual(self.check(), [])

    def test_failed_alert_is_retried(self):
        self.check(page({}))
        self.telegram.working = False
        self.check(page({"XS": "in_stock"}))
        self.telegram.working = True
        self.assertIn("BACK IN STOCK", self.check()[0])

    def test_added_size_is_confirmed(self):
        self.check(page({}))
        self.watch(Item(CODE, ("XS", "M"), color="717"))
        self.assertIn("Watching", self.check()[0])

    def test_readded_size_is_confirmed(self):
        self.watch(Item(CODE, ("XS", "M"), color="717"))
        self.check(page({}))
        self.watch(Item(CODE, ("XS",), color="717"))
        self.check()
        self.watch(Item(CODE, ("XS", "M"), color="717"))
        self.assertIn("Watching", self.check()[0])

    def test_unlisted_size_warns_then_alerts_when_listed(self):
        without = page({})
        sizes = without.payload["product"]["detail"]["colors"][1]["sizes"]
        sizes[:] = [size for size in sizes if size["name"] != "XS"]
        self.assertIn("isn't listed", self.check(without)[0])
        self.assertIn("BACK IN STOCK", self.check(page({"XS": "in_stock"}))[0])

    def test_site_change_stops_everything_and_notifies_once(self):
        self.watch(Item(CODE, ("XS",)), Item("05536027", ("M",)))
        messages = self.check(page(payload=None))
        self.assertEqual(len(messages), 1)
        self.assertIn("code needs to be modified", messages[0])
        self.assertEqual(self.browser.fetches, 3)  # the second item was never fetched
        self.watch(Item(CODE, ("XS",)))
        self.monitor.run(300)
        self.assertEqual((self.browser.fetches, len(self.telegram.sent)), (3, 1))

    def test_one_bad_load_is_not_a_site_change(self):
        self.check([page(payload=None), page({})])
        self.assertFalse(self.monitor.halted)

    def test_undelivered_stop_message_is_retried(self):
        self.telegram.working = False
        self.check(page(payload=None))
        self.telegram.working = True
        self.watch(Item(CODE, ("XS",)))
        self.monitor.run(300)
        self.assertIn("website changed", self.telegram.sent[0])

    def test_resume_after_stop(self):
        self.check(page(payload=None))
        state = State(self.state_path)
        state.data["halted"] = None
        state.save()
        self.watch(Item(CODE, ("XS",), color="717"))
        self.assertIn("Watching", self.check(page({}))[0])

    def test_block_warns_once_and_is_not_a_site_change(self):
        for blocked in (
            page(status=403, payload=None),
            page(status=429, payload=None),
            page(title="Access Denied", payload=None),
            page(payload=None, challenge=True),
        ) * 2:
            self.monitor.state.data["retry_at"] = 0  # the wait is over
            self.check(blocked)
            self.watch(Item(CODE, ("XS",), color="717"))  # each cloud run is a new process
        self.assertEqual(len(self.telegram.sent), 1)
        self.assertFalse(self.monitor.halted)
        self.monitor.state.data["retry_at"] = 0
        self.assertIn("reachable again", self.check(page({}))[0])

    def test_repeated_blocks_skip_later_runs(self):
        for _ in range(5):
            self.check(page(status=403, payload=None))
            self.watch(Item(CODE, ("XS",), color="717"))
        self.assertEqual(self.browser.fetches, 3)

    def test_single_block_is_silent(self):
        self.assertEqual(self.check(page(status=403, payload=None)), [])
        self.assertNotIn("reachable", " ".join(self.check(page({}))))

    def test_block_backs_off(self):
        self.browser.page = page(status=403, payload=None)
        self.monitor.run(300, duration=1000)
        self.assertEqual(self.sleeps[0], 600)

    def test_outages_warn_after_six_failures(self):
        outage = page(status=503, payload=None)
        sent = [len(self.check(outage)) for _ in range(7)]
        self.assertEqual(sent, [0, 0, 0, 0, 0, 1, 0])
        self.assertFalse(self.monitor.halted)

    def test_temporary_problems_are_not_site_changes(self):
        for problem in (
            page(url="chrome-error://chromewebdata/", status=0, payload=None),
            page(url="https://wifi.example/login", payload=None),
            page(url="https://www.zara.com/il/en/", payload=None),
            page(ready=False, payload=None),
            zara.CheckFailed("timeout"),
        ):
            self.check(problem)
        self.assertFalse(self.monitor.halted)

    def test_missing_product_warns_once_and_alerts_on_return(self):
        self.check(page({"XS": "in_stock"}))
        home = page(url="https://www.zara.com/gr/en/", payload={"viewName": "catalog/home"})
        self.assertIn("can't find", self.check(home)[0])
        self.assertEqual(self.check(), [])
        self.assertIn("BACK IN STOCK", self.check(page({"XS": "in_stock"}))[0])
        self.assertFalse(self.monitor.halted)


class PrintedCodeTest(unittest.TestCase):
    """Zara prints shoe 11110810 as 1110/810."""

    def setUp(self):
        quiet = mock.patch("zara_monitor.monitor.log")
        quiet.start()
        self.addCleanup(quiet.stop)
        self.item = wishlist.parse_item({"item": "1110/810/717", "sizes": "XS"})
        self.existing = {"11110810"}
        self.fetched = []
        self.telegram, self.state = FakeTelegram(), State()
        self.monitor = Monitor([self.item], self, self.telegram, self.state, lambda seconds: None)

    def fetch(self, url):
        self.fetched.append(url)
        code = url.split("-p")[1][:8]
        if code not in self.existing:
            return page(url="https://www.zara.com/gr/en/", payload={"viewName": "catalog/home"})
        found = page({"XS": "in_stock"})
        found.payload["product"]["seo"]["seoProductId"] = code
        return found

    def test_finds_first_digit_then_remembers_it(self):
        self.monitor.check_all()
        self.assertIn("Available now", self.telegram.sent[-1])
        self.assertIn("-p11110810", self.telegram.sent[-1])
        self.assertEqual(len(self.fetched), 4)
        self.monitor.check_all()
        self.assertEqual(len(self.fetched), 5)

    def test_shared_code_asks_for_link(self):
        self.existing.add("01110810")
        self.monitor.check_all()
        self.assertIn("add it by link", self.telegram.sent[0])
        self.assertNotIn("code", self.state.data["items"][self.item.key])

    def test_full_code_is_not_guessed(self):
        self.assertEqual(Item("11110810", ("M",)).candidates(), ["11110810"])
        self.assertFalse(wishlist.parse_item({"item": "11110810", "sizes": "M"}).short)

    def test_remove_by_printed_code(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wishlist.yaml"
            path.write_text("items:\n  - item: '11110810'\n    sizes: ['41']\n")
            wishlist.remove(path, "1110/810")
            self.assertEqual(wishlist.load(path)[0], [])


class ParserTest(unittest.TestCase):
    def test_reads_real_product(self):
        product = zara.parse_page(page(), CODE)
        self.assertEqual([color.name for color in product.colors], ["Pink", "Chocolate"])
        self.assertIn(("S", "out_of_stock"), product.colors[1].sizes)

    def test_structure_changes_are_detected(self):
        def color(payload):
            return payload["product"]["detail"]["colors"][0]

        changes = {
            "no product": lambda p: p.pop("product"),
            "no detail": lambda p: p["product"].pop("detail"),
            "detail is text": lambda p: p["product"].update(detail="x"),
            "no colors": lambda p: p["product"]["detail"].update(colors=[]),
            "no sizes": lambda p: color(p).pop("sizes"),
            "sizes is object": lambda p: color(p).update(sizes={}),
            "no availability": lambda p: color(p)["sizes"][0].pop("availability"),
            "new availability": lambda p: color(p)["sizes"][0].update(availability="IN_STOCK"),
            "boolean availability": lambda p: color(p)["sizes"][0].update(availability=True),
            "new code format": lambda p: p["product"]["seo"].update(seoProductId="2142295"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                changed = page()
                change(changed.payload)
                with self.assertRaises(zara.SiteChanged):
                    zara.parse_page(changed, CODE)

    def test_link_selects_exact_color(self):
        product = zara.parse_page(page(), CODE)
        chosen = zara.select_colors(product, Item(CODE, ("XS",), variant="610191497"))
        self.assertEqual([color.name for color in chosen], ["Chocolate"])
        for item in (
            Item(CODE, ("XS",), variant="999"),
            Item(CODE, ("XS",), variant="999", color="717"),
        ):
            with self.assertRaises(zara.NotFound):
                zara.select_colors(product, item)

    def test_typed_color_overrides_linked_color(self):
        product = zara.parse_page(page(), CODE)
        chosen = zara.select_colors(product, Item(CODE, ("XS",), "607993055", "chocolate"))
        self.assertEqual([color.number for color in chosen], ["717"])

    def test_sizes_match_exactly(self):
        for wanted, offered in (("S", "XS"), ("XS", "XXS"), ("L", "XL"), ("M", "M-L"), ("3", "38")):
            self.assertFalse(zara.size_matches(wanted, offered))
        for wanted, offered in (("xs", "XS"), ("6-7 years", "6-7 years (122 cm)"), ("any", "L")):
            self.assertTrue(zara.size_matches(wanted, offered))


class WishlistTest(unittest.TestCase):
    def test_codes_and_links(self):
        cases = {
            "5536/027": ("05536027", "", ""),
            "5536/027/712": ("05536027", "", "712"),
            "5536027": ("05536027", "", ""),
            "05536027": ("05536027", "", ""),
            "05536027712": ("05536027", "", "712"),
            "https://www.zara.com/gr/el/πλεκτη-p05536027.html?v1=62&v2=24": ("05536027", "62", ""),
            "https://www.zara.com/il/he/x-p02910044.html?v1=421214691": ("02910044", "421214691", ""),
            "look https://www.zara.com/share/x-p05536027.html?v1=62": ("05536027", "62", ""),
        }
        for text, expected in cases.items():
            self.assertEqual(wishlist.parse_reference(text), expected, text)

    def test_bad_references(self):
        for text in ("hello", "123", "0553602771", "https://www.zara.com/gr/en/", "08533782"):
            with self.assertRaises(wishlist.WishlistError, msg=text):
                wishlist.parse_reference(text)

    def test_hand_edited_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wishlist.yaml"
            path.write_text(
                "items:\n  - item: 02142275\n    sizes: [NO, 38]\n"
                "  - item: 5536/027\n"  # no size
            )
            items, problems = wishlist.load(path)
            self.assertEqual((items[0].code, items[0].sizes), ("02142275", ("NO", "38")))
            self.assertEqual(len(problems), 1)

    def test_add_merge_and_remove(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wishlist.yaml"
            path.write_text("items: []\n")
            wishlist.add(path, "5536/027/712", "XS")
            wishlist.add(path, "05536027712", "S")
            self.assertEqual(wishlist.load(path)[0][0].sizes, ("XS", "S"))
            wishlist.remove(path, "5536/027", "xs")
            self.assertEqual(wishlist.load(path)[0][0].sizes, ("S",))
            wishlist.remove(path, "5536/027")
            self.assertEqual(wishlist.load(path)[0], [])

    def test_interval_floor(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            main.parse_args(["run", "--interval", "5"])


class InfrastructureTest(unittest.TestCase):
    def test_token_is_never_logged(self):
        error = requests.ConnectionError("failed: /botSECRET/sendMessage")
        with mock.patch("requests.post", side_effect=error), mock.patch("builtins.print") as printed:
            telegram = Telegram("SECRET", "1")
            self.assertFalse(telegram.send("hello"))
        self.assertTrue(telegram.failed)
        self.assertNotIn("SECRET", str(printed.call_args_list))

    def test_public_log_hides_new_chat_id(self):
        response = mock.Mock(ok=False, status_code=400, text='{"migrate_to_chat_id": -100999}')
        response.json.return_value = {
            "description": "group chat was upgraded to a supergroup chat",
            "parameters": {"migrate_to_chat_id": -100999},
        }
        with mock.patch("requests.post", return_value=response), mock.patch("builtins.print") as printed:
            Telegram("token", "1").send("hello")
        self.assertIn("upgraded", str(printed.call_args_list))
        self.assertNotIn("100999", str(printed.call_args_list))

    def test_broken_telegram_fails_once_a_day(self):
        notifier, state = mock.Mock(failed=True, delivered=False), State()
        with self.assertRaises(SystemExit):
            main.report_delivery(notifier, state)
        with mock.patch("builtins.print"):
            main.report_delivery(notifier, state)
        state.data["telegram_failed_at"] -= main.FAIL_AGAIN_AFTER + 1
        with self.assertRaises(SystemExit):
            main.report_delivery(notifier, state)

    def test_broken_wishlist_notifies_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wishlist.yaml"
            path.write_text("items: [")
            args, telegram = main.parse_args(["--wishlist", str(path), "run", "--once"]), FakeTelegram()
            telegram.failed = telegram.delivered = False
            state = State()
            secrets = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
            with mock.patch.dict("os.environ", secrets), mock.patch("builtins.print"), mock.patch(
                "main.Telegram", return_value=telegram
            ), mock.patch("main.State", return_value=state):
                main.run_monitor(args)
                main.run_monitor(args)
            self.assertEqual(len(telegram.sent), 1)

    def test_cached_page_is_reloaded(self):
        browser = Browser()
        browser.driver = mock.Mock()
        fields = dict(url=URL, status=200, ready=True, title="Jumper", payload=PRODUCT)
        browser.driver.execute_script.side_effect = [True, fields]
        browser.fetch(URL)
        browser.driver.refresh.assert_called_once()

    def test_dead_chrome_is_temporary(self):
        browser = Browser()
        browser.driver = mock.Mock()
        browser.driver.get.side_effect = ConnectionRefusedError()
        with self.assertRaises(zara.CheckFailed):
            browser.fetch(URL)
        self.assertIsNone(browser.driver)


if __name__ == "__main__":
    unittest.main()
