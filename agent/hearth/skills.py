# SPDX-License-Identifier: GPL-3.0
"""Skills are small programs the assistant may draft. They are tested, then
committed to a local git repository only after the user approves them.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

from .config import HearthConfig
from .sandbox import SandboxResult, run_skill, run_skill_test

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
ALLOWED_SUFFIXES = {".py", ".sh", ".md", ".txt", ".json"}
MAX_FILE_BYTES = 64 * 1024


class SkillError(RuntimeError):
    pass


SKILL_TEMPLATE = '''\
"""Skill drafted because this request was repeated.

Request: {phrase}
Edit this file if you want the skill to do more, then approve it.
"""
print("hearth-skill-ok")
print({phrase!r})
'''

TEST_TEMPLATE = '''\
import subprocess
import sys

result = subprocess.run([sys.executable, "skill.py"], capture_output=True, text=True)
if result.returncode != 0:
    raise SystemExit(result.stderr)
if "hearth-skill-ok" not in result.stdout:
    raise SystemExit("missing marker")
'''


class SkillStore:
    def __init__(self, config: HearthConfig):
        self.config = config
        self.config.skills_dir.mkdir(parents=True, exist_ok=True)
        self.config.staging_dir.mkdir(parents=True, exist_ok=True)

    def propose(
        self,
        name: str,
        description: str,
        files: dict,
        test: str,
        system: bool = False,
    ) -> dict:
        self._validate(name, files, test)
        staging = self.config.staging_dir / name
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        for relative, content in files.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        (staging / "test_skill.py").write_text(test)
        for path in staging.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)
        staging.chmod(0o755)
        manifest = {
            "name": name,
            "description": description.strip()[:400],
            "entrypoint": "skill.py",
            "system": bool(system),
            "version": 1,
        }
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        result = run_skill_test(staging)
        (staging / "last-test.json").write_text(json.dumps(result.__dict__, indent=2) + "\n")
        return self._public(name, staging, result, staged=True)

    def draft_repeated(self, phrase: str) -> dict:
        slug = "repeat-" + hashlib.sha256(phrase.encode()).hexdigest()[:8]
        if (self.config.skills_dir / slug).is_dir() or (self.config.staging_dir / slug).is_dir():
            return {"name": slug, "tests_passed": True, "already": True}
        return self.propose(
            slug,
            f"Drafted from a repeated request: {phrase[:160]}",
            {"skill.py": SKILL_TEMPLATE.format(phrase=phrase[:180])},
            TEST_TEMPLATE,
            system=False,
        )

    def approve(self, name: str, snapshot_id: str | None = None) -> dict:
        self._check_name(name)
        staging = self.config.staging_dir / name
        if not staging.is_dir():
            raise SkillError("There is no staged skill with that name.")
        result = run_skill_test(staging)
        if not result.ok:
            raise SkillError(result.stderr.strip() or "The skill test failed.")
        manifest = json.loads((staging / "manifest.json").read_text())
        self._ensure_repo()
        dest = self.config.skills_dir / name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(staging, dest)
        self._git(["add", "--", name])
        message = f"Approve skill {name}"
        if snapshot_id:
            message += f"\n\nSnapshot: {snapshot_id}"
        self._git(["commit", "-m", message])
        shutil.rmtree(staging)
        return {
            "name": name,
            "commit": self._head(),
            "snapshot": snapshot_id,
            "sandbox": result.mode,
            "system": bool(manifest.get("system")),
        }

    def reject(self, name: str) -> None:
        self._check_name(name)
        staging = self.config.staging_dir / name
        if staging.exists():
            shutil.rmtree(staging)

    def rollback(self) -> str:
        self._ensure_repo()
        count = self._git(["rev-list", "--count", "HEAD"]).stdout.strip()
        if int(count or "0") < 2:
            raise SkillError("There is no earlier skill commit to restore.")
        self._git(["revert", "--no-edit", "HEAD"])
        return self._head()

    def run(self, name: str, arg: str = "") -> SandboxResult:
        self._check_name(name)
        skill_dir = self.config.skills_dir / name
        if not skill_dir.is_dir():
            raise SkillError("That skill is not approved.")
        return run_skill(skill_dir, arg=arg)

    def manifest(self, name: str) -> dict:
        path = self.config.staging_dir / name / "manifest.json"
        if not path.is_file():
            path = self.config.skills_dir / name / "manifest.json"
        if not path.is_file():
            return {}
        return json.loads(path.read_text())

    def view(self) -> dict:
        return {"approved": self._collect(self.config.skills_dir, include_files=False), "staged": self._collect(self.config.staging_dir, include_files=True)}

    def _collect(self, root: Path, include_files: bool) -> list[dict]:
        items = []
        if not root.is_dir():
            return items
        for path in sorted(root.iterdir()):
            if not path.is_dir() or path.name.startswith("."):
                continue
            manifest_path = path / "manifest.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text())
            except json.JSONDecodeError:
                continue
            entry = {
                "name": path.name,
                "description": manifest.get("description", ""),
                "system": bool(manifest.get("system")),
            }
            test_path = path / "last-test.json"
            if test_path.is_file():
                try:
                    entry["test"] = json.loads(test_path.read_text())
                except json.JSONDecodeError:
                    entry["test"] = None
            if include_files:
                files = {}
                for file in sorted(path.rglob("*")):
                    if file.is_file() and file.suffix in ALLOWED_SUFFIXES and file.name != "last-test.json":
                        files[str(file.relative_to(path))] = file.read_text(errors="replace")[:4000]
                entry["files"] = files
            items.append(entry)
        return items

    def _public(self, name: str, staging: Path, result: SandboxResult, staged: bool) -> dict:
        return {
            "name": name,
            "staged": staged,
            "tests_passed": result.ok,
            "sandbox": result.mode,
            "stdout": result.stdout[-1000:],
            "stderr": result.stderr[-1000:],
            "description": self.manifest(name).get("description", ""),
        }

    def _validate(self, name: str, files: dict, test: str) -> None:
        self._check_name(name)
        if not isinstance(files, dict) or "skill.py" not in files:
            raise SkillError("A skill needs a skill.py file.")
        if len(files) > 20:
            raise SkillError("A skill can contain at most 20 files.")
        if not isinstance(test, str) or "skill.py" not in test:
            raise SkillError("The test must run skill.py.")
        if len(test.encode()) > MAX_FILE_BYTES:
            raise SkillError("The test is too large.")
        for relative, content in files.items():
            path = Path(relative)
            if path.is_absolute() or ".." in path.parts or path.suffix not in ALLOWED_SUFFIXES:
                raise SkillError(f"Refusing file {relative}.")
            if not isinstance(content, str) or len(content.encode()) > MAX_FILE_BYTES:
                raise SkillError(f"{relative} is too large.")

    def _check_name(self, name: str) -> None:
        if not NAME_RE.fullmatch(name or ""):
            raise SkillError("Skill names use lowercase letters, numbers, and hyphens.")

    def _ensure_repo(self) -> None:
        if (self.config.skills_dir / ".git").is_dir():
            return
        self._git(["init", "-b", "main"])
        self._git(["config", "user.email", "hearth@localhost"])
        self._git(["config", "user.name", "Hearth"])
        readme = self.config.skills_dir / "README"
        readme.write_text("Approved Hearth skills. Each commit is a skill the user accepted.\n")
        self._git(["add", "README"])
        self._git(["commit", "-m", "Start the skills repository"])

    def _head(self) -> str:
        return self._git(["rev-parse", "HEAD"]).stdout.strip()

    def _git(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        root = self.config.skills_dir
        result = subprocess.run(
            ["git", "-C", str(root), "-c", f"safe.directory={root}", *args],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise SkillError(result.stderr.strip() or result.stdout.strip() or "git failed")
        return result
