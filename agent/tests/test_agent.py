# SPDX-License-Identifier: GPL-3.0

import json
from datetime import datetime, timedelta, timezone

import pytest

from hearth.util import CmdResult


def test_hello_answers_without_a_model(agent):
    result = agent.chat("hello")
    assert "Hearth" in result["reply"]
    assert "Cloud models are off" in result["reply"]
    assert result["backend"] == "builtin"
    assert result["pending"] is None


def test_echo_runs_without_confirmation(agent):
    result = agent.chat("run echo hi")
    assert result["reply"].strip() == "hi"
    assert result["pending"] is None


def test_shell_syntax_waits_for_confirmation(agent):
    calls = []

    def runner(argv, timeout=60, cwd=None):
        calls.append(argv)
        return CmdResult(0, "ran", "")

    agent.tools.runner = runner
    result = agent.chat("run echo hi; true")
    assert result["pending"]["shell_features"] is True
    assert calls == []
    done = agent.confirm(result["pending"]["id"], True)
    assert calls[0][:2] == ["bash", "-lc"]
    assert "ran" in done["reply"]


def test_root_wipe_has_no_confirmation_path(agent):
    result = agent.chat("run rm -rf /")
    assert result["pending"] is None
    assert "Denied" in result["reply"]


def test_delete_requires_yes(agent):
    target = agent.config.home_dir / "note.txt"
    target.write_text("keep")
    replies = [
        'TOOL {"tool":"files.delete","args":{"path":"%s"}}' % target,
        "Deleted it.",
    ]

    def override(messages):
        return replies.pop(0) if replies else "Done."

    agent.llm.override = override
    result = agent.chat("please delete that note")
    assert result["pending"]["destructive"] is True
    assert target.exists()
    with pytest.raises(ValueError):
        agent.confirm(result["pending"]["id"], True, phrase="no")
    assert target.exists()
    done = agent.confirm(result["pending"]["id"], True, phrase="YES")
    assert not target.exists()
    assert done["reply"]


def test_wifi_password_is_redacted(agent):
    agent.llm.override = lambda messages: (
        'TOOL {"tool":"settings.wifi_connect","args":{"ssid":"cafe","password":"secret-pass"}}'
    )
    result = agent.chat("join the cafe network")
    assert result["pending"]
    blob = json.dumps(agent.audit.recent(5))
    assert "secret-pass" not in blob
    assert "***" in blob


def test_repeated_request_stages_a_tested_skill(agent):
    phrase = "please remember the kettle"
    first = agent.chat(phrase)
    second = agent.chat(phrase)
    third = agent.chat(phrase)
    assert first["suggestion"] is None
    assert second["suggestion"] is None
    assert third["suggestion"]["count"] == 3
    assert third["suggestion"]["tests_passed"] is True
    name = third["suggestion"]["staged_skill"]
    approved = agent.approve_skill(name)
    assert approved["commit"]
    rolled = agent.rollback_skill("YES")
    assert rolled["commit"] != approved["commit"]


def test_failed_skill_cannot_be_approved(agent):
    agent.skills.propose(
        "broken-skill",
        "This test fails on purpose.",
        {"skill.py": "print('nope')\n"},
        "import subprocess, sys\nsubprocess.run([sys.executable, 'skill.py'], check=True)\nraise SystemExit('fail')\n",
    )
    with pytest.raises(ValueError):
        agent.approve_skill("broken-skill")


def test_skill_does_not_run_without_a_sandbox(tmp_path, monkeypatch):
    monkeypatch.delenv("HEARTH_SANDBOX", raising=False)
    monkeypatch.setattr("hearth.sandbox.shutil.which", lambda name: None)
    from hearth.config import HearthConfig
    from hearth.service import HearthAgent

    config = HearthConfig(
        state_dir=tmp_path / "state",
        etc_dir=tmp_path / "etc",
        home_dir=tmp_path / "home",
        auto_download=False,
    )
    config.home_dir.mkdir()
    assistant = HearthAgent(config, fstype_probe=lambda: "ext4")
    result = assistant.skills.propose(
        "unsafe-skill",
        "Should not execute.",
        {"skill.py": "print('should-not-run')\n"},
        "raise SystemExit('skill.py was not executed')\n",
    )
    assert result["tests_passed"] is False
    assert result["sandbox"] == "unavailable"


def test_system_skill_takes_a_snapshot(agent):
    agent.skills.propose(
        "system-note",
        "A system skill.",
        {"skill.py": "print('hearth-skill-ok')\n"},
        "import subprocess, sys\n"
        "result = subprocess.run([sys.executable, 'skill.py'], capture_output=True, text=True)\n"
        "assert 'hearth-skill-ok' in result.stdout\n",
        system=True,
    )
    approved = agent.approve_skill("system-note")
    assert approved["system"] is True
    assert approved["snapshot"]


