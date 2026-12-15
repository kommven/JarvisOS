# SPDX-License-Identifier: GPL-3.0
"""The assistant: chat, confirmation, memory, and the tool loop."""

from __future__ import annotations

import json
import re
import secrets
import threading
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .audit import AuditLog
from .changes import ChangeLog
from .config import HearthConfig
from .hardware import detect_gpu, detect_ram_mb, persistence_status
from .llm import LLM, LLMError
from .memory import MemoryStore
from .permissions import Policy
from .session import read_startup
from .skills import SkillError, SkillStore
from .snapshots import Snapshots
from .tools import Toolbox, ToolError
from .util import Runner, atomic_write, default_runner
from .voice import Voice, VoiceError

DESTROY_PHRASE = "YES"


@dataclass
class Pending:
    id: str
    tool: str
    args: dict
    destructive: bool
    shell_features: bool
    summary: str
    resume: list | None = field(default=None)

    def public(self) -> dict:
        from .audit import redact
        return {
            "id": self.id,
            "tool": self.tool,
            "destructive": self.destructive,
            "shell_features": self.shell_features,
            "summary": self.summary,
            "args_preview": redact(self.args, limit=4000),
        }


def parse_tool_call(text: str) -> dict | None:
    for line in text.splitlines():
        stripped = line.strip()
        payload = None
        if stripped.startswith("TOOL "):
            payload = stripped[5:].strip()
        elif stripped.startswith("TOOL:"):
            payload = stripped[5:].strip()
        if payload is None:
            continue
        return _tool_payload(payload)
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return _tool_payload(stripped)
    return None


def _tool_payload(payload: str) -> dict | None:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("tool"), str):
        return None
    args = data.get("args") or {}
    if not isinstance(args, dict):
        return None
    return {"tool": data["tool"], "args": args}


def describe(tool: str, args: dict) -> str:
    if tool == "shell.run":
        return "run " + str(args.get("command", ""))[:180]
    if tool in {"files.read", "files.list", "files.write", "files.delete"}:
        return f"{tool} {args.get('path', '')}"
    if tool == "files.move":
        return f"move {args.get('src', '')} to {args.get('dest', '')}"
    if tool in {"packages.install", "packages.remove"}:
        return f"{tool} {args.get('name', '')}"
    if tool == "skills.propose":
        return f"stage skill {args.get('name', '')}"
    if tool == "skills.run":
        return f"run skill {args.get('name', '')}"
    if tool == "web.search":
        return "search for " + str(args.get("query", ""))[:120]
    if tool == "settings.volume":
        return f"set volume to {args.get('percent')}"
    if tool == "settings.brightness":
        return f"set brightness to {args.get('percent')}"
    if tool == "settings.wifi_connect":
        return "connect to Wi-Fi " + str(args.get("ssid", ""))
    if tool == "reminders.add":
        return "set a reminder: " + str(args.get("text", ""))[:80]
    if tool == "snapshots.rollback":
        return "roll back snapshot " + str(args.get("id", ""))
    return tool


