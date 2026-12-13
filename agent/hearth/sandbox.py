# SPDX-License-Identifier: GPL-3.0
"""Run a skill test where it cannot see the rest of the system.

bubblewrap is required on the installed OS. Unit tests opt into a plain
subprocess with HEARTH_SANDBOX=basic, which is refused for real approvals
unless that variable is set on purpose.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SandboxResult:
    ok: bool
    stdout: str
    stderr: str
    mode: str


def run_skill_test(staging: Path, timeout: int = 20) -> SandboxResult:
    test_file = staging / "test_skill.py"
    if not test_file.is_file():
        return SandboxResult(False, "", "The skill has no test_skill.py.", "none")
    mode = os.environ.get("HEARTH_SANDBOX", "bwrap")
    if mode == "basic":
        return _run([sys.executable, "test_skill.py"], staging, timeout, "basic")
    if not shutil.which("bwrap"):
        return SandboxResult(
            False,
            "",
            "bubblewrap is not installed, so the skill was not executed.",
            "unavailable",
        )
    command = _bwrap_command(staging)
    if command is None:
        return SandboxResult(False, "", "bubblewrap could not see a Python interpreter.", "unavailable")
    return _run(command, staging, timeout, "bwrap")


def run_skill(staging: Path, arg: str = "", timeout: int = 20) -> SandboxResult:
    entry = "skill.py" if (staging / "skill.py").is_file() else ""
    if not entry:
        return SandboxResult(False, "", "The skill has no skill.py.", "none")
    mode = os.environ.get("HEARTH_SANDBOX", "bwrap")
    inner = [sys.executable, entry]
    if arg:
        inner.append(arg)
    if mode == "basic":
        return _run(inner, staging, timeout, "basic")
    if not shutil.which("bwrap"):
        return SandboxResult(False, "", "bubblewrap is not installed, so the skill was not executed.", "unavailable")
    command = _bwrap_command(staging, inner)
    if command is None:
        return SandboxResult(False, "", "bubblewrap could not see a Python interpreter.", "unavailable")
    return _run(command, staging, timeout, "bwrap")


def _run(command: list[str], staging: Path, timeout: int, mode: str) -> SandboxResult:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(staging),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "LANG": "C.UTF-8",
    }
    try:
        proc = subprocess.run(
            command,
            cwd=staging,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return SandboxResult(False, "", "The skill test timed out.", mode)
    except OSError as exc:
        return SandboxResult(False, "", str(exc), mode)
    return SandboxResult(proc.returncode == 0, proc.stdout[-4000:], proc.stderr[-4000:], mode)


def _bwrap_command(staging: Path, inner: list[str] | None = None) -> list[str] | None:
    bwrap = shutil.which("bwrap")
    python = sys.executable
    if not bwrap or not python:
        return None
    if inner is None:
        inner = [python, "test_skill.py"]
    else:
        inner = [python if item == sys.executable else item for item in inner]
    command = [
        bwrap,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--uid", "65534",
        "--gid", "65534",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--bind", str(staging), "/work",
        "--chdir", "/work",
        "--clearenv",
        "--setenv", "PATH", "/usr/bin:/bin",
        "--setenv", "HOME", "/work",
        "--setenv", "LANG", "C.UTF-8",
    ]
    for path in ("/usr", "/lib", "/lib64", "/bin", "/sbin"):
        if Path(path).exists():
            command.extend(["--ro-bind", path, path])
    command.extend(inner)
    return command
