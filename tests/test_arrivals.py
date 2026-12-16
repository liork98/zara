import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main
from zara_monitor import arrivals, wishlist, zara
from zara_monitor.commands import Commands
from zara_monitor.monitor import Monitor
from zara_monitor.state import State

WOMAN = arrivals.SECTIONS["woman"]
REAL = json.loads((Path(__file__).parent / "new.json").read_text())


def card(number):
    code = f"0{number:07d}"
    seo = {"seoProductId": code, "keyword": "knit-top"}
    return {"type": "Product", "id": number, "name": f"TOP {number}", "price": 2595, "seo": seo}


class FakeZara:
    """A New section with cumulative pages, like the real one."""

    def __init__(self, count, per_page=20):
        self.cards = [card(number) for number in range(1, count + 1)]
        self.per_page, self.loaded, self.broken, self.problem = per_page, [], False, None

    def fetch(self, url):
        number = int(url.partition("?page=")[2] or 1)
        self.loaded.append(number)
        if self.problem:
            raise self.problem
        last = max(1, -(-len(self.cards) // self.per_page))
        if number > last:
            return zara.Page(url, 404, True, "Not found", {"viewName": "error"})
        payload = {
            "paginationInfo": {"page": number, "isLastPage": number == last},
            "productGroups": [
                {"elements": [{"commercialComponents": [c]} for c in self.cards[: number * self.per_page]]}
            ],
        }
        if self.broken:
            del payload["productGroups"]
        return zara.Page(url, 200, True, "New", payload)

    def close(self):
        pass


class ArrivalsTest(unittest.TestCase):
    def setUp(self):
        quiet = mock.patch("zara_monitor.monitor.log")
        quiet.start()
        self.addCleanup(quiet.stop)
        self.site, self.state, self.sent = FakeZara(228), State(), []
        self.telegram = mock.Mock()
        self.telegram.send.side_effect = lambda text: self.sent.append(text) or True
        self.follow(WOMAN)

    def follow(self, *sections):
        self.monitor = Monitor(
            [], self.site, self.telegram, self.state, lambda seconds: None, sections=sections
        )

    def check(self):
        self.sent.clear()
        self.site.loaded.clear()
        self.monitor.check_all()
        return self.sent

    def test_baseline_is_one_message(self):
        sent = self.check()
        self.assertEqual(len(sent), 1)
        self.assertIn("228 products", sent[0])
        self.assertEqual(len(self.state.data["new"]["woman"]["seen"]), 228)

    def test_later_checks_need_one_load(self):
        self.check()
        self.assertEqual(self.check(), [])
        self.assertEqual(self.site.loaded, [12])

    def test_new_product_is_announced_once(self):
        self.check()
        self.site.cards.insert(0, card(999))
        sent = self.check()
        self.assertEqual(len(sent), 1)
        self.assertIn("1 new in Woman", sent[0])
        self.assertIn("€25.95", sent[0])
        self.assertIn("-p00000999.html?v1=999", sent[0])
        self.assertEqual(self.check(), [])

    def test_new_product_on_the_last_page_is_found(self):
        self.check()
        self.site.cards.append(card(999))
        self.assertIn("TOP 999", self.check()[0])

    def test_reordering_is_not_news(self):
        self.check()
        self.site.cards.reverse()
        self.assertEqual(self.check(), [])

    def test_returning_product_is_not_news(self):
        self.check()
        removed = self.site.cards.pop(3)
        self.check()
        self.site.cards.append(removed)
        self.assertEqual(self.check(), [])

    def test_finds_last_page_at_any_size(self):
        self.check()
        for count in (241, 20, 1, 500, 100, 1000, 999, 60):
            self.site.cards = [card(number) for number in range(1, count + 1)]
            self.check()
            self.assertEqual(self.state.data["new"]["woman"]["page"], -(-count // 20), count)
            self.assertLess(len(self.site.loaded), arrivals.MAX_PAGE_LOADS + 1)

    def test_big_drop_is_capped_without_repeats(self):
        self.check()
        self.site.cards += [card(number) for number in range(1000, 1300)]
        sent = self.check()
        self.assertEqual(len(sent), arrivals.MAX_MESSAGES)
        self.assertIn("more:", sent[-1])
        self.assertTrue(all(len(text) < 4000 for text in sent))
        self.assertEqual(self.check(), [])

    def test_undelivered_news_is_retried(self):
        self.check()
        self.site.cards.append(card(999))
        send = self.telegram.send.side_effect
        self.telegram.send.side_effect = lambda text: False
        self.check()
        self.telegram.send.side_effect = send
        self.assertIn("TOP 999", self.check()[0])

    def test_undelivered_baseline_is_retried(self):
        send = self.telegram.send.side_effect
        self.telegram.send.side_effect = lambda text: False
        self.check()
        self.telegram.send.side_effect = send
        self.assertIn("Watching New", self.check()[0])

    def test_switching_on_again_starts_fresh(self):
        self.check()
        self.follow()
        self.site.cards.append(card(999))
        self.follow(WOMAN)
        self.assertIn("Watching New", self.check()[0])

    def test_site_change_stops_and_warns_once(self):
        self.check()
        self.site.broken = True
        self.assertIn("code needs to be modified", self.check()[0])
        self.assertEqual((self.check(), self.site.loaded), ([], []))
        self.assertFalse(self.monitor.halted)

    def test_outage_is_not_a_site_change(self):
        self.check()
        self.site.problem = zara.CheckFailed("timeout")
        self.assertEqual([len(self.check()) for _ in range(7)], [0, 0, 0, 0, 0, 1, 0])
        self.assertNotIn("new_halted", self.state.data)

    def test_block_backs_off(self):
        self.site.problem = zara.Blocked("403")
        for _ in range(5):
            self.check()
        self.assertEqual(self.state.data["blocked_rounds"], 3)

    def test_real_page(self):
        page = zara.Page(WOMAN.url, 200, True, "New", copy.deepcopy(REAL))
        products, last = zara.parse_new_page(page, "1180", REAL["paginationInfo"]["page"])
        self.assertTrue(last and products)
        self.assertEqual(len({product.code for product in products}), len(products))

    def test_redirect_to_other_category_is_a_change(self):
        url = "https://www.zara.com/gr/en/woman-knitwear-l1152.html"
        with self.assertRaises(zara.SiteChanged):
            zara.parse_new_page(zara.Page(url, 200, True, "Knit", REAL), "1180", 1)


class NewCommandsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "wishlist.yaml"
        self.path.write_text("items:\n- item: 1110/810/800\n  sizes: ['41']\n")
        self.state = State()
        self.commands = Commands(self.path, self.state, "-1")

    def send(self, text):
        chat = {"id": -1, "type": "group"}
        return "\n".join(self.commands.process([{"message": {"text": text, "chat": chat}}]))

    def followed(self):
        return wishlist.read_new(self.path)

    def test_menu(self):
        self.assertIn("/new_woman", self.send("/new"))
        self.send("/new_woman@zara_bot")
        self.assertIn("/new_off_woman", self.send("/new"))

    def test_follow_and_unfollow(self):
        self.send("/new woman, man")
        self.assertEqual(self.followed(), ["woman", "man"])
        self.send("/new off woman")
        self.assertEqual(self.followed(), ["man"])
        self.send("/new_off_man")
        self.assertEqual(self.followed(), [])
        self.send("/new all")
        self.assertEqual(self.followed(), list(arrivals.SECTIONS))
        self.send("/new off")
        self.assertEqual(self.followed(), [])

    def test_unknown_section_changes_nothing(self):
        self.assertIn("don't know", self.send("/new woman shoes"))
        self.assertEqual(self.followed(), [])

    def test_items_and_sections_preserve_each_other(self):
        self.send("/new_woman")
        self.assertEqual(len(wishlist.load(self.path)[0]), 1)
        self.send("/add 5536/027 M")
        self.send("/remove 1110/810")
        self.assertEqual(self.followed(), ["woman"])
        self.assertIn("New products: Woman", self.send("/list"))

    def test_runs_without_wishlist_items(self):
        self.path.write_text("items: []\nnew: [woman]\n")
        args = main.parse_args(["--wishlist", str(self.path), "run", "--once", "--dry-run"])
        with mock.patch("main.Browser"), mock.patch("main.Monitor") as monitor:
            main.run_monitor(args)
        self.assertEqual(monitor.call_args.kwargs["sections"], [WOMAN])
        monitor.return_value.run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
