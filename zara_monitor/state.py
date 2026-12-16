import json
import os
from pathlib import Path


class State:
    """What was already seen and notified, so restarts don't repeat alerts."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        try:
            self.data = json.loads(self.path.read_text()) if self.path else {}
        except FileNotFoundError:
            self.data = {}
        self.data.setdefault("items", {})
        self.data.setdefault("halted", None)
        self.data.setdefault("notices", {})

    def save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, indent=2))
        os.replace(temporary, self.path)
