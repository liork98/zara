"""Wishlist commands sent to the Telegram bot.

The repository and its logs are public, so message text is never printed, and only the
product, size and colour of a valid command are saved.
"""
import hashlib
import re

from . import wishlist
from .arrivals import SECTIONS
from .wishlist import WishlistError, normalize

HELP = """Send me:

/add <link or code> <size>
/list
/remove <link or code> [size]
/new - get notified about new products

Examples:
/add https://www.zara.com/gr/en/...-p05536027.html?v1=620348433 XS
/add 5536/027/712 XS,S
/add 5536/027 M color Ecru
/add 5536/027 any

I read messages every few minutes, so answers are not instant."""

ADD_USAGE = "Which size? Send it like this:\n/add <link or code> XS\nUse 'any' to accept every size."
SEVERAL_SIZES = re.compile(r"(?:X{0,3}[SL]|M|[2-5]XL|\d{2})(?: (?:X{0,3}[SL]|M|[2-5]XL|\d{2}))+", re.I)
# These end up in a public file, so don't accept a whole sentence
MAX_FIELD_LENGTH = 40
MAX_REPLY_LENGTH = 3500


def short_id(item):
    return hashlib.sha256(item.key.encode()).hexdigest()[:6]


def split_arguments(words):
    """Return (reference, sizes, color) from the words after a command."""
    # Zara's share button puts text before the link
    start = next((i for i, word in enumerate(words) if "zara.com/" in word.lower()), 0)
    if not words:
        raise WishlistError("Send a Zara link or code after the command.")
    reference, rest = words[start], words[start + 1 :]
    code, variant, color_number = wishlist.parse_reference(reference)

    color = ""
    for index, word in enumerate(rest):
        if word.lower().rstrip(":") in ("color", "colour"):
            rest, color = rest[:index], " ".join(rest[index + 1 :])
            break
    sizes = " ".join(rest).strip(" ,")
    if SEVERAL_SIZES.fullmatch(sizes):
        sizes = sizes.replace(" ", ",")  # "XS S" is two sizes, "ONE SIZE ONLY" is one
    if any(len(part.strip()) > MAX_FIELD_LENGTH for part in [color, *sizes.split(",")]):
        raise WishlistError("That size or colour is too long. " + ADD_USAGE)

    if "zara.com/" in reference.lower():
        # Rebuilt, so share and tracking parameters don't get published
        reference = wishlist.Item(code, (), variant).url
    elif wishlist.is_printed_code(reference):
        reference = wishlist.display_code(code) + (f"/{color_number}" if color_number else "")
    else:
        reference = code + color_number  # a full code, whose first digit must be kept
    return reference, sizes, color


