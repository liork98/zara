import time
from dataclasses import replace

from . import zara
from .wishlist import display_code, normalize

SITE_CHANGE_CONFIRMATIONS = 3
# Cloud runs are minutes apart and each gets a new IP, so a few failures mean little
FAILURES_BEFORE_WARNING = 6
BLOCKS_BEFORE_WARNING = 6
BLOCKS_BEFORE_BACKOFF = 3
MAX_BACKOFF = 3600


def log(message):
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}", flush=True)


def notify_once(notifier, state, name, text):
    notices = state.data["notices"]
    if notices.get(name) != text and notifier.send(text):
        notices[name] = text
        state.save()


class Monitor:
    def __init__(self, items, browser, notifier, state, sleep=time.sleep):
        self.items = items
        self.browser = browser
        self.notifier = notifier
        self.state = state
        self.sleep = sleep

        wanted = {item.key for item in items}
        saved = state.data["items"]
        state.data["items"] = {key: value for key, value in saved.items() if key in wanted}
        # So that an item which is removed and added again gets its warnings again
        state.data["notices"] = {
            name: text
            for name, text in state.data["notices"].items()
            if ":" not in name or name.partition(":")[2] in wanted
        }
        state.save()

    @property
    def halted(self):
        return bool(self.state.data["halted"])

    @property
    def blocked_rounds(self):
        return self.state.data.get("blocked_rounds", 0)

    def notice(self, name, text):
        """Send a message once, until clear_notice(name)."""
        notify_once(self.notifier, self.state, name, text)

    def clear_notice(self, name):
        if self.state.data["notices"].pop(name, None) is None:
            return False
        self.state.save()
        return True

    def run(self, interval, duration=None, once=False):
        deadline = time.monotonic() + duration if duration else None
        while True:
            if self.halted:
                self.announce_halt()
                return
            self.check_all()
            if self.halted or once:
                return
            delay = interval
            if self.blocked_rounds:
                delay = max(interval, min(MAX_BACKOFF, interval * 2 ** min(self.blocked_rounds, 6)))
            if deadline and time.monotonic() + delay >= deadline:
                # While blocked, sit out the rest of the run instead of retrying on restart
                if self.blocked_rounds:
                    self.sleep(max(0, deadline - time.monotonic()))
                return
            self.sleep(delay)

    def check_all(self):
        # Kept in the state, because in the cloud every check is a new process
        if self.blocked_rounds and time.time() < self.state.data.get("retry_at", 0):
            log("Zara blocked recent checks, waiting before trying again")
            return
        for index, item in enumerate(self.items):
            if index:
                self.sleep(3)
            try:
                self.check(item)
            except zara.Blocked as error:
                self.state.data["blocked_rounds"] = self.blocked_rounds + 1
                extra = self.blocked_rounds - BLOCKS_BEFORE_BACKOFF
                if extra >= 0:
                    wait = min(MAX_BACKOFF, 600 * 2 ** min(extra, 3))
                    self.state.data["retry_at"] = time.time() + wait
                self.state.save()
                log(f"{item.code}: {error}")
                if self.blocked_rounds >= BLOCKS_BEFORE_WARNING:
                    self.notice(
                        "blocked",
                        "⚠️ Zara is refusing the monitor's requests, so I could miss a restock. This "
                        "is a block, not a website change. I'll tell you when it works again.",
                    )
                return
            except zara.CheckFailed as error:
                self.record_failure(item, error)
            if self.halted:
                return

    def check(self, item):
        try:
            product, colors = self.find_product(item)
        except zara.NotFound as error:
            self.mark_working(item)
            self.handle_not_found(item, error)
        except zara.SiteChanged as error:
            self.halt(item, error)
        else:
            self.mark_working(item)
            self.clear_notice(f"missing:{item.key}")
            self.handle_stock(item, product, colors)

    def find_product(self, item):
        saved = self.state.data["items"].setdefault(item.key, {})
        codes = [saved["code"]] if saved.get("code") else item.candidates()
        found, problem = [], zara.NotFound("The product is not on Zara Greece")
        for index, code in enumerate(codes):
            if index:
                self.sleep(3)
            try:
                found.append((code, *self.read_stock(replace(item, code=code))))
            except zara.ColorNotFound as error:
                problem = error  # more useful than "not found" for the other digits
            except zara.NotFound:
                pass
        if not found:
            raise problem
        if len(found) > 1:
            choices = "\n".join(
                f"{product.name}: {replace(item, code=code).url}" for code, product, _ in found
            )
            raise zara.NotFound(f"Several products share this code, so add it by link:\n{choices}\n")
        code, product, colors = found[0]
        if item.short:
            saved["code"] = code
        return product, colors

    def where(self, item):
        saved = self.state.data["items"].get(item.key, {})
        if item.short and not saved.get("code"):
            return f"Code {display_code(item.code)}"
        return item.page_url(saved)

    def read_stock(self, item):
        # A half-rendered page can look like a redesign, so confirm before stopping
        for attempt in range(1, SITE_CHANGE_CONFIRMATIONS + 1):
            try:
                product = zara.parse_page(self.browser.fetch(item.url), item.code)
                return product, zara.select_colors(product, item)
            except zara.SiteChanged as error:
                if attempt == SITE_CHANGE_CONFIRMATIONS:
                    raise
                log(f"{item.code}: possible site change ({error}), checking again")
                self.browser.close()
                self.sleep(20)

    def mark_working(self, item):
        self.state.data["blocked_rounds"] = 0
        self.state.data.pop("retry_at", None)
        self.state.data["items"].setdefault(item.key, {})["failures"] = 0
        self.clear_notice(f"failing:{item.key}")
        if self.clear_notice("blocked"):
            self.notifier.send("✅ Zara is reachable again. Monitoring is back to normal.")

    def record_failure(self, item, error):
        saved = self.state.data["items"].setdefault(item.key, {})
        saved["failures"] = saved.get("failures", 0) + 1
        self.state.save()
        log(f"{item.code}: {error} (failure {saved['failures']})")
        if saved["failures"] >= FAILURES_BEFORE_WARNING:
            self.notice(
                f"failing:{item.key}",
                f"⚠️ I keep failing to check this item, so I could miss a restock. Still retrying.\n{self.where(item)}",
            )

    def handle_not_found(self, item, error):
        log(f"{item.code}: {error}")
        # If it is listed again later, that counts as back in stock
        saved = self.state.data["items"][item.key]
        saved["available"] = []
        self.state.save()
        self.notice(
            f"missing:{item.key}",
            f"⚠️ I can't find this item on Zara Greece. {error}\n"
            f"I'll keep looking in case it returns.\n{self.where(item)}",
        )

    def handle_stock(self, item, product, colors):
        saved = self.state.data["items"][item.key]
        saved["name"] = product.name  # for /list
        current, lines = {}, []
        for color in colors:
            for size, availability in color.sizes:
                if not any(zara.size_matches(wanted, size) for wanted in item.sizes):
                    continue
                lines.append(f"{color.name} / {size}: {availability.replace('_', ' ')}")
                if availability in zara.AVAILABLE:
                    low = " (few left)" if availability == "low_on_stock" else ""
                    current[f"{color.product_id}:{normalize(size)}"] = f"{color.name}, size {size}{low}"
        log(f"{product.code} {product.name}: {'; '.join(lines) or 'requested size not listed'}")

        confirmed = saved.get("confirmed_sizes", [])
        new_sizes = [size for size in item.sizes if normalize(size) not in confirmed]
        if new_sizes:
            text = [f"👀 Watching {product.name} for size {', '.join(item.sizes)}", *lines]
            offered = list(dict.fromkeys(size for color in colors for size, _ in color.sizes))
            unlisted = [w for w in item.sizes if not any(zara.size_matches(w, o) for o in offered)]
            if unlisted:
                text.append(
                    f"⚠️ Size {', '.join(unlisted)} isn't listed right now "
                    f"(listed: {', '.join(offered) or 'none'}). Check the spelling. "
                    "If it's correct, I'll alert you when it appears."
                )
            if self.notifier.send("\n".join(text + [self.where(item)])):
                saved["confirmed_sizes"] = [normalize(size) for size in item.sizes]
        else:
            # Forget removed sizes, so adding one again is confirmed again
            saved["confirmed_sizes"] = [normalize(size) for size in item.sizes]

        already = set(saved.get("available", []))
        fresh = [key for key in current if key not in already]
        delivered = True
        if fresh:
            # "Back" only applies to a size that was already being watched
            title = "Available now" if new_sizes else "BACK IN STOCK"
            details = "\n".join(current[key] for key in fresh)
            delivered = self.notifier.send(f"🛍️ {title}: {product.name}\n{details}\n{self.where(item)}")
        # An alert that wasn't delivered stays unsaved, so the next round retries it
        saved["available"] = sorted(set(current) if delivered else already & set(current))
        self.state.save()

    def halt(self, item, error):
        log(f"Site change confirmed: {error}")
        self.state.data["halted"] = {"reason": str(error), "url": self.where(item), "notified": False}
        self.state.save()
        self.announce_halt()

    def announce_halt(self):
        halted = self.state.data["halted"]
        if not halted["notified"]:
            halted["notified"] = self.notifier.send(
                "🛑 The Zara website changed and the code needs to be modified.\n"
                "I stopped monitoring ALL items, because the results would not be reliable.\n"
                f"Problem: {halted['reason']}\nPage: {halted['url']}\n"
                "After fixing zara_monitor/zara.py, run the Monitor workflow with 'resume' checked."
            )
            self.state.save()
        log("Monitoring is stopped until the code is fixed and resumed (--resume).")
