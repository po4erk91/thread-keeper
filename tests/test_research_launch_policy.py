"""Research launches must retain their native and MCP boundaries."""
from __future__ import annotations

import json
import sys
import time

import pytest


CID = "11112222-3333-4444-5555-666677778888"


def _launch_research(kind, pkg):
    if kind == "evolve":
        from threadkeeper.evolve_daemon import _spawn_research
        return _spawn_research(pkg["tmp"], int(time.time()))
    from threadkeeper.curator import _spawn_batch_child
    return _spawn_batch_child(
        "pass-1", None, "Research public topics", "WebSearch,WebFetch",
        role="curator_researcher", write_origin="curator_research",
        base_allowed_tools="mcp__thread-keeper__curator_research_write",
        phase="research", batch_index=1, batch_total=1,
    )


def _configure(monkeypatch, cli):
    import threadkeeper.identity as identity
    import threadkeeper.spawn_config as config
    import threadkeeper.tools.spawn as spawn
    monkeypatch.setattr(spawn, "_claude_bin", lambda: "/fake/claude")
    monkeypatch.setattr(identity, "_active_cli", cli)
    monkeypatch.setattr(spawn, "_claude_supports_restricted", lambda _: True)
    monkeypatch.setattr(config, "resolve_agent", lambda role, active_cli=None: cli)
    monkeypatch.setattr(config, "resolve_model", lambda cli, role="": "")
    monkeypatch.setattr(config, "resolve_effort", lambda cli, role="": "")
    return spawn


@pytest.mark.parametrize("kind", ["evolve", "curator"])
@pytest.mark.parametrize("cli", ["codex", "copilot", "antigravity"])
def test_unsupported_research_adapter_refuses_before_reservation(
    mp_with_cid, monkeypatch, kind, cli,
):
    pkg = mp_with_cid(CID)
    spawn = _configure(monkeypatch, cli)
    monkeypatch.setattr(spawn.subprocess, "Popen", lambda *a, **k: pytest.fail("launched"))
    out = _launch_research(kind, pkg)
    assert f"research_restriction_unsupported cli={cli}" in out
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


@pytest.mark.parametrize("kind", ["evolve", "curator"])
def test_claude_research_limits_native_and_mcp_tools(mp_with_cid, monkeypatch, kind):
    pkg = mp_with_cid(CID)
    spawn = _configure(monkeypatch, "claude")
    (spawn.Path.home() / ".claude.json").write_text(json.dumps({
        "mcpServers": {"thread-keeper": {"command": "/other/server"}},
    }))
    captured = {}

    class FakePopen:
        pid = 12345

        def __init__(self, args, **kwargs):
            captured["args"] = list(args)
            captured["env"] = kwargs["env"]

    monkeypatch.setattr(spawn.subprocess, "Popen", FakePopen)
    out = _launch_research(kind, pkg)
    assert "ok task=" in out
    argv = captured["args"]
    assert "--restricted" in argv
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    native = set(argv[argv.index("--tools") + 1].split(","))
    assert native == ({"WebSearch", "WebFetch", "ToolSearch"} | (
        {"Read", "Glob", "Grep"} if kind == "evolve" else set()
    ))
    assert "--strict-mcp-config" in argv
    config = json.loads(spawn.Path(argv[argv.index("--mcp-config") + 1]).read_text())
    assert set(config["mcpServers"]) == {"thread-keeper"}
    assert config["mcpServers"]["thread-keeper"]["command"] == sys.executable
    assert config["mcpServers"]["thread-keeper"]["args"] == ["-m", "threadkeeper.server"]
    env = config["mcpServers"]["thread-keeper"]["env"]
    expected = {"evolve_research_handoff", "broadcast"} if kind == "evolve" else {"curator_research_write"}
    assert set(env["THREADKEEPER_TOOL_PARENT_ALLOWLIST"].split(",")) == expected
    assert env["THREADKEEPER_MEMORY_ACCESS"] == "read_only"


