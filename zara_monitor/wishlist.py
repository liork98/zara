"""The wishlist file, and turning Zara links or codes into items to watch."""
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import yaml

# Product pages that zara.com/robots.txt explicitly disallows
DISALLOWED = {"08533782", "05919906", "08521797", "08529727", "08522108", "04786909"}


class WishlistError(ValueError):
    pass


def normalize(text):
    return " ".join(str(text).split()).casefold()


@dataclass(frozen=True)
class Item:
    code: str
    sizes: tuple
    variant: str = ""  # the v1= number in a link, which identifies one colour
    color: str = ""  # colour number or English name

    @property
    def key(self):
        return "|".join([self.code, self.variant, normalize(self.color)])

    @property
    def url(self):
        query = f"?v1={self.variant}" if self.variant else ""
        return f"https://www.zara.com/gr/en/-p{self.code}.html{query}"


def display_code(code):
    """05536027 as Zara prints it: 5536/027."""
    return f"{code[1:5] if code.startswith('0') else code[:5]}/{code[5:]}"


def parse_reference(text):
    """Return (code, variant, color number) from a link or a product code."""
    text = text.strip()
    link = re.search(r"(?:https?://)?(?:[\w-]+\.)*zara\.com/\S+", text, re.I)
    if link:
        url = link.group()
        parts = urlsplit(url if "://" in url else "https://" + url)
        product = re.search(r"-p(\d{8})\.html$", parts.path)
        if not product:
            raise WishlistError(f"This is not a link to a Zara product: {url}")
        variant = parse_qs(parts.query).get("v1", [""])[0]
        code, variant, color = product[1], variant if variant.isdigit() else "", ""
    else:
        # As printed by Zara (5536/027/712), or the same digits without slashes
        match = re.fullmatch(r"(\d{4,5})[/ -](\d{3})(?:[/ -](\d{3}))?", text) or re.fullmatch(
            r"(\d{5}|\d{4}(?=\d{3}$))(\d{3})(\d{3})?", text
        )
        if not match:
            raise WishlistError(
                f"'{text}' is not a Zara link or code. A code looks like 5536/027 or 5536/027/712."
            )
        code, variant, color = match[1].zfill(5) + match[2], "", match[3] or ""
    if code in DISALLOWED:
        raise WishlistError(f"Zara's robots.txt does not allow checking product {code}.")
    return code, variant, color


def parse_item(entry):
    if not isinstance(entry, dict):
        raise WishlistError(f"Each entry needs 'item' and 'sizes': {entry!r}")
    unknown = set(entry) - {"item", "sizes", "color"}
    if unknown:
        raise WishlistError(f"Unknown field(s): {', '.join(sorted(unknown))}")
    reference, color = entry.get("item", ""), entry.get("color", "")
    if not isinstance(reference, str) or not isinstance(color, str):
        raise WishlistError("'item' and 'color' must each be a single value")
    code, variant, color_number = parse_reference(reference)

    sizes = entry.get("sizes", "")
    if isinstance(sizes, str):
        sizes = sizes.split(",")
    if not isinstance(sizes, list) or not all(isinstance(size, str) for size in sizes):
        raise WishlistError("'sizes' must be a size or a list of sizes")
    sizes = tuple(dict.fromkeys(size.strip() for size in sizes if size.strip()))
    if not sizes:
        raise WishlistError(f"No size given for {reference}. Use 'any' to accept every size.")

    return Item(code, sizes, variant, color.strip() or color_number)


def read(path):
    try:
        with open(path, encoding="utf-8") as file:
            # BaseLoader keeps everything as text: 02142275 is not octal, NO is not False
            data = yaml.load(file, Loader=yaml.BaseLoader) or {}
    except yaml.YAMLError as error:
        raise WishlistError(f"wishlist.yaml is not valid YAML: {error}") from error
    entries = (data.get("items") or []) if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise WishlistError("wishlist.yaml must contain a list called 'items'")
    return entries


def load(path):
    """Return the valid items and the problems found in the others."""
    items, problems = {}, []
    for number, entry in enumerate(read(path), 1):
        try:
            item = parse_item(entry)
        except WishlistError as error:
            problems.append(f"Entry {number}: {error}")
            continue
        if item.key in items:
            sizes = tuple(dict.fromkeys(items[item.key].sizes + item.sizes))
            item = Item(item.code, sizes, item.variant, item.color)
        items[item.key] = item
    return list(items.values()), problems


def write(path, entries):
    with open(path, "w", encoding="utf-8") as file:
        yaml.safe_dump({"items": entries}, file, sort_keys=False, allow_unicode=True)


def add(path, reference, sizes, color=""):
    entry = {"item": reference.strip(), "sizes": sizes, "color": color}
    new = parse_item(entry)
    entries = read(path)
    for existing in entries:
        try:
            current = parse_item(existing)
        except WishlistError:
            continue
        if current.key == new.key:
            existing["sizes"] = list(dict.fromkeys(current.sizes + new.sizes))
            break
    else:
        entry["sizes"] = list(new.sizes)
        if not color:
            del entry["color"]
        entries.append(entry)
    write(path, entries)


def remove(path, reference, sizes="", color=""):
    code, variant, color_number = parse_reference(reference)
    color = normalize(color or color_number)
    unwanted = {normalize(size) for size in sizes.split(",") if size.strip()}
    kept, removed = [], False
    for entry in read(path):
        try:
            item = parse_item(entry)
        except WishlistError:
            kept.append(entry)
            continue
        if (
            item.code != code
            or (color and normalize(item.color) != color)
            or (not color and variant and item.variant != variant)
        ):
            kept.append(entry)
            continue
        left = [size for size in item.sizes if unwanted and normalize(size) not in unwanted]
        removed = removed or len(left) < len(item.sizes)
        if left:
            kept.append({**entry, "sizes": left})
    if not removed:
        raise WishlistError(f"{reference} (with that size and colour) is not in the wishlist")
    write(path, kept)
