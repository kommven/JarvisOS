# SPDX-License-Identifier: GPL-3.0
"""System snapshots. btrfs/snapper when the root filesystem supports it, otherwise a tar archive."""

from __future__ import annotations

import tarfile
from datetime import datetime, timezone
from pathlib import Path

from .config import HearthConfig
from .util import CmdResult, Runner, default_runner, read_json, write_json


class SnapshotError(RuntimeError):
    pass


def _safe_extract(archive: tarfile.TarFile, dest: Path) -> None:
    for member in archive.getmembers():
        if member.name.startswith("/") or ".." in Path(member.name).parts:
            raise SnapshotError(f"Unsafe path in snapshot: {member.name}")
        if member.issym() or member.islnk():
            raise SnapshotError(f"Refusing a link in snapshot: {member.name}")
    if hasattr(tarfile, "data_filter"):
        archive.extractall(dest, filter="data")
    else:
        archive.extractall(dest)


class Snapshots:
    def __init__(self, config: HearthConfig, runner: Runner | None = None, fstype_probe=None):
        self.config = config
        self.runner = runner or default_runner
        self.fstype_probe = fstype_probe or _default_fstype

    def create(self, reason: str) -> dict:
        reason = " ".join(reason.split())[:120] or "manual"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        ident = f"{stamp}"
        if self.fstype_probe() == "btrfs":
            snap = self._snapper(ident, reason)
            if snap is not None:
                return snap
        return self._tar(ident, reason)

    def list(self) -> list[dict]:
        index = self.config.snapshots_dir / "index.json"
        items = read_json(index, [])
        return items if isinstance(items, list) else []

    def rollback(self, snapshot_id: str) -> dict:
        meta = next((item for item in self.list() if item.get("id") == snapshot_id), None)
        if meta is None:
            raise SnapshotError("That snapshot does not exist.")
        if meta.get("kind") == "snapper":
            number = str(meta.get("number", ""))
            if not number.isdigit():
                raise SnapshotError("The snapper snapshot number is missing.")
            result = self.runner(
                ["snapper", "-c", "root", "undochange", f"{number}..0"],
                timeout=300,
            )
            if result.returncode != 0:
                raise SnapshotError(result.stderr.strip() or "snapper undochange failed.")
            return {"id": snapshot_id, "kind": "snapper", "restored": True}
        archive_path = Path(meta["path"])
        if not archive_path.is_file():
            raise SnapshotError("The snapshot archive is missing.")
        staging = self.config.snapshots_dir / "restore"
        if staging.exists():
            import shutil
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        with tarfile.open(archive_path, "r:gz") as archive:
            _safe_extract(archive, staging)
        restored = []
        mapping = {
            "state/memory.json": self.config.memory_path,
            "state/permissions.json": self.config.permissions_override,
            "state/settings.json": self.config.settings_path,
            "state/reminders.json": self.config.reminders_path,
        }
        for relative, target in mapping.items():
            source = staging / relative
            if source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())
                restored.append(str(target))
        skill_src = staging / "state" / "skills"
        if skill_src.is_dir():
            import shutil
            dest = self.config.skills_dir
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(skill_src, dest)
            restored.append(str(dest))
        return {"id": snapshot_id, "kind": "tar", "restored": restored}

    def _record(self, meta: dict) -> dict:
        items = self.list()
        items.append(meta)
        write_json(self.config.snapshots_dir / "index.json", items)
        return meta

    def _snapper(self, ident: str, reason: str) -> dict | None:
        result = self.runner(
            [
                "snapper", "-c", "root", "create",
                "--print-number",
                "--description", reason,
                "--cleanup-algorithm", "number",
            ],
            timeout=120,
        )
        if result.returncode != 0:
            return None
        number = result.stdout.strip().splitlines()[-1].strip() if result.stdout.strip() else ""
        if not number.isdigit():
            return None
        return self._record(
            {
                "id": ident,
                "kind": "snapper",
                "number": int(number),
                "reason": reason,
                "created": datetime.now(timezone.utc).isoformat(),
            }
        )

    def _tar(self, ident: str, reason: str) -> dict:
        archive_path = self.config.snapshots_dir / f"{ident}.tar.gz"
        with tarfile.open(archive_path, "w:gz") as archive:
            for relative, source in (
                ("state/memory.json", self.config.memory_path),
                ("state/permissions.json", self.config.permissions_override),
                ("state/settings.json", self.config.settings_path),
                ("state/reminders.json", self.config.reminders_path),
            ):
                if source.is_file():
                    archive.add(source, arcname=relative)
            if self.config.skills_dir.is_dir():
                archive.add(
                    self.config.skills_dir,
                    arcname="state/skills",
                    filter=_skip_heavy,
                )
            if self.config.etc_dir.is_dir():
                archive.add(self.config.etc_dir, arcname="etc/hearth", filter=_skip_heavy)
        return self._record(
            {
                "id": ident,
                "kind": "tar",
                "path": str(archive_path),
                "reason": reason,
                "created": datetime.now(timezone.utc).isoformat(),
            }
        )


def _skip_heavy(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
    if member.name.endswith(".gguf"):
        return None
    return member


def _default_fstype() -> str:
    result: CmdResult = default_runner(["findmnt", "-n", "-o", "FSTYPE", "/"], timeout=5)
    if result.returncode != 0:
        return ""
    return result.stdout.strip().splitlines()[0].strip() if result.stdout.strip() else ""