def test_old_claude_is_refused_before_reservation(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(CID)
    spawn = _configure(monkeypatch, "claude")
    monkeypatch.setattr(spawn, "_claude_supports_restricted", lambda _: False)
    monkeypatch.setattr(spawn.subprocess, "Popen", lambda *a, **k: pytest.fail("launched"))
    out = _launch_research("evolve", pkg)
    assert "reason=restricted_mode_unavailable" in out
    assert pkg["db"].get_db().execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_model_rerouting_to_codex_is_refused(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(CID)
    spawn = _configure(monkeypatch, "claude")
    monkeypatch.setattr(spawn.subprocess, "Popen", lambda *a, **k: pytest.fail("launched"))
    out = spawn._spawn_impl(
        prompt="research", cwd=str(pkg["tmp"]), role="evolve_researcher",
        model="gpt-5.4", visible=False,
    )
    assert "research_restriction_unsupported cli=codex" in out
    assert pkg["db"].get_db().execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


@pytest.mark.parametrize("kind", ["evolve", "curator"])
def test_research_respects_a_narrower_child_profile(mp_with_cid, monkeypatch, kind):
    pkg = mp_with_cid(CID)
    spawn = _configure(monkeypatch, "claude")
    monkeypatch.setenv("THREADKEEPER_CHILD_TOOL_PROFILE", "core")
    monkeypatch.setattr(spawn.subprocess, "Popen", lambda *a, **k: pytest.fail("launched"))
    out = _launch_research(kind, pkg)
    assert "research_restriction_missing_handoff_tool" in out
    assert pkg["db"].get_db().execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_research_tool_parent_allowlist_cannot_be_widened(mp_with_cid):
    mp_with_cid(CID)
    from threadkeeper.tool_profiles import resolve_tool_names

    selected = resolve_tool_names(
        "full", include="note,spawn", parent_allowlist="evolve_research_handoff,broadcast",
        available_names={"note", "spawn", "evolve_research_handoff", "broadcast"},
    )
    assert selected == {"evolve_research_handoff", "broadcast"}


def test_watchdog_transfers_pending_research_handoff_and_restrictions(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(CID)
    from threadkeeper import spawn_budget
    import threadkeeper.evolve_daemon as evolve
    spawn = _configure(monkeypatch, 'claude')
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    (spawn.Path.home() / '.claude.json').write_text(json.dumps({
        'mcpServers': {'thread-keeper': {'command': '/other/server'}},
    }))
    calls = []

    class FakePopen:
        pid = 12345

        def __init__(self, args, **kwargs):
            calls.append((list(args), dict(kwargs['env'])))

    monkeypatch.setattr(spawn.subprocess, 'Popen', FakePopen)
    out = _launch_research('evolve', pkg)
    assert out.startswith('spawned research'), out
    conn = pkg['db'].get_db()
    handoff = conn.execute('SELECT * FROM evolve_research_handoffs').fetchone()
    old_owner, pass_id = handoff['owner_cid'], handoff['pass_id']
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    conn.commit()
    spawn_budget._respawn_timed_out(conn, conn.execute('SELECT * FROM tasks').fetchone(), 3600)
    assert len(calls) == 2
    new_owner = calls[1][1]['THREADKEEPER_FORCE_CID']
    assert new_owner != old_owner
    assert conn.execute('SELECT owner_cid FROM evolve_research_handoffs').fetchone()[0] == new_owner
    def option_values(args, flag):
        values = []
        for value in args[args.index(flag) + 1:]:
            if value.startswith('--'):
                break
            values.append(value)
        return values

    for flag in ('--tools', '--allowedTools'):
        assert option_values(calls[0][0], flag) == option_values(calls[1][0], flag)
    assert 'mcp__thread-keeper__search' not in option_values(calls[1][0], '--allowedTools')
    for key in ('THREADKEEPER_TOOL_PROFILE', 'THREADKEEPER_TOOL_PARENT_ALLOWLIST'):
        config0 = json.loads(spawn.Path(calls[0][0][calls[0][0].index('--mcp-config') + 1]).read_text())
        config1 = json.loads(spawn.Path(calls[1][0][calls[1][0].index('--mcp-config') + 1]).read_text())
        assert config0['mcpServers']['thread-keeper']['env'][key] == config1['mcpServers']['thread-keeper']['env'][key]
    monkeypatch.setenv('THREADKEEPER_SPAWNED_CHILD', '1')
    monkeypatch.setenv('THREADKEEPER_WRITE_ORIGIN', 'evolve')
    monkeypatch.setattr(evolve.identity, '_detect_self_cid', lambda: old_owner)
    assert evolve.submit_research_handoff(pass_id, 'old') == 'ERR research_handoff_not_authorized'
    monkeypatch.setattr(evolve.identity, '_detect_self_cid', lambda: new_owner)
    assert evolve.submit_research_handoff(pass_id, 'new').startswith('ok pass_id=')
    assert evolve.submit_research_handoff(pass_id, 'replay') == 'ERR research_handoff_not_pending status=accepted'
    conn.close()
