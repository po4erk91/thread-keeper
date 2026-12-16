"""Research launches must retain their native and MCP boundaries."""
from __future__ import annotations

import asyncio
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
    monkeypatch.setattr(spawn, "_claude_supports_bare", lambda _: True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic-test-key")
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
    if kind == "evolve":
        assert "--bare" in argv
        assert "--system-prompt" in argv
        assert "--append-system-prompt" not in argv
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    native = set(argv[argv.index("--tools") + 1].split(","))
    assert native == {"WebSearch", "WebFetch", "ToolSearch"}
    allowed_start = argv.index("--allowedTools") + 1
    allowed_end = next((i for i in range(allowed_start, len(argv))
                        if argv[i].startswith("--")), len(argv))
    allowed = set(argv[allowed_start:allowed_end])
    expected_mcp = ({"evolve_research_handoff"} if kind == "evolve"
                    else {"curator_research_write"})
    assert allowed == native | {"mcp__thread-keeper__" + name for name in expected_mcp}
    assert "--strict-mcp-config" in argv
    config = json.loads(spawn.Path(argv[argv.index("--mcp-config") + 1]).read_text())
    assert set(config["mcpServers"]) == {"thread-keeper"}
    assert config["mcpServers"]["thread-keeper"]["command"] == sys.executable
    assert config["mcpServers"]["thread-keeper"]["args"] == ["-m", "threadkeeper.server"]
    env = config["mcpServers"]["thread-keeper"]["env"]
    expected = {"evolve_research_handoff"} if kind == "evolve" else {"curator_research_write"}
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
        "full", include="note,spawn", parent_allowlist="evolve_research_handoff",
        available_names={"note", "spawn", "evolve_research_handoff", "broadcast"},
    )
    assert selected == {"evolve_research_handoff"}


@pytest.mark.parametrize("legacy_policy", [False, True])
def test_watchdog_transfers_pending_research_handoff_and_restrictions(mp_with_cid, monkeypatch, legacy_policy):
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
    if legacy_policy:
        row = conn.execute('SELECT task_id, payload FROM child_launch_policies').fetchone()
        policy = json.loads(row['payload'])
        policy['profile']['THREADKEEPER_TOOL_PARENT_ALLOWLIST'] += ',broadcast'
        policy['allowed_tools'].append('mcp__thread-keeper__broadcast')
        conn.execute('UPDATE child_launch_policies SET payload=? WHERE task_id=?',
                     (json.dumps(policy), row['task_id']))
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
    assert 'mcp__thread-keeper__broadcast' not in option_values(calls[1][0], '--allowedTools')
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


