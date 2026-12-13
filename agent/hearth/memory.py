# SPDX-License-Identifier: GPL-3.0
"""Preferences, facts, and repeated-request counts that survive a reboot."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path

from .util import read_json, write_json


def _blank() -> dict:
    return {
        "version": 1,
        "preferences": {
            "assistant_name": "Hearth",
            "user_name": "",
            "timezone": "",
            "verbosity": "normal",
        },
        "facts": [],
        "intent_counts": {},
    }


class MemoryStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, _blank())

    def load(self) -> dict:
        data = read_json(self.path, _blank())
        if not isinstance(data, dict):
            data = _blank()
        data.setdefault("preferences", _blank()["preferences"])
        data.setdefault("facts", [])
        data.setdefault("intent_counts", {})
        return data

    def save(self, data: dict) -> None:
        write_json(self.path, data)

    def preferences(self) -> dict:
        return dict(self.load()["preferences"])

    def set_preference(self, key: str, value: str) -> None:
        with self._lock:
            data = self.load()
            if key not in data["preferences"]:
                raise KeyError(key)
            data["preferences"][key] = value
            self.save(data)

    def add_fact(self, text: str, source: str = "user") -> None:
        text = text.strip()
        if not text:
            raise ValueError("A memory needs some text.")
        with self._lock:
            data = self.load()
            data["facts"].append(
                {
                    "text": text[:500],
                    "source": source,
                    "ts": datetime.now(timezone.utc).isoformat(),
                }
            )
            data["facts"] = data["facts"][-200:]
            self.save(data)

    def note_intent(self, key: str) -> int:
        with self._lock:
            data = self.load()
            counts = data["intent_counts"]
            counts[key] = int(counts.get(key, 0)) + 1
            data["intent_counts"] = counts
            self.save(data)
            return counts[key]

    def summary(self) -> str:
        data = self.load()
        prefs = data["preferences"]
        lines = [
            f"Assistant name: {prefs.get('assistant_name') or 'Hearth'}",
            f"User name: {prefs.get('user_name') or '(not set)'}",
        ]
        for fact in data["facts"][-8:]:
            lines.append(f"Remembered: {fact['text']}")
        return "\n".join(lines)
