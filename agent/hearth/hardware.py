# SPDX-License-Identifier: GPL-3.0
"""RAM and GPU detection, plus the model size that fits."""

from __future__ import annotations

import shutil
from pathlib import Path

from .util import default_runner


def detect_ram_mb(meminfo: str | None = None) -> int:
    if meminfo is None:
        try:
            meminfo = Path("/proc/meminfo").read_text()
        except OSError:
            return 0
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) // 1024
    return 0


def detect_gpu(drm_root: Path | None = None) -> dict:
    root = drm_root if drm_root is not None else Path("/sys/class/drm")
    name = "none"
    if root.is_dir():
        for card in sorted(root.glob("card[0-9]")):
            vendor = card / "device" / "vendor"
            device = card / "device" / "device"
            if vendor.is_file():
                ident = vendor.read_text().strip()
                if device.is_file():
                    ident = f"{ident}:{device.read_text().strip()}"
                name = ident or "gpu"
                break
    return {"name": name, "vram_mb": nvidia_vram_mb()}


def nvidia_vram_mb() -> int:
    if not shutil.which("nvidia-smi"):
        return 0
    result = default_runner(
        ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
        timeout=5,
    )
    if result.returncode != 0:
        return 0
    line = result.stdout.strip().splitlines()
    if not line:
        return 0
    token = line[0].strip().split()[0]
    return int(token) if token.isdigit() else 0


def recommend_model(ram_mb: int, models: list[dict], vram_mb: int = 0) -> dict | None:
    """Pick the largest pinned model whose minimum RAM is within reach.

    A discrete GPU with at least 4 GB of memory can hold a larger model, so
    that memory is counted only when system RAM is already enough to boot
    the desktop (8 GB).
    """
    effective = ram_mb
    if vram_mb >= 4096 and ram_mb >= 8000:
        effective = max(ram_mb, vram_mb + 2048)
    fitting = [model for model in models if int(model.get("ram_min_mb", 0)) <= effective]
    if not fitting:
        return None
    return max(fitting, key=lambda model: int(model["ram_min_mb"]))


def persistence_status() -> dict:
    try:
        mounts = Path("/proc/mounts").read_text()
    except OSError:
        return {"active": False, "detail": "Persistence is not visible in this environment."}
    for line in mounts.splitlines():
        if "persistence" in line:
            return {
                "active": True,
                "detail": "A persistence volume is mounted, so memory and skills can survive a reboot.",
            }
    try:
        cmdline = Path("/proc/cmdline").read_text()
    except OSError:
        cmdline = ""
    if "persistence" in cmdline:
        return {
            "active": False,
            "detail": "This boot looks for a persistence volume, and none is attached yet.",
        }
    return {"active": False, "detail": "This session is not using USB persistence."}
