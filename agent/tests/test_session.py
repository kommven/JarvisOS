# SPDX-License-Identifier: GPL-3.0

import os
import subprocess
from pathlib import Path

from hearth.session import (
    read_startup,
    should_set_live_password,
    sources_are_open,
    upgrade_commands,
    wifi_prompt_needed,
    write_startup,
)

ROOT = Path(__file__).resolve().parents[2]


def test_live_password_is_not_reset_after_install():
    assert should_set_live_password(False) is True
    assert should_set_live_password(True) is False


def test_open_source_sources_reject_nonfree():
    assert sources_are_open("deb http://deb.debian.org/debian trixie main\n")
    assert sources_are_open("# non-free is commented\ndeb http://deb.debian.org/debian trixie main\n")
    assert not sources_are_open("deb http://deb.debian.org/debian trixie main non-free\n")
    assert not sources_are_open("deb http://deb.debian.org/debian trixie main non-free-firmware\n")
    assert not sources_are_open("deb http://deb.debian.org/debian trixie main contrib\n")


def test_upgrade_uses_apt_and_does_not_add_components():
    commands = upgrade_commands()
    assert commands[0][:2] == ["apt-get", "update"]
    assert commands[1][:3] == ["apt-get", "upgrade", "-y"]
    flat = " ".join(" ".join(cmd) for cmd in commands)
    assert "non-free" not in flat
    assert "contrib" not in flat


def test_wifi_prompt_when_offline_with_a_radio():
    assert wifi_prompt_needed(False, ["wlan0"]) is True
    assert wifi_prompt_needed(True, ["wlan0"]) is False
    assert wifi_prompt_needed(False, []) is False


def test_startup_file_roundtrip(tmp_path):
    path = tmp_path / "startup.json"
    write_startup(path, "updating")
    data = read_startup(path)
    assert data["state"] == "updating"
    assert "Debian main" in data["message"]


def test_rufus_boot_volume_is_ntfs_and_linux_root_is_btrfs():
    readme = (ROOT / "README.md").read_text()
    assert "| File system | **NTFS** |" in readme
    installer = (ROOT / "live/config/includes.chroot/usr/sbin/hearth-install").read_text()
    assert "mkfs.btrfs" in installer
    assert "mkfs.ntfs" not in installer
    update = (ROOT / "live/config/includes.chroot/usr/sbin/hearth-update").read_text()
    assert "apt-get update" in update
    assert "apt-get upgrade" in update
    assert "non-free-firmware" not in update
    login = (ROOT / "live/config/includes.chroot/usr/sbin/hearth-on-login").read_text()
    assert "nm-connection-editor" in login
    assert "hearth-update" in login
    prepare = (ROOT / "live/config/includes.chroot/usr/sbin/hearth-prepare-login").read_text()
    assert "/etc/hearth/installed" in prepare
    assert "NetworkManager" in prepare


def test_session_cli_wifi_needed():
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "agent")
    needed = subprocess.run(
        ["python3", "-m", "hearth.session", "wifi-needed", "0", "wlan0"],
        cwd=ROOT / "agent",
        env=env,
    )
    assert needed.returncode == 0
    idle = subprocess.run(
        ["python3", "-m", "hearth.session", "wifi-needed", "1", "wlan0"],
        cwd=ROOT / "agent",
        env=env,
    )
    assert idle.returncode == 1
