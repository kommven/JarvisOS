# SPDX-License-Identifier: GPL-3.0
"""Allow, ask, and deny decisions for every tool the assistant can run."""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from .config import HearthConfig

SAFE_COMMANDS = {
    "ls", "cat", "df", "du", "free", "uptime", "uname", "date", "whoami",
    "pwd", "id", "ps", "ss", "ip", "findmnt", "lsblk", "lspci", "lsusb",
    "hostname", "true", "echo", "printf", "wc", "head", "tail", "stat",
    "blkid", "timedatectl", "hostnamectl",
}

ALWAYS_DESTRUCTIVE = {"files.delete", "packages.remove", "snapshots.rollback"}

ROOT_WIPE = re.compile(r"\brm\s+(-[a-zA-Z]*[rR][a-zA-Z]*\s+)+(/|/\*)(\s|$)")
FORK_BOMB = re.compile(r":\(\)\s*\{\s*:\s*\|")
DESTRUCTIVE_RE = re.compile(
    r"\b(rm|mkfs|mkfs\.[a-z0-9]+|dd|wipefs|shred|fdisk|parted|cfdisk|sgdisk|"
    r"userdel|deluser|groupdel|shutdown|reboot|poweroff|halt|mkswap|hearth-install)\b"
    r"|apt(-get)?\s+(remove|purge|autoremove)"
    r"|aptitude\s+(remove|purge)"
    r"|systemctl\s+(disable|mask)\b"
    r"|chmod\s+-R\s+777\b"
    r"|>\s*/(etc|boot|usr|var|bin|sbin)/"
    r"|\|\s*(ba)?sh\b"
    r"|\b(curl|wget)\b[^\n]*\|\s*(ba)?sh",
    re.IGNORECASE,
)
PACKAGE_NAME = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")
SHELL_META = set("|;&><$`\n()\\")


class PathError(ValueError):
    pass


@dataclass(frozen=True)
class Decision:
    level: str
    destructive: bool
    reason: str
    shell_features: bool = False

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "destructive": self.destructive,
            "reason": self.reason,
            "shell_features": self.shell_features,
        }


def has_shell_features(command: str) -> bool:
    return any(ch in command for ch in SHELL_META)


def strip_sudo(argv: list[str]) -> list[str]:
    if argv and Path(argv[0]).name == "sudo":
        rest = argv[1:]
        if rest and not rest[0].startswith("-"):
            return rest
    return argv


def resolve_path(raw: str, home: Path) -> Path:
    if raw is None or str(raw).strip() == "":
        raise PathError("A path is required.")
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        path = home / path
    return path.resolve(strict=False)


