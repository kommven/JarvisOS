# SPDX-License-Identifier: GPL-3.0
"""Paths and runtime settings. Tests point these at a temporary directory."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    if not raw:
        return default
    return Path(raw).expanduser()


@dataclass
class HearthConfig:
    state_dir: Path
    etc_dir: Path
    home_dir: Path
    listen_host: str = "127.0.0.1"
    listen_port: int = 7777
    llama_url: str = "http://127.0.0.1:8081"
    app_dir: Path = Path("/usr/share/applications")
    auto_download: bool = False
    package_dir: Path = PACKAGE_DIR

    @classmethod
    def from_env(cls) -> "HearthConfig":
        host = os.environ.get("HEARTH_HOST", "127.0.0.1")
        if host not in {"127.0.0.1", "localhost", "::1"} and os.environ.get("HEARTH_ALLOW_LAN") != "1":
            host = "127.0.0.1"
        port = int(os.environ.get("HEARTH_PORT", "7777"))
        auto = os.environ.get("HEARTH_AUTO_DOWNLOAD", "1") == "1"
        return cls(
            state_dir=_env_path("HEARTH_STATE_DIR", Path("/var/lib/hearth")),
            etc_dir=_env_path("HEARTH_ETC_DIR", Path("/etc/hearth")),
            home_dir=_env_path("HEARTH_HOME", Path("/home/hearth")),
            listen_host=host,
            listen_port=port,
            llama_url=os.environ.get("HEARTH_LLAMA_URL", "http://127.0.0.1:8081"),
            app_dir=_env_path("HEARTH_APP_DIR", Path("/usr/share/applications")),
            auto_download=auto,
        )

    def ensure_dirs(self) -> None:
        for path in (
            self.state_dir,
            self.skills_dir,
            self.staging_dir,
            self.snapshots_dir,
            self.models_dir,
            self.changes_dir,
            self.etc_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.secrets_dir, 0o700)
        except OSError:
            pass

    @property
    def memory_path(self) -> Path:
        return self.state_dir / "memory.json"

    @property
    def audit_path(self) -> Path:
        return self.state_dir / "audit.log"

    @property
    def reminders_path(self) -> Path:
        return self.state_dir / "reminders.json"

    @property
    def permissions_override(self) -> Path:
        return self.state_dir / "permissions.json"

    @property
    def secrets_dir(self) -> Path:
        return self.state_dir / "secrets"

    @property
    def models_dir(self) -> Path:
        return self.state_dir / "models"

    @property
    def skills_dir(self) -> Path:
        return self.state_dir / "skills"

    @property
    def staging_dir(self) -> Path:
        return self.state_dir / "staging"

    @property
    def snapshots_dir(self) -> Path:
        return self.state_dir / "snapshots"

    @property
    def changes_dir(self) -> Path:
        return self.state_dir / "changes"

    @property
    def token_path(self) -> Path:
        return self.state_dir / "web.token"

    @property
    def download_status_path(self) -> Path:
        return self.state_dir / "download.json"

    @property
    def settings_path(self) -> Path:
        return self.state_dir / "settings.json"

    @property
    def transcript_path(self) -> Path:
        return self.state_dir / "transcript.jsonl"

    @property
    def cloud_key_path(self) -> Path:
        return self.secrets_dir / "cloud.key"
