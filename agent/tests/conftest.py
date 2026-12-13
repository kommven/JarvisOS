# SPDX-License-Identifier: GPL-3.0

import pytest

from hearth.config import HearthConfig
from hearth.service import HearthAgent


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("HEARTH_SANDBOX", "basic")
    config = HearthConfig(
        state_dir=tmp_path / "state",
        etc_dir=tmp_path / "etc",
        home_dir=tmp_path / "home",
        app_dir=tmp_path / "apps",
        auto_download=False,
        listen_port=0,
    )
    config.home_dir.mkdir()
    config.app_dir.mkdir()
    return HearthAgent(config, fstype_probe=lambda: "ext4")
