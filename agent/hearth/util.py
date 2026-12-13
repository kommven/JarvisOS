# SPDX-License-Identifier: GPL-3.0
"""Small helpers shared by the agent. The runtime stays in the Python standard library."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass
class CmdResult:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[..., CmdResult]


def default_runner(argv: list[str], timeout: int = 60, cwd: str | None = None) -> CmdResult:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", "replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        return CmdResult(124, stdout, stderr or "The command timed out.")
    except FileNotFoundError as exc:
        return CmdResult(127, "", str(exc))
    return CmdResult(proc.returncode, proc.stdout, proc.stderr)


def atomic_write(path: Path, text: str, mode: int = 0o640) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return default


def write_json(path: Path, payload: Any, mode: int = 0o640) -> None:
    atomic_write(path, json.dumps(payload, indent=2, sort_keys=True) + "\n", mode=mode)


def clip(text: str, limit: int = 8000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…(truncated)"


def format_result(result: CmdResult) -> str:
    out = (result.stdout or "").strip()
    err = (result.stderr or "").strip()
    if result.returncode != 0:
        body = "\n".join(part for part in (out, err) if part)
        return clip(f"Command exited {result.returncode}.\n{body}".strip())
    return clip(out or err or "(no output)")