class Commands:
    def __init__(self, path, state, chat_id):
        self.path = path
        self.state = state
        self.chat_id = str(chat_id)

    def process(self, updates):
        """Apply the commands to the wishlist file and return the replies."""
        replies = []
        for update in updates:
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            text = message.get("text")
            if str(chat.get("id")) != self.chat_id or not text:
                continue
            # An anonymous group admin looks like a bot, but is sent on behalf of the group
            as_group = str((message.get("sender_chat") or {}).get("id")) == self.chat_id
            if (message.get("from") or {}).get("is_bot") and not as_group:
                continue
            try:
                reply = self.answer(text, private=chat.get("type") == "private")
            except WishlistError as error:
                reply = f"❌ {error}"
            except Exception as error:
                # One bad message must not block every message after it
                print(f"::warning::A Telegram command failed ({type(error).__name__})")
                reply = "❌ I couldn't handle that message. Send /help for examples."
            if reply:
                replies += split_reply(reply)
        return replies

    def answer(self, text, private):
        words = text.split()
        if not words:
            return None
        if not words[0].startswith("/"):
            if re.match(r"(https?://)?([\w-]+\.)*zara\.com/", words[0], re.I):
                return self.add(words)  # a link and a size are enough
            return HELP if private else None

        command = words[0].split("@")[0].lower()
        if command == "/add":
            return self.add(words[1:])
        if command == "/list":
            return self.show()
        if command == "/remove":
            return self.remove(words[1:])
        if command.startswith("/remove_"):
            return self.remove_by_id(command[len("/remove_") :])
        if command == "/new":
            return self.follow(words[1:]) if words[1:] else self.show_new()
        if command == "/new_off":
            return self.unfollow(words[1:])
        if command.startswith("/new_off_"):
            return self.unfollow([command[len("/new_off_") :]])
        if command.startswith("/new_"):
            return self.follow([command[len("/new_") :]])
        if command in ("/start", "/help") or private:
            return HELP
        return None

    def add(self, words):
        reference, sizes, color = split_arguments(words)
        if not sizes:
            return ADD_USAGE
        wishlist.add(self.path, reference, sizes, color)
        details = f"size {', '.join(size.strip() for size in sizes.split(','))}"
        if color:
            details += f", colour {color}"
        if self.state.data["halted"]:
            following = "⚠️ Monitoring is stopped because Zara's website changed, so it won't be checked yet."
        else:
            following = "I'm checking it now."
        return f"✅ Added {reference} ({details}). {following}"

    def remove(self, words):
        if not words:
            return "Send /list and tap the remove command under the item."
        reference, sizes, color = split_arguments(words)
        try:
            wishlist.remove(self.path, reference, sizes, color)
        except WishlistError as error:
            return f"❌ {error}. Send /list and tap the remove command under the item."
        return f"🗑️ Removed {reference}" + (f" (size {sizes})" if sizes else "") + "."

    def remove_by_id(self, wanted):
        entries, kept = wishlist.read(self.path), []
        for entry in entries:
            try:
                if short_id(wishlist.parse_item(entry)) == wanted:
                    continue
            except WishlistError:
                pass
            kept.append(entry)
        if len(kept) == len(entries):
            return "❌ That item is no longer in the wishlist. Send /list to see what is."
        wishlist.write(self.path, kept)
        return "🗑️ Removed."

    def show_new(self):
        followed = wishlist.read_new(self.path)
        lines = ["🆕 Get notified about new products. Tap to switch on or off:"]
        for key, section in SECTIONS.items():
            if key in followed:
                lines.append(f"✅ {section.title}: /new_off_{key}")
            else:
                lines.append(f"▫️ {section.title}: /new_{key}")
        if self.state.data.get("new_halted"):
            lines.append("🛑 Stopped right now, because Zara's New pages changed.")
        return "\n".join(lines)

    def follow(self, words):
        wanted = section_keys(words)
        if wanted and wanted[0] == "off":
            return self.unfollow(wanted[1:])
        if wanted == ["all"]:
            wanted = list(SECTIONS)
        if not wanted or any(key not in SECTIONS for key in wanted):
            return "❌ I don't know that section.\n\n" + self.show_new()
        followed = wishlist.read_new(self.path)
        added = [key for key in dict.fromkeys(wanted) if key not in followed]
        if not added:
            return "You already follow that. Send /new to see the sections."
        wishlist.write_new(self.path, followed + added)
        reply = f"✅ Following new products in {', '.join(SECTIONS[key].title for key in added)}."
        if self.state.data["halted"] or self.state.data.get("new_halted"):
            return reply + " ⚠️ It's stopped right now, because Zara's website changed."
        return reply + " I'm saving what is there now, so you only hear about the next ones."

    def unfollow(self, words):
        followed, unwanted = wishlist.read_new(self.path), section_keys(words)
        if not unwanted or unwanted == ["all"]:
            unwanted = followed
        removed = [key for key in followed if key in unwanted]
        if not removed:
            return "You don't follow that. Send /new to see the sections."
        wishlist.write_new(self.path, [key for key in followed if key not in removed])
        titles = [SECTIONS[key].title if key in SECTIONS else key for key in removed]
        return f"🔕 Stopped following new products in {', '.join(titles)}."

    def show(self):
        items, problems = wishlist.load(self.path)
        blocks = [self.describe(item) for item in items]
        if problems:
            blocks.append("Invalid entries in wishlist.yaml:\n" + "\n".join(problems))
        if not blocks:
            blocks.append("Your wishlist is empty.\n" + HELP)
        followed = [SECTIONS[key].title for key in wishlist.read_new(self.path) if key in SECTIONS]
        if followed:
            blocks.append(f"🆕 New products: {', '.join(followed)}. Change: /new")
        if self.state.data["halted"]:
            blocks.insert(0, "🛑 Monitoring is stopped: Zara's website changed.")
        return "\n\n".join(blocks)

    def describe(self, item):
        saved = self.state.data["items"].get(item.key, {})
        title = saved.get("name") or wishlist.display_code(item.code)
        if item.color:
            title += f" ({item.color})"
        available = {key.partition(":")[2] for key in saved.get("available", [])}
        if f"missing:{item.key}" in self.state.data["notices"]:
            status = "not found on Zara Greece"
        elif not saved.get("name"):
            status = "not checked yet"
        elif available:
            status = f"available in {', '.join(sorted(size.upper() for size in available))}"
        else:
            status = "waiting for stock"
        return (
            f"• {title}\nSize {', '.join(item.sizes)}: {status}\n"
            f"{item.page_url(saved)}\nRemove: /remove_{short_id(item)}"
        )


def section_keys(words):
    return [key for key in " ".join(words).replace(",", " ").lower().split() if key]


def split_reply(text):
    """Split a long list between items, as Telegram limits the length of a message."""
    parts = [""]
    for block in text.split("\n\n"):
        if parts[-1] and len(parts[-1]) + len(block) > MAX_REPLY_LENGTH:
            parts.append("")
        parts[-1] += ("\n\n" if parts[-1] else "") + block
    return parts
