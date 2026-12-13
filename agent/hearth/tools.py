# SPDX-License-Identifier: GPL-3.0
"""Tools the assistant can use after the permission check says allow, or after
the user confirms an ask.
"""

from __future__ import annotations

import json
import shlex
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .config import HearthConfig
from .permissions import PACKAGE_NAME, Policy, classify_shell, resolve_path
from .skills import SkillError, SkillStore
from .snapshots import Snapshots
from .util import Runner, clip, format_result, read_json, write_json


class ToolError(RuntimeError):
    pass


class Toolbox:
    def __init__(
        self,
        config: HearthConfig,
        policy: Policy,
        snapshots: Snapshots,
        skills: SkillStore,
        runner: Runner,
        fetcher: Callable[[str], str],
        clock: Callable[[], datetime] | None = None,
    ):
        self.config = config
        self.policy = policy
        self.snapshots = snapshots
        self.skills = skills
        self.runner = runner
        self.fetcher = fetcher
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.last_snapshot_id: str | None = None

    def execute(self, tool: str, args: dict) -> str:
        self.last_snapshot_id = None
        decision = self.policy.evaluate(tool, args or {})
        if decision.level == "deny":
            raise ToolError(decision.reason)
        handler = {
            "files.list": self._list,
            "files.read": self._read,
            "files.write": self._write,
            "files.delete": self._delete,
            "files.move": self._move,
            "shell.run": self._shell,
            "packages.install": self._install,
            "packages.remove": self._remove,
            "settings.volume": self._volume,
            "settings.brightness": self._brightness,
            "settings.wifi_scan": self._wifi_scan,
            "settings.wifi_connect": self._wifi_connect,
            "web.search": self._search,
            "apps.open": self._open_app,
            "apps.list": self._list_apps,
            "reminders.add": self._add_reminder,
            "reminders.list": self._list_reminders,
            "reminders.cancel": self._cancel_reminder,
            "skills.propose": self._propose_skill,
            "skills.run": self._run_skill,
            "snapshots.create": self._create_snapshot,
            "snapshots.rollback": self._rollback_snapshot,
        }.get(tool)
        if handler is None:
            raise ToolError(f"Unknown tool {tool}.")
        return handler(args or {})

    def due_reminders(self) -> list[dict]:
        now = self.clock()
        items = self._reminders()
        fired = []
        changed = False
        for item in items:
            if item.get("done"):
                continue
            due = datetime.fromisoformat(item["due"])
            if due <= now:
                item["done"] = True
                item["notified"] = True
                fired.append(item)
                changed = True
        if changed:
            write_json(self.config.reminders_path, items)
        return fired

    def _list(self, args: dict) -> str:
        path = resolve_path(str(args.get("path", str(self.config.home_dir))), self.config.home_dir)
        if not path.exists():
            raise ToolError("That path does not exist.")
        if path.is_file():
            return path.name
        names = []
        for child in sorted(path.iterdir()):
            names.append(child.name + ("/" if child.is_dir() else ""))
            if len(names) >= 200:
                names.append("…")
                break
        return "\n".join(names) or "(empty)"

    def _read(self, args: dict) -> str:
        path = resolve_path(str(args.get("path", "")), self.config.home_dir)
        if not path.is_file():
            raise ToolError("That path is not a file.")
        if path.stat().st_size > 1_000_000:
            raise ToolError("That file is larger than 1 MB.")
        return clip(path.read_text(errors="replace"))

    def _write(self, args: dict) -> str:
        content = args.get("content")
        if not isinstance(content, str) or len(content.encode()) > 1_000_000:
            raise ToolError("The file contents must be text under 1 MB.")
        path = resolve_path(str(args.get("path", "")), self.config.home_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return f"Wrote {path}."

    def _delete(self, args: dict) -> str:
        path = resolve_path(str(args.get("path", "")), self.config.home_dir)
        if not path.exists():
            raise ToolError("That path does not exist.")
        if path.is_dir():
            if not args.get("recursive"):
                raise ToolError("Refusing to delete a directory unless recursive is set.")
            shutil.rmtree(path)
        else:
            path.unlink()
        return f"Deleted {path}."

    def _move(self, args: dict) -> str:
        src = resolve_path(str(args.get("src", "")), self.config.home_dir)
        dest = resolve_path(str(args.get("dest", "")), self.config.home_dir)
        if not src.exists():
            raise ToolError("The source path does not exist.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        return f"Moved {src} to {dest}."

    def _shell(self, args: dict) -> str:
        command = str(args.get("command", ""))
        decision = classify_shell(command, self.config)
        if decision.level == "deny":
            raise ToolError(decision.reason)
        if decision.shell_features:
            argv = ["bash", "-lc", command]
        else:
            try:
                argv = shlex.split(command)
            except ValueError as exc:
                raise ToolError("The command could not be parsed.") from exc
            from .permissions import strip_sudo
            argv = strip_sudo(argv)
        if not argv:
            raise ToolError("The command is empty.")
        return format_result(self.runner(argv, timeout=60))

    def _install(self, args: dict) -> str:
        name = str(args.get("name", ""))
        if not PACKAGE_NAME.fullmatch(name):
            raise ToolError("That package name is not allowed.")
        snap = self.snapshots.create(f"before installing {name}")
        self.last_snapshot_id = snap["id"]
        update = self.runner(["apt-get", "update"], timeout=300)
        if update.returncode != 0:
            return format_result(update) + f"\nSnapshot: {snap['id']}"
        result = self.runner(["apt-get", "install", "-y", "--", name], timeout=900)
        return format_result(result) + f"\nSnapshot: {snap['id']}"

    def _remove(self, args: dict) -> str:
        name = str(args.get("name", ""))
        if not PACKAGE_NAME.fullmatch(name):
            raise ToolError("That package name is not allowed.")
        snap = self.snapshots.create(f"before removing {name}")
        self.last_snapshot_id = snap["id"]
        result = self.runner(["apt-get", "remove", "-y", "--", name], timeout=900)
        return format_result(result) + f"\nSnapshot: {snap['id']}"

    def _volume(self, args: dict) -> str:
        percent = args.get("percent")
        if isinstance(percent, str) and percent.isdigit():
            percent = int(percent)
        if not isinstance(percent, int) or isinstance(percent, bool) or not 0 <= percent <= 100:
            raise ToolError("Volume must be a whole number from 0 to 100.")
        fraction = f"{percent / 100:.2f}"
        result = self.runner(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", fraction], timeout=15)
        if result.returncode == 127:
            result = self.runner(["amixer", "sset", "Master", f"{percent}%"], timeout=15)
        if result.returncode != 0:
            raise ToolError(result.stderr.strip() or "Could not set the volume.")
        return f"Volume set to {percent}%."

    def _brightness(self, args: dict) -> str:
        percent = args.get("percent")
        if isinstance(percent, str) and percent.isdigit():
            percent = int(percent)
        if not isinstance(percent, int) or isinstance(percent, bool) or not 0 <= percent <= 100:
            raise ToolError("Brightness must be a whole number from 0 to 100.")
        result = self.runner(["brightnessctl", "set", f"{percent}%"], timeout=15)
        if result.returncode != 0:
            raise ToolError(result.stderr.strip() or "Could not set the brightness.")
        return f"Brightness set to {percent}%."

    def _wifi_scan(self, args: dict) -> str:
        result = self.runner(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi"], timeout=30)
        if result.returncode != 0:
            raise ToolError(result.stderr.strip() or "Wi-Fi scan failed. Is NetworkManager running?")
        return format_result(result)

    def _wifi_connect(self, args: dict) -> str:
        ssid = str(args.get("ssid", ""))
        password = str(args.get("password", ""))
        if not ssid or len(ssid) > 32 or any(ord(ch) < 32 for ch in ssid):
            raise ToolError("The Wi-Fi name is missing or contains control characters.")
        if any(ord(ch) < 32 for ch in password):
            raise ToolError("The Wi-Fi password contains control characters.")
        argv = ["nmcli", "dev", "wifi", "connect", ssid]
        if password:
            argv.extend(["password", password])
        result = self.runner(argv, timeout=40)
        if result.returncode != 0:
            raise ToolError(result.stderr.strip() or "Could not connect to that network.")
        return f"Connected to {ssid}."

    def _search(self, args: dict) -> str:
        query = str(args.get("query", "")).strip()
        if not query or len(query) > 300:
            raise ToolError("The search query is empty or too long.")
        import urllib.parse
        url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode(
            {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"}
        )
        try:
            raw = self.fetcher(url)
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ToolError("The search service returned something that was not JSON.") from exc
        except OSError as exc:
            raise ToolError(f"The search could not be completed. {exc}") from exc
        return format_search(payload)

    def _open_app(self, args: dict) -> str:
        import re
        raw = str(args.get("desktop_id", "")).strip()
        stem = raw[:-8] if raw.endswith(".desktop") else raw
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,80}", stem):
            raise ToolError("That application id is not allowed.")
        path = self.config.app_dir / f"{stem}.desktop"
        if not path.is_file():
            raise ToolError("That application is not installed.")
        result = self.runner(["gtk-launch", stem], timeout=20)
        if result.returncode != 0:
            raise ToolError(result.stderr.strip() or f"Could not open {stem}.")
        return f"Opened {stem}."

    def _list_apps(self, args: dict) -> str:
        if not self.config.app_dir.is_dir():
            return "No application directory is available."
        names = sorted(path.name for path in self.config.app_dir.glob("*.desktop"))
        return "\n".join(names[:200]) or "No applications are installed there."

    def _add_reminder(self, args: dict) -> str:
        text = str(args.get("text", "")).strip()
        if not text:
            raise ToolError("A reminder needs text.")
        due = self._due_from(args)
        item = {
            "id": uuid.uuid4().hex[:12],
            "text": text[:300],
            "due": due.astimezone(timezone.utc).isoformat(),
            "done": False,
        }
        items = self._reminders()
        items.append(item)
        write_json(self.config.reminders_path, items)
        return f"Reminder {item['id']} set for {item['due']}: {item['text']}"

    def _list_reminders(self, args: dict) -> str:
        items = [item for item in self._reminders() if not item.get("done")]
        if not items:
            return "No open reminders."
        return "\n".join(f"{item['id']}  {item['due']}  {item['text']}" for item in items)

    def _cancel_reminder(self, args: dict) -> str:
        ident = str(args.get("id", "")).strip()
        items = self._reminders()
        kept = [item for item in items if item.get("id") != ident]
        if len(kept) == len(items):
            raise ToolError("No reminder has that id.")
        write_json(self.config.reminders_path, kept)
        return f"Cancelled reminder {ident}."

    def _due_from(self, args: dict) -> datetime:
        if args.get("minutes") is not None:
            try:
                minutes = int(args["minutes"])
            except (TypeError, ValueError) as exc:
                raise ToolError("Minutes must be a whole number.") from exc
            if minutes < 0 or minutes > 60 * 24 * 365:
                raise ToolError("That reminder is too far away.")
            return self.clock() + timedelta(minutes=minutes)
        if args.get("at"):
            try:
                due = datetime.fromisoformat(str(args["at"]))
            except ValueError as exc:
                raise ToolError("The time needs to be ISO 8601, such as 2026-12-13T21:00:00+00:00.") from exc
            if due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
            return due
        raise ToolError("Say when the reminder is due, in minutes or as a timestamp.")

    def _reminders(self) -> list:
        data = read_json(self.config.reminders_path, [])
        return data if isinstance(data, list) else []

    def _propose_skill(self, args: dict) -> str:
        try:
            result = self.skills.propose(
                str(args.get("name", "")),
                str(args.get("description", "")),
                args.get("files") or {},
                str(args.get("test", "")),
                bool(args.get("system")),
            )
        except SkillError as exc:
            raise ToolError(str(exc)) from exc
        state = "passed" if result["tests_passed"] else "failed"
        return (
            f"Staged skill {result['name']}. Tests {state} in the {result['sandbox']} sandbox. "
            "Approve it in the Skills panel to keep it. "
            f"{result['stderr'] or result['stdout']}"
        ).strip()

    def _run_skill(self, args: dict) -> str:
        try:
            result = self.skills.run(str(args.get("name", "")), str(args.get("arg", "")))
        except SkillError as exc:
            raise ToolError(str(exc)) from exc
        if not result.ok:
            raise ToolError(result.stderr.strip() or "The skill failed.")
        return clip(result.stdout.strip() or "(no output)")

    def _create_snapshot(self, args: dict) -> str:
        snap = self.snapshots.create(str(args.get("reason", "manual")))
        self.last_snapshot_id = snap["id"]
        return f"Snapshot {snap['id']} ({snap['kind']}) saved."

    def _rollback_snapshot(self, args: dict) -> str:
        from .snapshots import SnapshotError
        try:
            result = self.snapshots.rollback(str(args.get("id", "")))
        except SnapshotError as exc:
            raise ToolError(str(exc)) from exc
        return f"Restored snapshot {result['id']} ({result['kind']})."


def format_search(payload: dict) -> str:
    lines = []
    abstract = (payload.get("AbstractText") or "").strip()
    if abstract:
        lines.append(abstract)
        url = (payload.get("AbstractURL") or "").strip()
        if url:
            lines.append(url)
    added = 0
    for topic in payload.get("RelatedTopics") or []:
        if added >= 5:
            break
        if isinstance(topic, dict) and topic.get("Text"):
            lines.append("- " + str(topic["Text"]))
            added += 1
        elif isinstance(topic, dict):
            for sub in topic.get("Topics") or []:
                if isinstance(sub, dict) and sub.get("Text"):
                    lines.append("- " + str(sub["Text"]))
                    added += 1
                    if added >= 5:
                        break
    if not lines:
        return "No instant answer for that search. The query was sent to DuckDuckGo."
    lines.append("Source: DuckDuckGo instant answers. This query left the machine.")
    return "\n".join(lines)
