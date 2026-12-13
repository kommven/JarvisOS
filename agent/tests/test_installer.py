# SPDX-License-Identifier: GPL-3.0

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "live/config/includes.chroot/usr/sbin/hearth-install"


def test_partition_names():
    script = str(INSTALLER)
    cases = {
        ("/dev/sda", "1"): "/dev/sda1",
        ("/dev/nvme0n1", "2"): "/dev/nvme0n1p2",
        ("/dev/mmcblk0", "1"): "/dev/mmcblk0p1",
        ("/dev/loop0", "3"): "/dev/loop0p3",
    }
    for (disk, index), expected in cases.items():
        result = subprocess.run(
            ["bash", script, "--partition-name", disk, index],
            check=True,
            capture_output=True,
            text=True,
        )
        assert result.stdout.strip() == expected


def test_plan_lists_three_partitions():
    result = subprocess.run(
        ["bash", str(INSTALLER), "--plan", "/dev/nvme0n1"],
        check=True,
        capture_output=True,
        text=True,
    )
    text = result.stdout
    assert "bios=/dev/nvme0n1p1" in text
    assert "efi=/dev/nvme0n1p2" in text
    assert "root=/dev/nvme0n1p3" in text
