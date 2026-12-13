# SPDX-License-Identifier: GPL-3.0
"""A local git repository of permission and settings changes, separate from skills."""

from __future__ import annotations

import subprocess
from pathlib import Path


class ChangeError(RuntimeError):
    pass


class ChangeLog:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def commit_file(self, relative: str, content: str, message: str) -> str:
        if Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise ChangeError("Refusing a path outside the change repository.")
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        self._ensure()
        self._git(["add", "--", relative])
        status = self._git(["status", "--porcelain", "--", relative])
        if not status.stdout.strip():
            return self.head()
        self._git(["commit", "-m", message])
        return self.head()

    def read(self, relative: str) -> str:
        path = self.root / relative
        if not path.is_file():
            return ""
        return path.read_text()

    def rollback(self) -> str:
        self._ensure()
        log = self._git(["rev-list", "--count", "HEAD"])
        if int(log.stdout.strip() or "0") < 2:
            raise ChangeError("There is no earlier change to restore.")
        self._git(["revert", "--no-edit", "HEAD"])
        return self.head()

    def head(self) -> str:
        result = self._git(["rev-parse", "HEAD"])
        return result.stdout.strip()

    def _ensure(self) -> None:
        if (self.root / ".git").is_dir():
            return
        self._git(["init", "-b", "main"])
        self._git(["config", "user.email", "hearth@localhost"])
        self._git(["config", "user.name", "Hearth"])
        readme = self.root / "README"
        readme.write_text("Local record of Hearth settings changes.\n")
        self._git(["add", "README"])
        self._git(["commit", "-m", "Start the settings history"])

    def _git(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["git", "-C", str(self.root), "-c", f"safe.directory={self.root}", *args],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise ChangeError(result.stderr.strip() or result.stdout.strip() or "git failed")
        return result