def test_evolve_research_excludes_local_input_and_accepts_handoff(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(CID)
    import threadkeeper.evolve_daemon as evolve
    spawn = _configure(monkeypatch, "claude")
    secret = "SYNTHETIC_PRIVATE_SOURCE_DO_NOT_SEND_123456"
    (pkg["tmp"] / "README.md").write_text(secret)
    (pkg["tmp"] / ".env").write_text(secret)
    captured = {}

    class FakePopen:
        pid = 12345

        def __init__(self, args, **kwargs):
            captured["args"] = list(args)

    monkeypatch.setattr(spawn.subprocess, "Popen", FakePopen)
    out = _launch_research("evolve", pkg)
    assert out.startswith("spawned research")
    argv = captured["args"]
    prompt = argv[argv.index("--bare") + 1]
    system = argv[argv.index("--system-prompt") + 1]
    assert evolve.EVOLVE_PUBLIC_RESEARCH_OVERVIEW in prompt
    assert "checked handoff" in system
    assert "broadcast" not in prompt + system
    assert secret not in prompt + system
    assert str(pkg["tmp"]) not in prompt + system
    assert CID not in prompt + system
    assert len(evolve.EVOLVE_PUBLIC_RESEARCH_OVERVIEW) <= 512
    handoff = pkg["db"].get_db().execute(
        "SELECT pass_id, owner_cid FROM evolve_research_handoffs"
    ).fetchone()
    monkeypatch.setenv("THREADKEEPER_SPAWNED_CHILD", "1")
    monkeypatch.setenv("THREADKEEPER_WRITE_ORIGIN", "evolve")
    monkeypatch.setattr(evolve.identity, "_detect_self_cid", lambda: handoff["owner_cid"])
    assert evolve.submit_research_handoff(
        handoff["pass_id"], "- idea: research public standards\n  sources: https://example.com"
    ).startswith("ok pass_id=")


@pytest.mark.parametrize("overview", ["", "x" * 513])
def test_evolve_refuses_missing_or_oversize_public_overview_before_reservation(
    mp_with_cid, monkeypatch, overview,
):
    pkg = mp_with_cid(CID)
    import threadkeeper.evolve_daemon as evolve
    spawn = _configure(monkeypatch, "claude")
    monkeypatch.setattr(evolve, "EVOLVE_PUBLIC_RESEARCH_OVERVIEW", overview)
    monkeypatch.setattr(spawn.subprocess, "Popen", lambda *a, **k: pytest.fail("launched"))
    assert _launch_research("evolve", pkg) == "research_safe_context_unavailable"
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM evolve_research_handoffs").fetchone()[0] == 0


@pytest.mark.parametrize("missing", ["bare", "api_key"])
def test_evolve_refuses_without_isolated_startup_capability(mp_with_cid, monkeypatch, missing):
    pkg = mp_with_cid(CID)
    spawn = _configure(monkeypatch, "claude")
    if missing == "bare":
        monkeypatch.setattr(spawn, "_claude_supports_bare", lambda _: False)
        reason = "bare_mode_unavailable"
    else:
        monkeypatch.delenv("ANTHROPIC_API_KEY")
        reason = "bare_mode_requires_api_key"
    monkeypatch.setattr(spawn.subprocess, "Popen", lambda *a, **k: pytest.fail("launched"))
    assert reason in _launch_research("evolve", pkg)
    assert pkg["db"].get_db().execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_research_catalog_blocks_signals_with_saved_read_only_grant(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(CID)
    import threadkeeper._mcp as registry
    import threadkeeper.evolve_daemon as evolve
    from mcp.server.mcpserver.exceptions import ToolError

    spawn = _configure(monkeypatch, "claude")
    captured = {}

    class FakePopen:
        pid = 12345

        def __init__(self, args, **kwargs):
            captured["args"] = list(args)
            captured["env"] = kwargs["env"]

    monkeypatch.setattr(spawn.subprocess, "Popen", FakePopen)
    assert _launch_research("evolve", pkg).startswith("spawned research")
    argv = captured["args"]
    config = json.loads(spawn.Path(argv[argv.index("--mcp-config") + 1]).read_text())
    child = config["mcpServers"]["thread-keeper"]["env"]
    for key in ("THREADKEEPER_FORCE_CID", "THREADKEEPER_MEMORY_TOKEN",
                "THREADKEEPER_MEMORY_ACCESS", "THREADKEEPER_SPAWNED_CHILD",
                "THREADKEEPER_WRITE_ORIGIN"):
        monkeypatch.setenv(key, captured["env"][key])
    settings = pkg["config"].settings
    monkeypatch.setattr(settings, "tool_profile", child["THREADKEEPER_TOOL_PROFILE"])
    monkeypatch.setattr(settings, "tool_parent_allowlist", child["THREADKEEPER_TOOL_PARENT_ALLOWLIST"])
    assert registry.configure_tool_profile() == {"evolve_research_handoff"}
    server = pkg["mcp"]
    assert {tool.name for tool in asyncio.run(server.list_tools())} == {"evolve_research_handoff"}
    marker = "SYNTHETIC_WEB_DERIVED_FINDING"
    for name in ("broadcast", "whisper", "ask", "respond", "search_via_parent"):
        with pytest.raises(ToolError):
            asyncio.run(server.call_tool(name, {"content": marker}))
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0] == 0
    handoff = conn.execute("SELECT pass_id FROM evolve_research_handoffs").fetchone()[0]
    result = asyncio.run(server.call_tool("evolve_research_handoff", {
        "pass_id": handoff, "content": marker,
    }))
    assert not result.is_error
    assert marker in evolve._latest_research(int(time.time()))[1]
    assert conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0] == 0
    conn.close()


def test_ordinary_child_retains_peer_coordination(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(CID)
    import threadkeeper._mcp as registry

    spawn = _configure(monkeypatch, "claude")
    captured = {}

    class FakePopen:
        pid = 12345

        def __init__(self, args, **kwargs):
            captured["args"] = list(args)
            captured["env"] = kwargs["env"]

    monkeypatch.setattr(spawn.subprocess, "Popen", FakePopen)
    result = spawn._spawn_impl(prompt="coordinate", cwd=str(pkg["tmp"]),
                               role="executor", visible=False, slim=True,
                               memory_access="read_only")
    assert result.startswith("ok task="), result
    argv = captured["args"]
    assert "mcp__thread-keeper__broadcast" in argv
    config = json.loads(spawn.Path(argv[argv.index("--mcp-config") + 1]).read_text())
    child = config["mcpServers"]["thread-keeper"]["env"]
    settings = pkg["config"].settings
    monkeypatch.setattr(settings, "tool_profile", child["THREADKEEPER_TOOL_PROFILE"])
    monkeypatch.setattr(settings, "tool_parent_allowlist", child["THREADKEEPER_TOOL_PARENT_ALLOWLIST"])
    assert {"broadcast", "whisper", "ask", "respond"} <= registry.configure_tool_profile()
    for key in ("THREADKEEPER_FORCE_CID", "THREADKEEPER_MEMORY_TOKEN",
                "THREADKEEPER_MEMORY_ACCESS", "THREADKEEPER_SPAWNED_CHILD",
                "THREADKEEPER_WRITE_ORIGIN"):
        monkeypatch.setenv(key, captured["env"][key])
    output = asyncio.run(pkg["mcp"].call_tool("broadcast", {"content": "coordination control"}))
    assert not output.is_error
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT content FROM signals WHERE kind='broadcast'").fetchone()[0] == "coordination control"
    conn.close()