def _under(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def load_rules(config: HearthConfig) -> dict[str, str]:
    defaults = json.loads((config.package_dir / "data" / "permissions.json").read_text())
    rules = dict(defaults.get("tools", {}))
    for path in (config.etc_dir / "permissions.json", config.permissions_override):
        if not path.is_file():
            continue
        try:
            overlay = json.loads(path.read_text())
        except json.JSONDecodeError:
            continue
        for name, level in overlay.get("tools", {}).items():
            if level in {"allow", "ask", "deny"} and name in rules:
                rules[name] = level
    return rules


def classify_shell(command: str, config: HearthConfig) -> Decision:
    text = command.strip()
    if not text:
        return Decision("deny", False, "The command is empty.")
    audit = str(config.audit_path)
    token = str(config.token_path)
    if audit and audit in text:
        return Decision("deny", True, "The audit log cannot be changed from the shell.")
    if token and token in text:
        return Decision("deny", True, "The local UI token cannot be changed from the shell.")
    if "sysrq-trigger" in text or FORK_BOMB.search(text):
        return Decision("deny", True, "This command is blocked because it would destroy the system.")
    if ROOT_WIPE.search(text):
        return Decision("deny", True, "Refusing to erase the root filesystem.")

    features = has_shell_features(text)
    destructive = bool(DESTRUCTIVE_RE.search(text))
    rules = load_rules(config)

    if not features:
        try:
            argv = shlex.split(text)
        except ValueError:
            return _policy(rules, "shell.run", True, "The command could not be parsed.", True)
        argv = strip_sudo(argv)
        if not argv:
            return Decision("deny", False, "The command is empty.")
        if _argv_root_wipe(argv):
            return Decision("deny", True, "Refusing to erase the root filesystem.")
        name = Path(argv[0]).name
        if name in SAFE_COMMANDS and not destructive:
            return _policy(rules, "shell.run_safe", False, "Read-only system command.", False)
        if name == "rm":
            destructive = True
        return _policy(rules, "shell.run", destructive, "Shell command.", False)

    if re.search(r"\brm\b", text) and re.search(r"-[a-zA-Z]*[rR]", text) and re.search(r"(^|\s)/(\*?)(\s|$)", text):
        return Decision("deny", True, "Refusing to erase the root filesystem.", True)
    return _policy(rules, "shell.run", destructive, "Shell command with shell syntax.", True)


def _argv_root_wipe(argv: list[str]) -> bool:
    if Path(argv[0]).name != "rm":
        return False
    flags: list[str] = []
    paths: list[str] = []
    for arg in argv[1:]:
        if arg.startswith("-") and arg != "-":
            flags.append(arg)
        else:
            paths.append(arg)
    recursive = any(("r" in flag or "R" in flag or flag == "--recursive") for flag in flags)
    no_preserve = "--no-preserve-root" in flags
    for path in paths:
        if path in {"/", "/*"} and (recursive or no_preserve or path == "/"):
            return True
    return False


def _policy(rules: dict[str, str], tool: str, destructive: bool, reason: str, features: bool) -> Decision:
    level = rules.get(tool, "ask")
    if level not in {"allow", "ask", "deny"}:
        level = "ask"
    if features and level == "allow":
        level = "ask"
        reason = f"{reason} Shell syntax needs confirmation."
    if destructive and level == "allow":
        level = "ask"
        reason = f"{reason} Destructive actions always ask first."
    return Decision(level, destructive, reason.strip(), features)


class Policy:
    def __init__(self, config: HearthConfig):
        self.config = config

    def rules(self) -> dict[str, str]:
        return load_rules(self.config)

    def evaluate(self, tool: str, args: dict) -> Decision:
        rules = self.rules()
        if tool == "shell.run":
            return classify_shell(str(args.get("command", "")), self.config)
        if tool not in rules:
            return Decision("deny", False, f"Unknown tool {tool}.")
        if tool.startswith("files."):
            return self._files(tool, args, rules)
        if tool == "packages.remove":
            return _policy(rules, tool, True, "Remove a package.", False)
        if tool == "packages.install":
            name = str(args.get("name", ""))
            if not PACKAGE_NAME.fullmatch(name):
                return Decision("deny", False, "That package name is not allowed.")
            return _policy(rules, tool, False, "Install a package.", False)
        if tool == "snapshots.rollback":
            return _policy(rules, tool, True, "Roll back a snapshot.", False)
        if tool == "settings.wifi_connect":
            return _policy(rules, tool, False, "Connect to a Wi-Fi network.", False)
        destructive = tool in ALWAYS_DESTRUCTIVE
        return _policy(rules, tool, destructive, tool, False)

    def _files(self, tool: str, args: dict, rules: dict[str, str]) -> Decision:
        raw_paths = [args.get("path"), args.get("src"), args.get("dest")]
        paths: list[Path] = []
        for raw in raw_paths:
            if raw is None or str(raw).strip() == "":
                continue
            try:
                paths.append(resolve_path(str(raw), self.config.home_dir))
            except PathError as exc:
                return Decision("deny", False, str(exc))
        if not paths:
            return Decision("deny", False, "A path is required.")
        for path in paths:
            if self._is_secret(path):
                return Decision("deny", True, "That file is private.")
        if tool in {"files.read", "files.list"}:
            return _policy(rules, tool, False, "Read a file.", False)
        for path in paths:
            if self._blocked_write(path):
                return Decision("deny", True, "That location cannot be changed.")
        outside_home = any(not _under(path, self.config.home_dir.resolve()) for path in paths)
        destructive = tool == "files.delete" or outside_home or bool(args.get("recursive"))
        return _policy(rules, tool, destructive, "Change a file.", False)

    def _is_secret(self, path: Path) -> bool:
        secrets = self.config.secrets_dir.resolve()
        if path == secrets or _under(path, secrets):
            return True
        if path == self.config.token_path.resolve():
            return True
        return False

    def _blocked_write(self, path: Path) -> bool:
        blocked = [Path("/proc"), Path("/sys"), Path("/dev"), Path("/boot")]
        if any(path == root or _under(path, root) for root in blocked):
            return True
        if path == self.config.audit_path.resolve():
            return True
        if path == self.config.token_path.resolve():
            return True
        git_dir = (self.config.skills_dir / ".git").resolve()
        if path == git_dir or _under(path, git_dir):
            return True
        return self._is_secret(path)
