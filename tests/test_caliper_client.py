"""Run the real Caliper engine with stubbed CLI processes and private fixture homes."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest


@pytest.fixture
def native(monkeypatch):
    from threadkeeper import caliper_client as cc, identity

    monkeypatch.setattr(cc.config, "SKILL_HISTORY_GATE", True)
    monkeypatch.setattr(cc.config, "CURATOR_CALIPER_MODEL", "")
    monkeypatch.setattr(cc.config, "CURATOR_CALIPER_DIR", None)
    monkeypatch.setattr(identity, "active_cli", lambda: "codex")
    monkeypatch.setattr(cc, "find_cli_executable", lambda cli: f"/bin/{cli}")
    return cc


def test_new_install_default_is_independent_of_curator_retirement(native, monkeypatch):
    for name in ("SKILL_HISTORY_GATE", "CURATOR_CALIPER_DIR", "CURATOR_CALIPER_MODEL", "SKILL_VALUE_CHECK"):
        monkeypatch.delenv(f"THREADKEEPER_{name}", raising=False)
    settings = native.config.Settings(_env_file=None)
    assert settings.skill_history_gate
    assert settings.curator_caliper_dir is None
    assert not settings.curator_caliper_model
    assert not settings.skill_value_check


@pytest.mark.parametrize(("active", "signed_in", "selected"), [
    ("codex", {"codex", "claude"}, "codex"),
    ("claude", {"codex", "claude"}, "claude"),
    (None, {"claude"}, "claude"),
    ("claude", {"codex"}, "codex"),
])
def test_reuse_available_login(native, monkeypatch, active, signed_in, selected):
    from threadkeeper import identity

    def status(command, cwd, timeout):
        assert Path(cwd).is_dir()
        if command[0] == "/bin/codex":
            assert command[1:] == ["login", "status"]
            return "", "Logged in using ChatGPT" if "codex" in signed_in else "Not logged in"
        assert command == ["/bin/claude", "auth", "status"]
        return json.dumps({"loggedIn": "claude" in signed_in, "email": "private"}), ""

    monkeypatch.setattr(identity, "active_cli", lambda: active)
    monkeypatch.setattr(native, "_invoke", status)
    assert native.select_client().cli == selected
    report = native.setup_status()
    assert selected in report and "quota" in report and "private" not in report


def test_missing_login_blocks_publication(native, monkeypatch, tmp_path):
    from contextlib import nullcontext
    from threadkeeper import skill_publication as pub

    def failure(*args):
        raise subprocess.CalledProcessError(1, ["private"])

    monkeypatch.setattr(native, "_invoke", failure)
    monkeypatch.setattr(pub, "single_flight_lock", lambda _: nullcontext(True))
    message = pub.publication_refusal(None, "sample", tmp_path)
    assert "cli_login_required" in message and "private" not in message
    report = native.setup_status()
    assert "codex login" in report and "claude auth login" in report
    assert "private" not in report and "caliper login" not in report


def test_provider_policy_and_pin_never_fall_back_to_disallowed_client(native, monkeypatch):
    checked = []
    monkeypatch.setattr(native.Client, "signed_in", lambda self: checked.append(self.cli) or True)
    monkeypatch.setattr(native.config.settings, "memory_egress", "same-vendor")
    assert native.select_client().cli == "claude"
    with pytest.raises(native.ClientUnavailable, match="memory_egress_denied"):
        native.select_client("gpt-example")
    monkeypatch.setattr(native.config.settings, "memory_egress", "work-only")
    with pytest.raises(native.ClientUnavailable, match="memory_egress_denied"):
        native.select_client()
    assert checked == ["claude"]


@pytest.mark.parametrize("cli", ["codex", "claude"])
def test_real_caliper_ablation_and_answer_checks(native, tmp_path, monkeypatch, cli):
    from threadkeeper.caliper_runner import run_arm

    workspaces = []
    skill = tmp_path / "example"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: example\ndescription: Check items.\n---\nSee guide.md")
    (skill / "guide.md").write_text("Private skill instruction")
    client = native.Client(cli, f"/bin/{cli}")
    prompts = []

    def invoke(command, cwd, timeout, prompt=""):
        if command[1:] == ["--version"]:
            return "version 1", ""
        assert not list(Path(cwd).iterdir())
        workspaces.append(Path(cwd))
        prompts.append(prompt)
        assert "Private task" in prompt and "Private task" not in str(command)
        assert "expected-value" not in prompt
        assert not any("dangerously" in arg for arg in command)
        if cli == "codex":
            assert "--ignore-user-config" in command and "--ephemeral" in command
            assert "shell_tool" in command and "skills.include_instructions=false" in command
            return "expected-value\n", "model: sample\nsandbox: read-only\n"
        assert "--restricted" in command and "--strict-mcp-config" in command
        assert "--safe-mode" in command and command[command.index("--tools") + 1] == ""
        return json.dumps({"is_error": False, "result": "expected-value", "subtype": "success",
                           "modelUsage": {"sample": {}}}), ""

    monkeypatch.setattr(native, "_invoke", invoke)
    for control in (True, False):
        task = {"name": "check", "prompt": "Private task", "expected": "wrong" if control else "expected-value"}
        result = run_arm(client, skill, [task], control=control, repetitions=1, attempt_timeout=10)
        assert result["run"]["backend"] == client.backend
        assert result["run"]["model"] == "sample"
        assert result["run"]["ablated"] == (["example"] if control else [])
        attempt, = result["task_results"][0]["attempts"]
        assert attempt["outcome"] == ("task_fail" if control else "pass")
        assert (attempt["activated"] or []) == ([] if control else ["example"])
    assert "Private skill instruction" not in prompts[0]
    assert "Private skill instruction" in prompts[1]
    assert len(set(workspaces)) == 2 and not any(p.exists() for p in workspaces)


def test_child_environment_keeps_profile_paths_without_exporting_secrets(native, monkeypatch):
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CALIPER_CHATGPT_ACCESS_TOKEN",
                "THREADKEEPER_MEMORY_TOKEN", "NODE_OPTIONS", "PYTHONPATH"):
        monkeypatch.setenv(key, "private-value")
    env = native._environment("/bin/codex")
    assert "private-value" not in env.values()
    assert env["HOME"] == str(Path.home())
    assert env["CODEX_HOME"] == str(Path.home() / ".codex")


def test_native_command_timeout_reaps_its_group(native, tmp_path):
    import sys

    with pytest.raises(subprocess.TimeoutExpired):
        native._invoke([sys.executable, "-c", "import time; time.sleep(20)"], tmp_path, 0.1)


def test_cli_usage_is_reported_once_and_respects_the_shared_limit(
    mp_with_cid, monkeypatch, tmp_path,
):
    pkg = mp_with_cid("aaaa1111-5555-6666-7777-888899990000")
    from threadkeeper import caliper_client as cc, spawn_budget, db

    def invoke(command, cwd, timeout, prompt):
        if command[0] == "codex":
            return "tokens used\n77777", "model: test\nsandbox: read-only\ntokens used\n1,200\n"
        return json.dumps({
            "result": "PRIVATE", "is_error": False, "subtype": "success",
            "modelUsage": {"sample": {}}, "total_cost_usd": 0.25,
            "usage": {"input_tokens": 2, "output_tokens": 4,
                      "cache_read_input_tokens": 10, "cache_creation_input_tokens": 20},
        }), ""

    monkeypatch.setattr(cc, "_invoke", invoke)
    monkeypatch.setattr(spawn_budget, "SPAWN_TOKEN_BUDGET", 1236)
    for cli in ("codex", "claude"):
        cc.Client(cli, cli).answer(tmp_path, 15, "PRIVATE")
    with pytest.raises(cc.ClientUnavailable, match="token_budget_exceeded"):
        cc.Client("codex", "codex").answer(tmp_path, 15, "PRIVATE")
    with db.read_db() as conn:
        assert spawn_budget._daily_spawn_usage(conn) == (1236, 0.25)
        rows = [tuple(r) for r in conn.execute("SELECT * FROM caliper_usage")]
        assert len(rows) == 2 and "PRIVATE" not in repr(rows)
    status = pkg["mcp"]._tool_manager._tools["spawn_budget_status"].fn()
    assert status.structured_content["caliper_tokens_24h"] == 1236
    assert status.structured_content["tokens_24h"] == 1236
    assert status.structured_content["audit_checks"]["tokens"]["24h"]["caliper"]["runs"] == 2


def test_usage_unknown_and_failed_calls_are_distinct(mp_with_cid, monkeypatch, tmp_path):
    mp_with_cid("aaaa1111-5555-6666-7777-888899990000")
    from threadkeeper import caliper_client as cc, db

    client = cc.Client("codex", "codex")
    monkeypatch.setattr(cc, "_invoke", lambda *args: ("OK", "model: test\nsandbox: read-only"))
    client.answer(tmp_path, 10, "")
    monkeypatch.setattr(cc, "_invoke", lambda *args: ("", "tokens used\n100"))
    with pytest.raises(ValueError, match="unverified"):
        client.answer(tmp_path, 10, "")

    def interrupted(*args):
        raise subprocess.TimeoutExpired("codex", 10)
    monkeypatch.setattr(cc, "_invoke", interrupted)
    with pytest.raises(subprocess.TimeoutExpired):
        client.answer(tmp_path, 10, "")
    with db.read_db() as conn:
        rows = conn.execute("SELECT tokens_total, succeeded FROM caliper_usage ORDER BY rowid")
        assert [tuple(row) for row in rows] == [(None, 1), (100, 0), (None, 0)]
