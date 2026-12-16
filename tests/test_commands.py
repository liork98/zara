import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from zara_monitor import wishlist
from zara_monitor.commands import HELP, Commands, short_id, split_reply
from zara_monitor.monitor import Monitor
from zara_monitor.state import State
from zara_monitor.telegram import ReceiveFailed, Telegram

CHAT = "-4500000001"
LINK = "https://www.zara.com/gr/en/zip-up-knit-jumper-p05536027.html?v1=620348433&utm_source=me"


def update(text, chat=CHAT, kind="group", bot=False):
    message = {"text": text, "chat": {"id": int(chat), "type": kind}, "from": {"is_bot": bot}}
    return {"update_id": 1, "message": message}


class CommandsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "wishlist.yaml"
        self.path.write_text("items: []\n")
        self.state = State()
        self.commands = Commands(self.path, self.state, CHAT)

    def send(self, text, **kwargs):
        return "\n".join(self.commands.process([update(text, **kwargs)]))

    def items(self):
        return wishlist.load(self.path)[0]

    def test_add_link_without_publishing_tracking(self):
        self.assertIn("Added", self.send(f"/add {LINK} XS"))
        item = self.items()[0]
        self.assertEqual((item.code, item.variant, item.sizes), ("05536027", "620348433", ("XS",)))
        self.assertNotIn("utm_source", self.path.read_text())

    def test_shared_text_is_not_published(self):
        self.send(f"/add for mum's birthday\n{LINK}\nM")
        self.assertEqual(self.items()[0].sizes, ("M",))
        self.assertNotIn("birthday", self.path.read_text())

    def test_link_and_size_without_command(self):
        self.send(f"{LINK} XS", kind="private")
        self.assertEqual(self.items()[0].sizes, ("XS",))

    def test_size_formats(self):
        cases = {
            "XS,S": ("XS", "S"),
            "XS, S": ("XS", "S"),
            "xs s": ("xs", "s"),
            "38 39": ("38", "39"),
            "ONE SIZE ONLY": ("ONE SIZE ONLY",),
            "6-7 years": ("6-7 years",),
            "any": ("any",),
        }
        for text, expected in cases.items():
            self.path.write_text("items: []\n")
            self.send(f"/add 5536/027 {text}")
            self.assertEqual(self.items()[0].sizes, expected, text)

    def test_color(self):
        self.send("/add 5536/027 M color Light Blue")
        self.assertEqual((self.items()[0].sizes, self.items()[0].color), (("M",), "Light Blue"))
        self.path.write_text("items: []\n")
        self.send("/add 5536/027/712 M")
        self.assertEqual(self.items()[0].color, "712")

    def test_group_mention(self):
        self.send("/add@zara_stock_bot 5536/027 M")
        self.assertEqual(len(self.items()), 1)

    def test_other_chats_are_ignored(self):
        for chat, kind in (("999", "private"), ("-450000000", "group"), ("4500000001", "private")):
            self.assertEqual(self.send("/add 5536/027 M", chat=chat, kind=kind), "")
        self.assertEqual(self.items(), [])

    def test_bots_and_non_text_are_ignored(self):
        self.assertEqual(self.send("/add 5536/027 M", bot=True), "")
        photo = {"update_id": 2, "message": {"chat": {"id": int(CHAT)}}}
        self.assertEqual(self.commands.process([photo, {"update_id": 3}]), [])

    def test_anonymous_admin_is_obeyed(self):
        sent = update("/add 5536/027 M", bot=True)
        sent["message"]["sender_chat"] = {"id": int(CHAT)}
        self.commands.process([sent])
        self.assertEqual(len(self.items()), 1)

    def test_codes_with_leading_zeros(self):
        for code in ("0722/029", "00722029", "13131/910"):
            self.path.write_text("items: []\n")
            self.assertIn("Added", self.send(f"/add {code} M"), code)
            self.assertEqual(len(self.items()), 1, code)

    def test_group_chatter_is_ignored(self):
        for text in ("hello", "/weather athens", "   "):
            self.assertEqual(self.send(text), "")

    def test_help(self):
        self.assertEqual(self.send("/start"), HELP)
        self.assertEqual(self.send("hello", kind="private"), HELP)

    def test_invalid_add_changes_nothing(self):
        long_size = "x" * 41
        for text in ("/add", "/add hello M", "/add 5536/027", f"/add {LINK}", f"/add 5536/027 {long_size}"):
            self.assertTrue(self.send(text), text)
        self.assertEqual(self.items(), [])

    def test_remove_by_tap_is_stable(self):
        for code in ("5536/027", "2142/295", "4192/131"):
            self.send(f"/add {code} M")
        first, second, third = self.items()
        # Both tapped from the same list, before the bot next runs
        self.commands.process(
            [update(f"/remove_{short_id(first)}"), update(f"/remove_{short_id(second)}@zara_bot")]
        )
        self.assertEqual(self.items(), [third])
        self.assertIn("no longer", self.send(f"/remove_{short_id(first)}"))

    def test_remove_size_then_item(self):
        self.send(f"/add {LINK} XS,S")
        self.send(f"/remove {LINK} xs")
        self.assertEqual(self.items()[0].sizes, ("S",))
        self.send("/remove 5536/027")
        self.assertEqual(self.items(), [])

    def test_list(self):
        self.assertIn("empty", self.send("/list"))
        self.send("/add 5536/027 L")
        self.assertIn("not checked yet", self.send("/list"))
        key = self.items()[0].key
        self.state.data["items"][key] = {"name": "KNIT JUMPER", "available": ["62:l"]}
        listed = self.send("/list")
        self.assertIn("KNIT JUMPER", listed)
        self.assertIn("available in L", listed)
        self.assertIn(f"/remove_{short_id(self.items()[0])}", listed)

    def test_add_while_stopped_says_so(self):
        self.state.data["halted"] = {"reason": "changed"}
        self.assertIn("stopped", self.send("/add 5536/027 M"))

    def test_broken_file_gets_an_answer(self):
        self.path.write_text("items: [")
        self.assertIn("not valid YAML", self.send("/list"))

    def test_bad_message_does_not_block_the_next_one(self):
        add = mock.patch.object(self.commands, "add", side_effect=RuntimeError("private text"))
        with add, mock.patch("builtins.print") as printed:
            replies = self.commands.process([update("/add secret"), update("/help")])
        self.assertEqual(replies[-1], "\n\n".join(split_reply(HELP)))
        self.assertNotIn("secret", str(printed.call_args_list))
        self.assertNotIn("private text", str(printed.call_args_list))

    def test_long_list_is_split_without_loss(self):
        text = "\n\n".join(f"item {number} " + "x" * 200 for number in range(80))
        parts = split_reply(text)
        self.assertTrue(all(len(part) < 4000 for part in parts))
        self.assertEqual("\n\n".join(parts), text)

    def test_readded_item_gets_warnings_again(self):
        self.state.data["notices"] = {"missing:05536027||": "gone", "blocked": "kept"}
        Monitor([], None, None, self.state)
        self.assertEqual(self.state.data["notices"], {"blocked": "kept"})

    def test_receive_error_hides_token(self):
        error = requests.ConnectionError("failed: /botSECRET/getUpdates")
        with mock.patch("requests.post", side_effect=error):
            with self.assertRaises(ReceiveFailed) as caught:
                Telegram("SECRET", CHAT).receive()
        self.assertNotIn("SECRET", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
