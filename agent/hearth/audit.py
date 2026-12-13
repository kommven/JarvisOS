# SPDX-License-Identifier: GPL-3.0
"""Append-only audit log. Secret fields are redacted before they are written."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SECRET_KEYS = {"password", "token", "api_key", "secret", "authorization", "cloud_key", "phrase"}
MAX_BYTES = 5 * 1024 * 1024


def redact(value: Any, limit: int = 240) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if str(key).lower() in SECRET_KEYS:
                cleaned[key] = "***"
            else:
                cleaned[key] = redact(item, limit)
        return cleaned
    if isinstance(value, list):
        return [redact(item, limit) for item in value[:40]]
    if isinstance(value, str):
        if len(value) > limit:
            return value[:limit] + "…"
        return value
    return value


class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        tool: str,
        args: dict,
        decision: str,
        outcome: str,
        destructive: bool = False,
        detail: str = "",
        snapshot: str | None = None,
    ) -> dict:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "tool": tool,
            "args": redact(args),
            "decision": decision,
            "outcome": outcome,
            "destructive": destructive,
            "detail": detail[:500],
            "snapshot": snapshot,
        }
        line = json.dumps(entry, sort_keys=True)
        with self._lock:
            self._rotate()
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        return entry

    def recent(self, limit: int = 100) -> list[dict]:
        if not self.path.is_file():
            return []
        lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        entries = []
        for line in lines[-limit:]:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return entries

    def _rotate(self) -> None:
        if not self.path.is_file() or self.path.stat().st_size < MAX_BYTES:
            return
        previous = self.path.with_name("audit.log.1")
        if previous.exists():
            previous.unlink()
        self.path.replace(previous)