def test_snapshot_restores_memory(agent):
    agent.memory.add_fact("likes tea")
    snap = agent.create_snapshot("before coffee")
    agent.memory.add_fact("likes coffee")
    agent.rollback_snapshot(snap["id"], "YES")
    texts = [fact["text"] for fact in agent.memory.load()["facts"]]
    assert texts == ["likes tea"]


def test_snapshot_rollback_requires_yes(agent):
    snap = agent.create_snapshot("marker")
    with pytest.raises(ValueError):
        agent.rollback_snapshot(snap["id"], "no")


def test_reminders_fire_when_due(agent):
    moment = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    agent.clock = lambda: moment
    agent.tools.clock = agent.clock
    result = agent.chat("remind me to stretch in 5 minutes")
    assert "Reminder" in result["reply"]
    assert agent.poll_reminders() == []
    agent.clock = lambda: moment + timedelta(minutes=5)
    agent.tools.clock = agent.clock
    fired = agent.poll_reminders()
    assert fired[0]["text"] == "stretch"


def test_package_name_and_snapshot(agent):
    calls = []

    def runner(argv, timeout=60, cwd=None):
        calls.append(argv)
        return CmdResult(0, "installed", "")

    agent.tools.runner = runner
    steps = [
        'TOOL {"tool":"packages.install","args":{"name":"curl"}}',
        "Installed curl.",
        'TOOL {"tool":"packages.install","args":{"name":"curl;rm"}}',
        "That package name is not allowed.",
    ]
    agent.llm.override = lambda messages: steps.pop(0)
    result = agent.chat("install curl please")
    assert result["pending"]
    done = agent.confirm(result["pending"]["id"], True)
    assert ["apt-get", "install", "-y", "--", "curl"] in calls
    assert done["reply"] == "Installed curl."
    assert done["pending"] is None
    assert any(entry.get("snapshot") for entry in agent.audit.recent(10))
    assert agent.snapshots.list()

    denied = agent.chat("again please install")
    assert "not allowed" in denied["reply"].lower()
    assert any(entry.get("outcome") == "denied" for entry in agent.audit.recent(10))


def test_search_uses_the_fetcher_and_can_be_denied(agent):
    def fetcher(url):
        assert "duckduckgo" in url
        return json.dumps({"AbstractText": "A local model runs here.", "AbstractURL": "https://example.invalid"})

    agent.tools.fetcher = fetcher
    result = agent.chat("search for local models")
    assert "local model" in result["reply"]
    assert "DuckDuckGo" in result["reply"]
    agent.update_permissions({"web.search": "deny"})
    denied = agent.chat("search for something else")
    assert "Denied" in denied["reply"]


def test_cloud_is_off_until_a_key_is_saved(agent):
    view = agent.settings_view()
    assert view["cloud_enabled"] is False
    assert view["backend"] == "local"
    assert agent.llm.backend() == "builtin"
    with pytest.raises(ValueError):
        agent.update_settings({"backend": "cloud", "cloud_enabled": True, "cloud_base_url": "https://example.invalid/v1", "cloud_model": "demo"})

    seen = {}

    def transport(url, payload, headers):
        seen["url"] = url
        seen["auth"] = headers.get("Authorization", "")
        return {"choices": [{"message": {"content": "from the cloud"}}]}

    agent.llm.transport = transport
    agent.update_settings({
        "backend": "cloud",
        "cloud_enabled": True,
        "cloud_base_url": "https://example.invalid/v1",
        "cloud_model": "demo",
        "cloud_key": "super-secret",
    })
    assert agent.llm.backend() == "cloud"
    result = agent.chat("tell me something useful")
    assert result["reply"] == "from the cloud"
    assert seen["auth"] == "Bearer super-secret"
    assert seen["url"].startswith("https://example.invalid/")
    audit_text = agent.config.audit_path.read_text() if agent.config.audit_path.is_file() else ""
    visible = agent.config.settings_path.read_text() + audit_text + json.dumps(agent.settings_view())
    assert "super-secret" not in visible
    assert agent.config.cloud_key_path.read_text().strip() == "super-secret"


def test_settings_rollback(agent):
    agent.update_settings({"voice_enabled": True})
    agent.update_settings({"voice_enabled": False})
    agent.rollback_changes("YES")
    assert agent.llm.settings()["voice_enabled"] is True


def test_open_app_rejects_shell_syntax(agent):
    result = agent.chat("open app foo;rm")
    assert result["pending"] is None
    assert "Opened" not in result["reply"]
    desktop = agent.config.app_dir / "editor.desktop"
    desktop.write_text("[Desktop Entry]\nName=Editor\nType=Application\n")
    calls = []

    def runner(argv, timeout=60, cwd=None):
        calls.append(argv)
        return CmdResult(0, "", "")

    agent.tools.runner = runner
    opened = agent.chat("open app editor")
    assert calls == [["gtk-launch", "editor"]]
    assert "Opened editor" in opened["reply"]