def default_fetcher(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "HearthOS/0.1 (local agent)"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.read(1_000_000).decode("utf-8", "replace")


class HearthAgent:
    def __init__(
        self,
        config: HearthConfig,
        runner: Runner | None = None,
        fetcher=None,
        fstype_probe=None,
        clock=None,
    ):
        self.config = config
        config.ensure_dirs()
        self.runner = runner or default_runner
        self.audit = AuditLog(config.audit_path)
        self.memory = MemoryStore(config.memory_path)
        self.policy = Policy(config)
        self.snapshots = Snapshots(config, runner=self.runner, fstype_probe=fstype_probe)
        self.skills = SkillStore(config)
        self.llm = LLM(config)
        self.voice = Voice()
        self.changes = ChangeLog(config.changes_dir)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.tools = Toolbox(
            config,
            self.policy,
            self.snapshots,
            self.skills,
            self.runner,
            fetcher or default_fetcher,
            clock=self.clock,
        )
        self.pending: Pending | None = None
        self.notifications: list[dict] = []
        self._lock = threading.Lock()

    def ensure_token(self) -> str:
        path = self.config.token_path
        if path.is_file():
            token = path.read_text().strip()
            if token:
                return token
        token = secrets.token_hex(24)
        path.write_text(token + "\n")
        try:
            import grp
            import os
            gid = grp.getgrnam("hearth").gr_gid
            os.chown(self.config.state_dir, 0, gid)
            os.chmod(self.config.state_dir, 0o750)
            os.chown(path, 0, gid)
            os.chmod(path, 0o640)
        except (ImportError, KeyError, PermissionError, OSError):
            try:
                import os
                os.chmod(path, 0o600)
            except OSError:
                pass
        return token

    def chat(self, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            raise ValueError("Write a message first.")
        with self._lock:
            if self.pending is not None:
                return self._result(
                    "A confirmation is waiting. Approve it or cancel it before the next request.",
                    pending=self.pending.public(),
                )
            self._append("user", text)
            suggestion = self._repetition(text)
            if self.llm.backend() == "builtin":
                result = self._builtin(text)
            else:
                result = self._llm_chat(text)
            if suggestion:
                result["suggestion"] = suggestion
            if result.get("reply"):
                self._append("assistant", result["reply"])
            result["backend"] = self.llm.backend()
            return result

    def confirm(self, action_id: str, approve: bool, phrase: str = "") -> dict:
        with self._lock:
            pending = self.pending
            if pending is None or pending.id != action_id:
                raise KeyError("That confirmation is not waiting.")
            if not approve:
                self.audit.record(pending.tool, pending.args, "ask", "rejected", pending.destructive)
                self.pending = None
                return self._finish("Cancelled.")
            if pending.destructive and phrase.strip() != DESTROY_PHRASE:
                raise ValueError("Type YES to confirm a destructive action.")
            decision = self.policy.evaluate(pending.tool, pending.args)
            self.pending = None
            output = self._execute(pending.tool, pending.args, decision)
            if pending.resume and self.llm.backend() != "builtin":
                output = self._resume(pending, output)
            return self._finish(output)

    def status(self) -> dict:
        self.poll_reminders()
        ram = detect_ram_mb()
        gpu = detect_gpu()
        recommended = self.llm.recommend(ram, gpu.get("vram_mb", 0))
        return {
            "version": _version(),
            "welcome": self.greeting(),
            "backend": self.llm.backend(),
            "hardware": {"ram_mb": ram, "gpu": gpu.get("name", "none"), "vram_mb": gpu.get("vram_mb", 0)},
            "model": {
                "active": self.llm.active_model(),
                "recommended": None if recommended is None else {
                    "id": recommended["id"],
                    "name": recommended["name"],
                    "license": recommended["license"],
                    "bytes": sum(int(item["bytes"]) for item in recommended["files"]),
                },
                "download": self.llm.progress(),
            },
            "persistence": persistence_status(),
            "startup": read_startup(self.config.state_dir / "startup.json"),
            "colibri": self.llm.colibri_status(),
            "voice": self.voice.status(),
            "cloud_enabled": bool(self.llm.settings().get("cloud_enabled")),
            "pending": None if self.pending is None else self.pending.public(),
            "notifications": list(self.notifications),
        }

    def greeting(self) -> str:
        name = self.memory.preferences().get("assistant_name") or "Hearth"
        ram = detect_ram_mb()
        recommended = self.llm.recommend(ram, detect_gpu().get("vram_mb", 0))
        active = self.llm.active_model()
        parts = [f"{name} is here. This assistant runs on this computer.", f"Memory on this machine: {ram} MB."]
        if active:
            parts.append(f"Local model: {active['name']}.")
        elif recommended:
            parts.append(
                f"No local model is installed yet. A good fit is {recommended['name']}, "
                "and the first-run panel can download it."
            )
        else:
            parts.append(
                "This machine does not have enough memory for a pinned local model. "
                "File, reminder, and system tools still work."
            )
        parts.append("Cloud models are off until you turn them on and save your own key.")
        return " ".join(parts)

    def poll_reminders(self) -> list[dict]:
        with self._lock:
            fired = self.tools.due_reminders()
            notes = [{"text": item["text"], "due": item["due"]} for item in fired]
            self.notifications.extend(notes)
            self.notifications = self.notifications[-20:]
        if self.llm.settings().get("voice_enabled"):
            for note in notes:
                try:
                    self.voice.speak(f"Reminder. {note['text']}")
                except VoiceError:
                    break
        return notes

    def settings_view(self) -> dict:
        data = self.llm.settings()
        data["cloud_key_set"] = self.llm.key_present()
        data["permissions"] = self.policy.rules()
        return data

    def update_settings(self, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise ValueError("Settings need to be an object.")
        if "cloud_key" in patch:
            key = str(patch.pop("cloud_key") or "")
            if key.strip() == "":
                self.config.cloud_key_path.unlink(missing_ok=True)
            else:
                atomic_write(self.config.cloud_key_path, key.strip() + "\n", mode=0o600)
        if "assistant_name" in patch:
            self.memory.set_preference("assistant_name", str(patch.pop("assistant_name"))[:40] or "Hearth")
        if "user_name" in patch:
            self.memory.set_preference("user_name", str(patch.pop("user_name"))[:80])
        settings = self.llm.settings()
        for key, value in patch.items():
            if key in settings and key != "cloud_key":
                settings[key] = value
        if settings.get("backend") not in {"local", "cloud"}:
            raise ValueError("Backend must be local or cloud.")
        if settings.get("cloud_enabled") and settings.get("cloud_base_url"):
            if not str(settings["cloud_base_url"]).startswith("https://"):
                raise ValueError("The cloud base URL must start with https://.")
        if settings.get("backend") == "cloud" and not self.llm.key_present():
            raise ValueError("Save an API key before switching the backend to a cloud model.")
        from .util import write_json
        write_json(self.config.settings_path, settings)
        self.changes.commit_file("settings.json", json.dumps(settings, indent=2) + "\n", "Update settings")
        return self.settings_view()

    def update_permissions(self, tools: dict) -> dict:
        current = self.policy.rules()
        for name, level in tools.items():
            if name not in current or level not in {"allow", "ask", "deny"}:
                raise ValueError(f"Cannot set permission for {name}.")
            current[name] = level
        text = json.dumps({"tools": current}, indent=2) + "\n"
        atomic_write(self.config.permissions_override, text)
        self.changes.commit_file("permissions.json", text, "Update permissions")
        return current

    def rollback_changes(self, phrase: str = "") -> dict:
        if phrase.strip() != DESTROY_PHRASE:
            raise ValueError("Type YES to roll back the last settings change.")
        from .changes import ChangeError
        try:
            sha = self.changes.rollback()
        except ChangeError as exc:
            raise ValueError(str(exc)) from exc
        permissions = self.changes.read("permissions.json")
        if permissions:
            atomic_write(self.config.permissions_override, permissions)
        settings = self.changes.read("settings.json")
        if settings:
            atomic_write(self.config.settings_path, settings)
        return {"commit": sha}

    def approve_skill(self, name: str) -> dict:
        manifest = self.skills.manifest(name)
        snapshot_id = None
        if manifest.get("system"):
            snapshot_id = self.snapshots.create(f"before skill {name}")["id"]
        try:
            result = self.skills.approve(name, snapshot_id=snapshot_id)
        except SkillError as exc:
            raise ValueError(str(exc)) from exc
        self.audit.record("skills.approve", {"name": name}, "allow", "executed", bool(manifest.get("system")), snapshot=snapshot_id)
        return result

    def reject_skill(self, name: str) -> dict:
        self.skills.reject(name)
        self.audit.record("skills.reject", {"name": name}, "allow", "executed")
        return {"name": name, "rejected": True}

    def rollback_skill(self, phrase: str = "") -> dict:
        if phrase.strip() != DESTROY_PHRASE:
            raise ValueError("Type YES to roll back the last skill.")
        try:
            sha = self.skills.rollback()
        except SkillError as exc:
            raise ValueError(str(exc)) from exc
        self.audit.record("skills.rollback", {}, "ask", "executed", True)
        return {"commit": sha}

    def rollback_snapshot(self, snapshot_id: str, phrase: str = "") -> dict:
        if phrase.strip() != DESTROY_PHRASE:
            raise ValueError("Type YES to roll back a snapshot.")
        from .snapshots import SnapshotError
        try:
            result = self.snapshots.rollback(snapshot_id)
        except SnapshotError as exc:
            raise ValueError(str(exc)) from exc
        self.audit.record("snapshots.rollback", {"id": snapshot_id}, "ask", "executed", True)
        return result

    def create_snapshot(self, reason: str = "manual") -> dict:
        snap = self.snapshots.create(reason or "manual")
        self.audit.record("snapshots.create", {"reason": reason}, "allow", "executed", snapshot=snap["id"])
        return snap

    def start_download(self, model_id: str | None = None) -> dict:
        if not model_id:
            recommended = self.llm.recommend(detect_ram_mb(), detect_gpu().get("vram_mb", 0))
            if recommended is None:
                raise ValueError("This machine does not have enough memory for a pinned local model.")
            model_id = recommended["id"]
        if self.llm.model_by_id(model_id) is None:
            raise ValueError("That model is not in the pinned catalog.")

        def _run() -> None:
            try:
                self.llm.download(model_id)
            except LLMError:
                return

        threading.Thread(target=_run, name="hearth-download", daemon=True).start()
        return {"state": "downloading", "model": model_id}

    def transcript(self, limit: int = 200) -> list[dict]:
        return self._recent_transcript(limit)

    def _builtin(self, text: str) -> dict:
        stripped = text.strip()
        low = stripped.lower()
        if low in {"hello", "hi", "hey", "help", "status", "who are you"}:
            return self._result(self.greeting())
        if low in {"time", "date", "what time is it"}:
            return self._result(self.clock().strftime("%Y-%m-%d %H:%M:%S %Z").strip())
        if low in {"disk", "disk space", "free space", "df"}:
            return self._dispatch("shell.run", {"command": "df -hP"})
        if low in {"scan wifi", "wifi scan"}:
            return self._dispatch("settings.wifi_scan", {})
        match = re.match(r"remind me to (.+) in (\d+) minutes?$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("reminders.add", {"text": match.group(1).strip(), "minutes": int(match.group(2))})
        match = re.match(r"(?:set )?volume(?: to)? (\d{1,3})$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("settings.volume", {"percent": int(match.group(1))})
        match = re.match(r"(?:set )?brightness(?: to)? (\d{1,3})$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("settings.brightness", {"percent": int(match.group(1))})
        match = re.match(r"search(?: the web)? for (.+)$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("web.search", {"query": match.group(1).strip()})
        match = re.match(r"(?:list files|ls)(?: in)? (.+)$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("files.list", {"path": match.group(1).strip()})
        match = re.match(r"read file (.+)$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("files.read", {"path": match.group(1).strip()})
        match = re.match(r"install package ([a-z0-9][a-z0-9+.-]*)$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("packages.install", {"name": match.group(1)})
        match = re.match(r"remove package ([a-z0-9][a-z0-9+.-]*)$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("packages.remove", {"name": match.group(1)})
        match = re.match(r"open app ([A-Za-z0-9][A-Za-z0-9._+-]{0,80})$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("apps.open", {"desktop_id": match.group(1)})
        match = re.match(r"run skill ([a-z][a-z0-9-]{1,40})(?:\s+(.*))?$", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("skills.run", {"name": match.group(1), "arg": (match.group(2) or "").strip()})
        match = re.match(r"run\s+", stripped, re.IGNORECASE)
        if match:
            return self._dispatch("shell.run", {"command": stripped[match.end():].strip()})
        return self._result(
            self.greeting()
            + " Try “disk space”, “remind me to stretch in 5 minutes”, “search for local llms”, "
            "or “run echo hello”. Download a model when you want free-form conversation."
        )

    def _llm_chat(self, text: str) -> dict:
        messages = [{"role": "system", "content": self._system_prompt()}]
        messages.extend(self._recent_transcript(12))
        for _ in range(3):
            try:
                raw = self.llm.complete(messages)
            except LLMError as exc:
                return self._result(f"{exc} Local tools still work without the model.")
            call = parse_tool_call(raw)
            if not call:
                return self._result((raw or "").strip() or "(The model returned an empty reply.)")
            decision = self.policy.evaluate(call["tool"], call["args"])
            if decision.level == "deny":
                self.audit.record(call["tool"], call["args"], "deny", "denied", decision.destructive, decision.reason)
                messages.append({"role": "assistant", "content": raw})
                messages.append({"role": "user", "content": f"Tool denied: {decision.reason}"})
                continue
            if decision.level == "ask" or decision.destructive:
                return self._hold(call["tool"], call["args"], decision, messages + [{"role": "assistant", "content": raw}])
            output = self._execute(call["tool"], call["args"], decision)
            messages.append({"role": "assistant", "content": raw})
            messages.append({"role": "user", "content": f"Tool result for {call['tool']}:\n{output}"})
        return self._result("Stopped after several tool calls.")

    def _dispatch(self, tool: str, args: dict) -> dict:
        decision = self.policy.evaluate(tool, args)
        if decision.level == "deny":
            self.audit.record(tool, args, "deny", "denied", decision.destructive, decision.reason)
            return self._result(f"Denied. {decision.reason}")
        if decision.level == "ask" or decision.destructive:
            return self._hold(tool, args, decision)
        return self._result(self._execute(tool, args, decision))

    def _hold(self, tool: str, args: dict, decision, resume: list | None = None) -> dict:
        pending = Pending(
            id=uuid.uuid4().hex[:12],
            tool=tool,
            args=args,
            destructive=decision.destructive,
            shell_features=decision.shell_features,
            summary=describe(tool, args),
            resume=resume,
        )
        self.pending = pending
        self.audit.record(tool, args, decision.level, "pending", decision.destructive, decision.reason)
        reply = f"I need confirmation before I {pending.summary}."
        if decision.destructive:
            reply += " This can make a lasting change. Type YES to allow it."
        return self._result(reply, pending=pending.public())

    def _execute(self, tool: str, args: dict, decision) -> str:
        try:
            output = self.tools.execute(tool, args)
        except ToolError as exc:
            self.audit.record(
                tool, args, decision.level, "error", decision.destructive, str(exc), self.tools.last_snapshot_id
            )
            return f"Could not complete {tool}: {exc}"
        self.audit.record(
            tool, args, decision.level, "executed", decision.destructive, snapshot=self.tools.last_snapshot_id
        )
        return output

    def _resume(self, pending: Pending, output: str) -> str:
        try:
            messages = list(pending.resume or []) + [{"role": "user", "content": f"Tool result:\n{output}"}]
            follow = self.llm.complete(messages)
        except LLMError:
            return output
        call = parse_tool_call(follow)
        if not call:
            return (follow or "").strip() or output
        decision = self.policy.evaluate(call["tool"], call["args"])
        if decision.level == "deny":
            self.audit.record(call["tool"], call["args"], "deny", "denied", decision.destructive, decision.reason)
            return f"{output}\n\nDenied. {decision.reason}"
        if decision.level == "ask" or decision.destructive:
            held = self._hold(call["tool"], call["args"], decision, messages + [{"role": "assistant", "content": follow}])
            held["reply"] = output + "\n\n" + held["reply"]
            self.pending = self.pending
            # _hold already stored the new pending and the caller returns held via confirm.
            # Signal by raising a private path: stash the held result.
            self._held_result = held
            return output
        return self._execute(call["tool"], call["args"], decision)

    def _finish(self, output: str) -> dict:
        held = getattr(self, "_held_result", None)
        if held is not None:
            self._held_result = None
            if held.get("reply"):
                self._append("assistant", held["reply"])
            return held
        self._append("assistant", output)
        return self._result(output)

    def _repetition(self, text: str) -> dict | None:
        key = " ".join(text.lower().split())
        if len(key) < 12 or len(key) > 180:
            return None
        count = self.memory.note_intent("phrase:" + key)
        if count != 3:
            return None
        try:
            draft = self.skills.draft_repeated(key)
        except SkillError:
            return None
        return {
            "count": 3,
            "phrase": key,
            "staged_skill": draft.get("name"),
            "tests_passed": bool(draft.get("tests_passed")),
            "sandbox": draft.get("sandbox"),
        }

    def _system_prompt(self) -> str:
        name = self.memory.preferences().get("assistant_name") or "Hearth"
        return (
            f"You are {name}, the local assistant in Hearth OS. You run on this computer. "
            "To use a tool, reply with one line and nothing else:\n"
            'TOOL {"tool":"name","args":{}}\n'
            "Tools: files.list, files.read, files.write, files.delete, files.move, shell.run, "
            "packages.install, packages.remove, settings.volume, settings.brightness, "
            "settings.wifi_scan, settings.wifi_connect, web.search, apps.open, apps.list, "
            "reminders.add, reminders.list, reminders.cancel, skills.propose, skills.run, "
            "snapshots.create, snapshots.rollback.\n"
            "shell.run takes {\"command\":\"...\"}. files.write takes {\"path\",\"content\"}. "
            "skills.propose takes name, description, files (filename to source), and test "
            "(Python that runs skill.py). Do not claim a tool ran until a tool result arrives. "
            "The user confirms destructive tools before they run.\n"
            "What you remember:\n"
            + self.memory.summary()
        )

    def _result(self, reply: str, pending: dict | None = None) -> dict:
        return {"reply": reply, "pending": pending, "suggestion": None, "backend": self.llm.backend()}

    def _append(self, role: str, text: str) -> None:
        entry = {"role": role, "text": text, "ts": datetime.now(timezone.utc).isoformat()}
        with self.config.transcript_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    def _recent_transcript(self, limit: int) -> list[dict]:
        if not self.config.transcript_path.is_file():
            return []
        rows = []
        for line in self.config.transcript_path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("role") in {"user", "assistant"} and isinstance(item.get("text"), str):
                rows.append({"role": item["role"], "text": item["text"]})
        return rows[-limit:]


def _version() -> str:
    from . import __version__
    return __version__
