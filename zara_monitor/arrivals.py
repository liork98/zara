"""Products that appear in Zara's "New" sections."""
from dataclasses import dataclass

from . import zara

MAX_PAGE_LOADS = 14
MAX_MESSAGE_LENGTH = 3500
MAX_MESSAGES = 3  # per section and check, as a big drop can be hundreds of products


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    slug: str
    category: str

    @property
    def url(self):
        return f"https://www.zara.com/gr/en/{self.slug}-l{self.category}.html"


SECTIONS = {
    section.key: section
    for section in (
        Section("woman", "Woman", "woman-new-in", "1180"),
        Section("man", "Man", "man-new-in", "711"),
        Section("girl", "Girl 6-14 years", "kids-girl-new-in", "391"),
        Section("boy", "Boy 6-14 years", "kids-boy-new-in", "228"),
        Section("babygirl", "Baby girl 1½-6 years", "kids-babygirl-new-in", "127"),
        Section("babyboy", "Baby boy 1½-6 years", "kids-babyboy-new-in", "43"),
        Section("baby", "Baby 0-18 months", "kids-baby-new-in", "7218"),
        Section("beauty", "Beauty", "woman-beauty-new", "7931"),
        Section("home", "Zara Home", "home-new-collection", "15856"),
        Section("homekids", "Zara Home kids", "home-kids-new-in", "3974"),
    )
}


def read_section(section, load, last_page, sleep):
    """Return every product in the section, and the number of its last page.

    Zara's pages are cumulative (page 12 holds pages 1 to 12) and a page after the last is a
    404, so loading the last page is enough. `last_page` is where it was the previous time.
    """
    page, low, high = max(1, last_page), 0, None
    for attempt in range(MAX_PAGE_LOADS):
        if attempt:
            sleep(2)
        url = section.url if page == 1 else f"{section.url}?page={page}"
        try:
            products, is_last = load(url, page)
        except zara.NotFound:
            if page == 1:
                raise zara.SiteChanged(f"the {section.title} New page no longer exists")
            high = page
        else:
            if is_last:
                return products, page
            low = page
        if high is None:
            page = low * 2 if low > last_page else low + 1  # usually it grew by one page
        elif high - low > 1:
            page = (low + high) // 2
        else:
            break
    # A partial list would turn the missing products into false "new" alerts later
    raise zara.CheckFailed(f"Could not read the whole {section.title} New list")


def describe(arrival):
    details = [arrival.name]
    if arrival.price is not None:
        details.append(f"€{arrival.price / 100:.2f}")
    if arrival.availability == "coming_soon":
        details.append("coming soon")
    elif arrival.availability == "out_of_stock":
        details.append("out of stock")
    return f"{' · '.join(details)}\n{arrival.url}"


def build_messages(section, products):
    """Return (text, the codes it covers) for each message to send."""
    header = f"🆕 {len(products)} new in {section.title}"
    messages, text, codes = [], header, []
    for number, product in enumerate(products):
        line = describe(product)
        if codes and len(text) + len(line) > MAX_MESSAGE_LENGTH:
            if len(messages) == MAX_MESSAGES - 1:
                rest = products[number:]
                text += f"\n\n…and {len(rest)} more: {section.url}"
                codes += [other.code for other in rest]
                break
            messages.append((text, codes))
            text, codes = f"{header} (continued)", []
        text += f"\n\n{line}"
        codes.append(product.code)
    messages.append((text, codes))
    return messages
