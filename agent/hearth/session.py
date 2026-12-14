# SPDX-License-Identifier: GPL-3.0
"""What happens when someone logs in: Wi-Fi if needed, then a Debian main upgrade."""

from __future__ import annotations

import json
from pathlib import Path

NONFREE_MARKERS = ("non-free", "non-free-firmware", "contrib")


def should_set_live_password(installed: bool) -> bool:
    """The public live password is only for the USB session."""
    return not installed


def sources_are_open(sources_text: str) -> bool:
    """True when apt sources stay on Debian main and do not enable non-free."""
    for line in sources_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        for marker in NONFREE_MARKERS:
            if marker in fields:
                return False
    return True


def upgrade_commands() -> list[list[str]]:
    """Refresh and upgrade from the archives already configured. No new components."""
    return [
        ["apt-get", "update"],
        [
            "apt-get", "upgrade", "-y",
            "-o", "Dpkg::Options::=--force-confdef",
            "-o", "Dpkg::Options::=--force-confold",
        ],
    ]


def wifi_prompt_needed(has_default_route: bool, wifi_devices: list[str]) -> bool:
    return (not has_default_route) and bool(wifi_devices)


def startup_message(state: str) -> str:
    messages = {
        "wifi": "Wi-Fi is not connected. Join a network, then the open-source update will run.",
        "updating": "Updating from Debian main, the latest open-source packages.",
        "ready": "Open-source update finished.",
        "offline": "No network yet. Wi-Fi can be connected from the panel. The update waits for a route.",
        "idle": "Waiting for login startup.",
    }
    return messages.get(state, state)


def write_startup(path: Path, state: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state": state, "message": startup_message(state)}, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else ""
    if command == "sources-open":
        text = args[1] if len(args) > 1 else sys.stdin.read()
        return 0 if sources_are_open(text) else 1
    if command == "wifi-needed":
        has_route = len(args) > 1 and args[1] == "1"
        devices = [item for item in (args[2].split(",") if len(args) > 2 else []) if item]
        return 0 if wifi_prompt_needed(has_route, devices) else 1
    if command == "mark":
        state = args[1] if len(args) > 1 else "idle"
        write_startup(Path("/var/lib/hearth/startup.json"), state)
        return 0
    print("usage: python3 -m hearth.session sources-open|wifi-needed|mark", file=sys.stderr)
    return 2


def read_startup(path: Path) -> dict:
    if not path.is_file():
        return {"state": "idle", "message": startup_message("idle")}
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError:
        return {"state": "idle", "message": startup_message("idle")}
    if not isinstance(data, dict):
        return {"state": "idle", "message": startup_message("idle")}
    state = str(data.get("state") or "idle")
    data["state"] = state
    data["message"] = str(data.get("message") or startup_message(state))
    return data


if __name__ == "__main__":
    raise SystemExit(main())
