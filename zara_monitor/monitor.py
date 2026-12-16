import time
from dataclasses import replace

from . import arrivals, zara
from .history import History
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
    def __init__(self, items, browser, notifier, state, sleep=time.sleep, sections=(), history=None):
        self.items = items
        self.history = history or History()
        self.read_zara = False  # whether this round got anything from Zara
        self.sections = list(sections)
        self.browser = browser
        self.notifier = notifier
        self.state = state
        self.sleep = sleep

        # Forgotten when switched off, so switching on again doesn't announce a backlog
        followed = {section.key for section in self.sections}
        seen = state.data.get("new", {})
        if set(seen) - followed:
            state.data["new"] = {key: value for key, value in seen.items() if key in followed}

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
        self.history.record_run(self.items, self.sections)
        self.read_zara = False
        try:
            self._check_all()
        finally:
            if self.read_zara:
                self.history.record_success()

    def _check_all(self):
        # Kept in the state, because in the cloud every check is a new process
        if self.blocked_rounds and time.time() < self.state.data.get("retry_at", 0):
            log("Zara blocked recent checks, waiting before trying again")
            return
        targets = [(self.check, self.record_failure, item) for item in self.items]
        if not self.state.data.get("new_halted"):
            targets += [(self.check_new, self.record_new_failure, s) for s in self.sections]
        else:
            self.announce_new_halt()
        for index, (check, record_failure, target) in enumerate(targets):
            if index:
                self.sleep(3)
            try:
                check(target)
            except zara.Blocked as error:
                self.state.data["blocked_rounds"] = self.blocked_rounds + 1
                extra = self.blocked_rounds - BLOCKS_BEFORE_BACKOFF
                if extra >= 0:
                    wait = min(MAX_BACKOFF, 600 * 2 ** min(extra, 3))
                    self.state.data["retry_at"] = time.time() + wait
                self.state.save()
                log(str(error))
                if self.blocked_rounds >= BLOCKS_BEFORE_WARNING:
                    self.notice(
                        "blocked",
                        "⚠️ Zara is refusing the monitor's requests, so I could miss a restock. This "
                        "is a block, not a website change. I'll tell you when it works again.",
                    )
                return
            except zara.CheckFailed as error:
                record_failure(target, error)
            if self.halted or (check == self.check_new and self.state.data.get("new_halted")):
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
            url = item.page_url(self.state.data["items"][item.key])
            self.history.record_stock(item, product, colors, url)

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
        def read():
            product = zara.parse_page(self.browser.fetch(item.url), item.code)
            return product, zara.select_colors(product, item)

        return self.confirmed(read, item.code)

    def confirmed(self, read, label):
        # A half-rendered page can look like a redesign, so confirm before stopping
        for attempt in range(1, SITE_CHANGE_CONFIRMATIONS + 1):
            try:
                return read()
            except zara.SiteChanged as error:
                if attempt == SITE_CHANGE_CONFIRMATIONS:
                    raise
                log(f"{label}: possible site change ({error}), checking again")
                self.browser.close()
                self.sleep(20)

    def mark_working(self, item):
        self.state.data["items"].setdefault(item.key, {})["failures"] = 0
        self.clear_notice(f"failing:{item.key}")
        self.mark_reachable()

    def mark_reachable(self):
        self.read_zara = True
        self.state.data["blocked_rounds"] = 0
        self.state.data.pop("retry_at", None)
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

    def check_new(self, section):
        saved = self.state.data.setdefault("new", {}).setdefault(section.key, {})

        def load(url, number):
            return self.confirmed(
                lambda: zara.parse_new_page(self.browser.fetch(url), section.category, number),
                f"New {section.key}",
            )

        try:
            products, last_page = arrivals.read_section(
                section, load, saved.get("page", 1), self.sleep
            )
        except zara.SiteChanged as error:
            self.state.data["new_halted"] = {"reason": str(error), "url": section.url, "notified": False}
            self.state.save()
            self.announce_new_halt()
            return
        self.mark_reachable()
        self.clear_notice(f"new-failing-{section.key}")
        saved.update(page=last_page, failures=0)
        self.handle_arrivals(section, saved, products)

    def handle_arrivals(self, section, saved, products):
        since, arrived = saved.get("checked"), []
        if "seen" not in saved:
            # Everything that is already there is the starting point, not news
            log(f"New {section.key}: starting with {len(products)} products")
            text = (
                f"👀 Watching New in {section.title}. It has {len(products)} products now, "
                f"and I'll message you about the next ones.\n{section.url}"
            )
            if self.notifier.send(text):
                saved["seen"] = sorted(product.code for product in products)
        else:
            seen = set(saved["seen"])
            fresh = [product for product in products if product.code not in seen]
            log(f"New {section.key}: {len(products)} products, {len(fresh)} new")
            for text, codes in arrivals.build_messages(section, fresh) if fresh else ():
                if not self.notifier.send(text):
                    break  # the rest is retried next time
                seen.update(codes)
                arrived += [product for product in fresh if product.code in codes]
            # Never shrinks: a product that leaves and returns isn't new
            saved["seen"] = sorted(seen)
        saved["checked"] = self.history.now()
        self.state.save()
        self.history.record_section(section, len(products), arrived, since)

    def record_new_failure(self, section, error):
        saved = self.state.data.setdefault("new", {}).setdefault(section.key, {})
        saved["failures"] = saved.get("failures", 0) + 1
        self.state.save()
        log(f"New {section.key}: {error} (failure {saved['failures']})")
        if saved["failures"] >= FAILURES_BEFORE_WARNING:
            self.notice(
                f"new-failing-{section.key}",
                f"⚠️ I keep failing to read New in {section.title}. Still retrying.\n{section.url}",
            )

    def announce_new_halt(self):
        halted = self.state.data["new_halted"]
        if not halted["notified"]:
            halted["notified"] = self.notifier.send(
                "🛑 Zara's New pages changed and the code needs to be modified.\n"
                "I stopped watching for new products. Your wishlist is still monitored.\n"
                f"Problem: {halted['reason']}\nPage: {halted['url']}\n"
                "After fixing it, run the Monitor workflow with 'resume' checked."
            )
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
