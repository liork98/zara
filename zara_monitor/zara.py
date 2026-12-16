"""Reads stock from the data Zara embeds in its product pages.

If Zara changes its site, this is the file to update.
"""
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from .wishlist import normalize

AVAILABLE = {"in_stock", "low_on_stock"}
UNAVAILABLE = {"out_of_stock", "coming_soon", "back_soon"}


class CheckFailed(Exception):
    """A temporary problem: try again later."""


class Blocked(CheckFailed):
    """Zara refused the request."""


class NotFound(Exception):
    """The product or the requested colour is not on Zara Greece right now."""


class ColorNotFound(NotFound):
    """The product exists, but not in the requested colour."""


class SiteChanged(Exception):
    """The page loaded, but not in the structure this code understands."""


@dataclass(frozen=True)
class Page:
    url: str
    status: int
    ready: bool
    title: str
    payload: object
    challenge: bool = False


@dataclass(frozen=True)
class Color:
    product_id: str
    number: str
    name: str
    sizes: tuple  # (size name, availability) pairs
    image: str = ""
    price: object = None  # in cents, or None. The dearest size's, where they differ
    size_prices: tuple = ()  # in the same order as sizes


@dataclass(frozen=True)
class Product:
    code: str
    product_id: str
    name: str
    colors: tuple
    released: object = None


@dataclass(frozen=True)
class Arrival:
    code: str
    name: str
    url: str
    price: object  # in cents, or None
    availability: str
    image: str = ""


def _check_loaded(page):
    """Raise if the page can't be used, and return the parts of its address."""
    parts = urlsplit(page.url)
    if page.status in (401, 403, 429) or page.title.strip() == "Access Denied" or page.challenge:
        raise Blocked(f"Zara refused the request (HTTP {page.status})")
    if page.status >= 500:
        raise CheckFailed(f"Zara returned HTTP {page.status}")
    if parts.hostname != "www.zara.com":
        # No connection, a Wi-Fi login page, or a waiting room
        raise CheckFailed("The browser did not reach zara.com")
    if not page.ready:
        raise CheckFailed("The page did not finish loading")
    if page.status in (404, 410):
        raise NotFound("Zara says this page does not exist")
    if not parts.path.startswith("/gr/"):
        raise CheckFailed("Zara redirected away from the Greek site")
    return parts


def parse_page(page, code):
    parts = _check_loaded(page)
    payload = page.payload
    if not isinstance(payload, dict):
        raise SiteChanged("window.zara.viewPayload is missing")
    if "product" not in payload:
        # Zara redirects unknown products to the homepage
        if f"-p{code}" not in parts.path and "viewName" in payload:
            raise NotFound("The product is not on Zara Greece")
        raise SiteChanged("the product data is missing")

    try:
        product = payload["product"]
        found = str(product["seo"]["seoProductId"])
        if not re.fullmatch(r"\d{8}", found):
            raise SiteChanged("the product code has a new format")
        if found != code:
            raise NotFound("Zara opened a different product")
        colors = tuple(_parse_color(color) for color in product["detail"]["colors"])
        if not colors:
            raise SiteChanged("the product has no colours")
        released = product.get("firstVisibleDate")
        return Product(found, str(product["id"]), str(product["name"]), colors, released)
    except (KeyError, TypeError) as error:
        raise SiteChanged(f"unexpected product data ({type(error).__name__}: {error})") from error


def _parse_color(color):
    if not isinstance(color["sizes"], list):
        raise SiteChanged("the size list has a new format")
    sizes, size_prices = [], []
    for size in color["sizes"]:
        name, availability = size["name"], size["availability"]
        if availability not in AVAILABLE | UNAVAILABLE:
            raise SiteChanged(f"unknown availability value {availability!r}")
        sizes.append((str(name), availability))
        size_price = size.get("price")
        size_prices.append(size_price if isinstance(size_price, int) else None)
    price = color.get("price")
    return Color(
        str(color["productId"]),
        str(color["id"]),
        str(color["name"]),
        tuple(sizes),
        _image(color, "mainImgs"),
        price if isinstance(price, int) else None,
        tuple(size_prices),
    )


def _image(container, field):
    """A photo for the dashboard. It's only decoration, so never a reason to stop."""
    try:
        media = container[field]
        media = media[0] if isinstance(media, list) else media
        url = media["extraInfo"]["deliveryUrl"]
        return url if url.startswith("https://static.zara.net/") else ""
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""


def parse_new_page(page, category, number):
    """Return (the products on a New page, whether it is the last page)."""
    parts = _check_loaded(page)
    if not parts.path.endswith(f"-l{category}.html"):
        raise SiteChanged("the New section moved to another address")
    if not isinstance(page.payload, dict):
        raise SiteChanged("window.zara.viewPayload is missing")
    try:
        pages = page.payload["paginationInfo"]
        if pages["page"] != number or not isinstance(pages["isLastPage"], bool):
            raise SiteChanged("the New section's pages work differently")
        groups = page.payload["productGroups"]
        if not isinstance(groups, list):
            raise SiteChanged("the New product list has a new format")
        arrivals, cards = {}, 0
        for group in groups:
            for element in group["elements"]:
                for card in element.get("commercialComponents") or []:
                    cards += 1
                    if card["type"] != "Product":
                        continue  # looks and banners
                    arrival = _parse_arrival(card)
                    if arrival:
                        arrivals.setdefault(arrival.code, arrival)
    except (KeyError, TypeError, AttributeError) as error:
        raise SiteChanged(f"unexpected New page data ({type(error).__name__}: {error})") from error
    if not arrivals:
        if cards:
            raise SiteChanged("no products could be read from the New section")
        raise CheckFailed("The New section is empty right now")
    return list(arrivals.values()), pages["isLastPage"]


def _parse_arrival(card):
    code = card["seo"]["seoProductId"]
    if not re.fullmatch(r"\d{8}", code or ""):
        return None
    url = f"https://www.zara.com/gr/en/{card['seo'].get('keyword') or ''}-p{code}.html?v1={card['id']}"
    price = card.get("price")
    if not isinstance(price, int) or card.get("priceUnavailable"):
        price = None
    try:
        image = _image(card["detail"]["colors"][0], "pdpMedia")
    except (KeyError, IndexError, TypeError):
        image = ""
    return Arrival(code, str(card["name"]), url, price, str(card.get("availability", "")), image)


def select_colors(product, item):
    colors = list(product.colors)
    if item.variant and item.variant != product.product_id:
        linked = [c for c in colors if c.product_id == item.variant]
        # For an unknown v1, Zara silently shows another colour or style
        if not linked:
            colors = []
        elif not item.color:
            colors = linked
    if item.color:
        wanted = normalize(item.color)
        colors = [c for c in colors if wanted in (normalize(c.number), normalize(c.name))]
    if not colors:
        # Sorted, because a changed text would be sent as a new warning
        offered = ", ".join(sorted(f"{c.name} ({c.number})" for c in product.colors))
        raise ColorNotFound(f"That colour is not listed. Colours right now: {offered}")
    return colors


def size_matches(wanted, offered):
    """Exact match, so S never matches XS. '6-7 years' matches '6-7 years (122 cm)'."""
    wanted, offered = normalize(wanted), normalize(offered)
    return wanted in ("any", offered, re.sub(r"\s*\([^)]*\)$", "", offered))
