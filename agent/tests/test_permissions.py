# SPDX-License-Identifier: GPL-3.0

from hearth.permissions import classify_shell


def test_safe_command_is_allowed(agent):
    decision = classify_shell("echo hi", agent.config)
    assert decision.level == "allow"
    assert decision.destructive is False
    assert decision.shell_features is False


def test_unknown_command_asks(agent):
    decision = classify_shell("apt-get update", agent.config)
    assert decision.level == "ask"
    assert decision.destructive is False


def test_rm_asks_and_is_destructive(agent):
    decision = classify_shell("rm /tmp/example", agent.config)
    assert decision.level == "ask"
    assert decision.destructive is True


def test_root_wipe_is_denied(agent):
    for command in ("rm -rf /", "rm -rf /*", "sudo rm -rf /"):
        decision = classify_shell(command, agent.config)
        assert decision.level == "deny", command


def test_fork_bomb_is_denied(agent):
    decision = classify_shell(":(){ :|:& };:", agent.config)
    assert decision.level == "deny"


def test_shell_syntax_is_not_auto_run(agent):
    decision = classify_shell("echo hi; true", agent.config)
    assert decision.level == "ask"
    assert decision.shell_features is True


def test_secret_path_is_denied(agent):
    secret = agent.config.secrets_dir / "cloud.key"
    decision = agent.policy.evaluate("files.read", {"path": str(secret)})
    assert decision.level == "deny"


def test_home_write_asks_without_being_destructive(agent):
    target = agent.config.home_dir / "note.txt"
    decision = agent.policy.evaluate("files.write", {"path": str(target), "content": "hi"})
    assert decision.level == "ask"
    assert decision.destructive is False


def test_write_outside_home_is_destructive(agent):
    decision = agent.policy.evaluate("files.write", {"path": "/etc/hostname", "content": "x"})
    assert decision.level == "ask"
    assert decision.destructive is True


def test_override_can_deny_a_tool(agent):
    agent.update_permissions({"web.search": "deny"})
    decision = agent.policy.evaluate("web.search", {"query": "local llm"})
    assert decision.level == "deny"


def test_destructive_allow_is_still_an_ask(agent):
    agent.update_permissions({"files.delete": "allow"})
    target = agent.config.home_dir / "gone.txt"
    decision = agent.policy.evaluate("files.delete", {"path": str(target)})
    assert decision.level == "ask"
    assert decision.destructive is True
