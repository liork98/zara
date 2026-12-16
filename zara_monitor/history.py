"""What the dashboard shows: current stock, and a log of restocks and arrivals.

Kept apart from the alert state, and public: only put product data in here.
"""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import zara

ATHENS = ZoneInfo("Europe/Athens")
MAX_EVENTS = 5000
MAX_DAYS = 400
MAX_ARRIVALS = 24


class History:
    def __init__(self, path=None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        try:
            self.data = json.loads(self.path.read_text()) if self.path else {}
        except FileNotFoundError:
            self.data = {}
        except ValueError:
            # Statistics aren't worth losing alerts over
            print("::warning::history.json was unreadable, so the statistics start again")
            self.data = {}
        self.data.setdefault("started", self.now())
        for name in ("items", "sections", "stock", "checks"):
            self.data.setdefault(name, {})
        for name in ("events", "arrivals"):
            self.data.setdefault(name, [])

    def now(self):
        return int(self.clock())

    def save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, separators=(",", ":"), ensure_ascii=False))
        os.replace(temporary, self.path)

    def record_run(self, items, sections):
        """Note that the monitor ran, and what it is following."""
        self.data["last_run"] = self.now()
        followed = self.data["items"]
        self.data["items"] = {
            item.key: {
                **followed.get(item.key, {}),
                "code": item.code,
                "sizes": list(item.sizes),
                "color": item.color,
            }
            for item in items
        }
        known = self.data["sections"]
        self.data["sections"] = {
            section.key: {**known.get(section.key, {}), "title": section.title, "url": section.url}
            for section in sections
        }
        self.save()

    def record_success(self):
        """Count a round that really read Zara, so the statistics show their coverage."""
        now = self.now()
        self.data["last_success"] = now
        day = datetime.fromtimestamp(now, ATHENS).date().isoformat()
        checks = self.data["checks"]
        checks[day] = checks.get(day, 0) + 1
        for old in sorted(checks)[:-MAX_DAYS]:
            del checks[old]
        self.save()

    def record_stock(self, item, product, colors, url):
        now, shown = self.now(), []
        for color in colors:
            sizes = {name: state in zara.AVAILABLE for name, state in color.sizes}
            before = self.data["stock"].get(color.product_id)
            if before:
                for size in dict.fromkeys([*before["sizes"], *sizes]):
                    available = sizes.get(size, False)
                    if available == before["sizes"].get(size, False):
                        continue
                    self.add_event(
                        type="restock" if available else "soldout",
                        since=before["at"],  # it happened between then and now
                        code=product.code,
                        name=product.name,
                        color=color.name,
                        size=size,
                        watched=any(zara.size_matches(wanted, size) for wanted in item.sizes),
                    )
            self.data["stock"][color.product_id] = {"at": now, "sizes": sizes}
            prices = color.size_prices or (None,) * len(color.sizes)
            shown.append(
                {
                    "id": color.product_id,
                    "name": color.name,
                    "image": color.image,
                    "price": color.price,
                    "sizes": [
                        {
                            "name": name,
                            "state": state,
                            "price": price or color.price,  # can differ by size, as in bedding
                            "watched": any(zara.size_matches(wanted, name) for wanted in item.sizes),
                        }
                        for (name, state), price in zip(color.sizes, prices)
                    ],
                }
            )
        self.data["items"].setdefault(item.key, {}).update(
            name=product.name, url=url, released=product.released, checked=now, colors=shown
        )
        self.save()

    def record_section(self, section, count, arrived, since):
        now = self.now()
        self.data["sections"].setdefault(section.key, {}).update(count=count, checked=now)
        if arrived:
            self.add_event(type="new", since=since, section=section.title, count=len(arrived))
            latest = [
                {
                    "at": now,
                    "section": section.title,
                    "name": product.name,
                    "url": product.url,
                    "price": product.price,
                    "image": product.image,
                }
                for product in arrived[:MAX_ARRIVALS]
            ]
            self.data["arrivals"] = (latest + self.data["arrivals"])[:MAX_ARRIVALS]
        self.save()

    def add_event(self, **event):
        self.data["events"].append({"at": self.now(), **event})
        del self.data["events"][:-MAX_EVENTS]
