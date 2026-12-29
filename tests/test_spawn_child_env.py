"""What a spawned child inherits and which CLI runs it."""
from __future__ import annotations

import pytest
from pathlib import Path

_FAKE_CID = "44445555-6666-7777-8888-999900001111"


def _setup(mp_with_cid, monkeypatch, routed_cli="codex"):
    pkg = mp_with_cid(_FAKE_CID)
    import threadkeeper.identity as identity
    import threadkeeper.spawn_config as spawn_config
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(spawn_mod, "_claude_bin", lambda: "/bin/true")
    monkeypatch.setattr(identity, "_active_cli", "claude")
    monkeypatch.setattr(
        spawn_config, "resolve_agent", lambda role, active_cli=None: routed_cli
    )
    monkeypatch.setattr(spawn_config, "resolve_model", lambda cli, role="": "")
    launched: list[dict] = []

    class _Popen:
        def __init__(self, args, **kwargs):
            launched.append({"args": list(args), "env": dict(kwargs.get("env") or {}),
                             "cwd": kwargs.get("cwd")})
            self.pid = 4545

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _Popen)
    return pkg, spawn_mod, launched


def _chosen_cli(pkg):
    conn = pkg["db"].get_db()
    try:
        return conn.execute("SELECT chosen_cli FROM tasks").fetchone()[0]
    finally:
        conn.close()


def test_explicit_claude_model_runs_on_claude(mp_with_cid, monkeypatch):
    """`spawn(model="opus")` from a Codex-routed setup used to launch codex
    with a Claude model, which the provider rejects at once."""
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="codex")

    out = spawn_mod.spawn(
        prompt="implement the task", cwd=str(pkg["tmp"]), model="opus",
        visible=False, capture_output=False,
    )

    assert out.startswith("ok task="), out
    assert _chosen_cli(pkg) == "claude"
    args = launched[0]["args"]
    assert "--model" in args and args[args.index("--model") + 1] == "opus"


def test_explicit_cli_with_a_foreign_model_is_refused(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch)

    out = spawn_mod._spawn_impl(
        prompt="x", cwd=str(pkg["tmp"]), cli="codex", model="sonnet",
        visible=False, capture_output=False,
    )

    assert out == "ERR model_cli_mismatch model=sonnet cli=codex"
    assert launched == []


@pytest.mark.parametrize("cli", ["claude", "codex"])
def test_worker_and_retry_test_the_checkout_not_the_server(mp_with_cid, monkeypatch, cli):
    import subprocess
    import sys

    with monkeypatch.context() as launch:
        pkg, spawn_mod, launched = _setup(mp_with_cid, launch, routed_cli=cli)
        from threadkeeper import setup_metadata, spawn_budget
        import threadkeeper.adapters.codex as codex

        root = Path(setup_metadata.__file__).resolve().parents[1]
        server = setup_metadata.installed_server(sys.executable, root)
        for key, value in server["env"].items():
            launch.setenv(key, value)
        launch.setattr(codex, "find_cli_executable", lambda *args: "/fake/codex")
        launch.setattr(codex, "_supports_ignore_user_config", lambda _: True)
        launch.setattr(spawn_budget, "SPAWN_TIMEOUT_RETRY_LIMIT", 1)
        launch.setattr(spawn_budget, "SPAWN_TIMEOUT_RETRY_DELAY_S", 0)
        checkout = pkg["tmp"] / "checkout"
        package = checkout / "threadkeeper"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        out = spawn_mod.spawn(
            prompt="run tests", cwd=str(checkout), visible=False, capture_output=False,
        )
        assert out.startswith("ok task="), out
        assert _chosen_cli(pkg) == cli
        conn = pkg["db"].get_db()
        try:
            conn.execute("UPDATE tasks SET ended_at=1, return_code=124")
            conn.commit()
            task = conn.execute("SELECT * FROM tasks").fetchone()
            spawn_budget._respawn_timed_out(conn, task, 3600)
        finally:
            conn.close()
        assert len(launched) == 2

    # Real Python imports, without starting either model CLI. The installed
    # module passes this assertion even when the checkout is deliberately bad.
    module = package / "setup_metadata.py"
    probe = (
        "from threadkeeper import setup_metadata as m; "
        "print(m.__file__); assert m.SERVER_NAME == 'thread-keeper'"
    )
    for child in launched:
        assert Path(child["cwd"]) == checkout
        for name, status in [("broken", 1), ("thread-keeper", 0)]:
            module.write_text(f"SERVER_NAME = {name!r}\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-c", probe], cwd=child["cwd"], env=child["env"],
                capture_output=True, text=True, timeout=15,
            )
            assert result.returncode == status, (result.stdout, result.stderr)
            assert Path(result.stdout.strip()) == module


@pytest.mark.parametrize("path", ["", "/custom/library"])
def test_worker_only_clears_server_python_settings(mp_with_cid, monkeypatch, path):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    monkeypatch.setenv("PYTHONPATH", path)
    out = spawn_mod.spawn(
        prompt="run tests", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
    )
    assert out.startswith("ok task="), out
    env = launched[0]["env"]
    if path:
        assert env["PYTHONPATH"] == path
        assert env["PYTHONSAFEPATH"] == "1"
    else:
        # Portable MCP registration pins an empty path.
        assert "PYTHONPATH" not in env
        assert "PYTHONSAFEPATH" not in env


def test_child_env_drops_the_host_role(mp_with_cid, monkeypatch):
    """The daemon host runs with THREADKEEPER_ROLE=host; a child that kept it
    would start its MCP server believing it is the host."""
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")
    monkeypatch.setenv("THREADKEEPER_ROLE", "host")

    out = spawn_mod.spawn(
        prompt="x", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
    )

    assert out.startswith("ok task="), out
    env = launched[0]["env"]
    assert "THREADKEEPER_ROLE" not in env
    assert env["THREADKEEPER_SPAWNED_CHILD"] == "1"


def test_child_preamble_skips_the_user_session_protocol(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")

    spawn_mod.spawn(prompt="x", cwd=str(pkg["tmp"]), visible=False, capture_output=False)

    args = launched[0]["args"]
    preamble = args[args.index("--append-system-prompt") + 1]
    assert "not a user session" in preamble
    assert "session_end" in preamble


def test_model_home_cli():
    from threadkeeper.spawn_config import model_home_cli

    assert model_home_cli("opus") == "claude"
    assert model_home_cli("claude-sonnet-5") == "claude"
    assert model_home_cli("gpt-5.6-terra") == "codex"
    assert model_home_cli("o3") == "codex"
    assert model_home_cli("gemini-3-pro") == ""
    assert model_home_cli("") == ""


@pytest.mark.parametrize('origin', ['', 'foreground', 'user', 'curator', 'evolve_apply'])
def test_public_spawn_memory_is_read_only_even_with_spoofed_origin(mp_with_cid, monkeypatch, origin):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    monkeypatch.setenv('THREADKEEPER_WRITE_ORIGIN', 'foreground')
    monkeypatch.setenv('THREADKEEPER_MEMORY_ACCESS', 'write')
    out = spawn_mod.spawn(prompt='x', cwd=str(pkg['tmp']), visible=False,
                         capture_output=False, write_origin=origin)
    assert out.startswith('ok task='), out
    env = launched[0]['env']
    assert env['THREADKEEPER_MEMORY_ACCESS'] == 'read_only'
    expected_origin = origin if origin not in {'', 'foreground', 'user'} else 'spawned'
    assert env['THREADKEEPER_WRITE_ORIGIN'] == expected_origin
    assert env['THREADKEEPER_MEMORY_TOKEN']
    conn = pkg['db'].get_db()
    row = conn.execute('SELECT access,origin FROM child_memory_grants').fetchone()
    assert tuple(row) == ('read_only', 'spawned')
    conn.close()


def test_public_and_private_generic_spawn_cannot_grant_write(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    for fn in [spawn_mod.spawn, spawn_mod._spawn_impl]:
        assert fn(prompt='x', cwd=str(pkg['tmp']), visible=False,
                  capture_output=False, memory_access='write',
                  write_origin='evolve_apply') == 'ERR memory_write_requires_trusted_launcher'
    assert launched == []
    for origin in ('model_router', 'evolve'):
        out = spawn_mod._spawn_impl(
            prompt='x', cwd=str(pkg['tmp']), visible=False, capture_output=False,
            write_origin=origin, memory_access='read_only',
        )
        assert out.startswith('ok task='), out
        assert launched[-1]['env']['THREADKEEPER_WRITE_ORIGIN'] == origin
    conn = pkg['db'].get_db()
    assert {r[0] for r in conn.execute('SELECT origin FROM child_memory_grants')} == {'spawned'}
    conn.close()


@pytest.mark.parametrize('launcher', ['_spawn_evolve_reviewer', '_spawn_evolve_applier', '_spawn_evolve_applier_maintenance'])
def test_trusted_evolve_launchers_have_explicit_memory_write(mp_with_cid, monkeypatch, launcher):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    monkeypatch.setattr(spawn_mod, '_install_gh_safety_wrapper', lambda _: (pkg['tmp'], 'gh'))
    out = getattr(spawn_mod, launcher)(
        prompt='x', cwd=str(pkg['tmp']), visible=False, capture_output=False,
        extra_allowed_tools='mcp__thread-keeper__evolve_issue_create,'
                            'mcp__thread-keeper__evolve_decide',
    )
    assert out.startswith('ok task='), out
    assert launched[0]['env']['THREADKEEPER_MEMORY_ACCESS'] == 'write'
    assert launched[0]['env']['THREADKEEPER_WRITE_ORIGIN'] in {'evolve', 'evolve_apply'}


def test_curator_evaluator_is_trusted_but_researcher_is_read_only(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    monkeypatch.setattr(spawn_mod, '_claude_supports_restricted', lambda _: True)
    from threadkeeper import curator
    for role, origin, access in [
        ('curator', 'curator', 'write'),
        ('curator_researcher', 'curator_research', 'read_only'),
    ]:
        out = curator._spawn_batch_child(
            'pass-test', None, 'x', '', role=role, write_origin=origin,
            phase='research' if role == 'curator_researcher' else 'evaluate',
            batch_index=1, batch_total=1,
        )
        assert out.startswith('ok task='), out
        assert launched[-1]['env']['THREADKEEPER_MEMORY_ACCESS'] == access
        assert launched[-1]['env']['THREADKEEPER_WRITE_ORIGIN'] == origin


def test_watchdog_continuation_keeps_approved_writer_access(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    from threadkeeper import spawn_budget

    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    out = spawn_mod._spawn_evolve_applier_maintenance(
        prompt='Finish the assignment', cwd=str(pkg['tmp']), visible=False,
        capture_output=False,
    )
    assert out.startswith('ok task='), out
    tool = pkg['mcp']._tool_manager._tools['evolve_mark_roadmap_issue_applied'].fn
    with monkeypatch.context() as child:
        child.setattr(pkg['config'], 'SPAWNED_CHILD', True)
        child.setenv('THREADKEEPER_FORCE_CID', launched[0]['env']['THREADKEEPER_FORCE_CID'])
        child.setenv('THREADKEEPER_MEMORY_TOKEN', launched[0]['env']['THREADKEEPER_MEMORY_TOKEN'])
        assert 'applied=1' in tool(101, 'https://github.com/o/r/pull/101')
    conn = pkg['db'].get_db()
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    conn.commit()
    row = conn.execute('SELECT * FROM tasks').fetchone()
    spawn_budget._respawn_timed_out(conn, row, 3600)
    assert len(launched) == 2
    assert launched[1]['env']['THREADKEEPER_MEMORY_ACCESS'] == 'write'
    assert launched[1]['env']['THREADKEEPER_MEMORY_TOKEN'] != launched[0]['env']['THREADKEEPER_MEMORY_TOKEN']
    with monkeypatch.context() as child:
        child.setattr(pkg['config'], 'SPAWNED_CHILD', True)
        child.setenv('THREADKEEPER_FORCE_CID', launched[0]['env']['THREADKEEPER_FORCE_CID'])
        child.setenv('THREADKEEPER_MEMORY_TOKEN', launched[0]['env']['THREADKEEPER_MEMORY_TOKEN'])
        assert tool(102, 'https://github.com/o/r/pull/102') == 'ERR memory_access_denied'
        child.setenv('THREADKEEPER_FORCE_CID', launched[1]['env']['THREADKEEPER_FORCE_CID'])
        child.setenv('THREADKEEPER_MEMORY_TOKEN', launched[1]['env']['THREADKEEPER_MEMORY_TOKEN'])
        assert 'applied=1' in tool(102, 'https://github.com/o/r/pull/102')
    conn.close()


@pytest.mark.parametrize('access', ['read_only', 'propose'])
def test_watchdog_continuation_keeps_public_memory_limits(mp_with_cid, monkeypatch, access):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    from threadkeeper import spawn_budget

    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    out = spawn_mod.spawn(prompt='x', cwd=str(pkg['tmp']), visible=False,
                          capture_output=False, memory_access=access)
    assert out.startswith('ok task='), out
    conn = pkg['db'].get_db()
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    conn.commit()
    spawn_budget._respawn_timed_out(conn, conn.execute('SELECT * FROM tasks').fetchone(), 3600)
    assert len(launched) == 2
    assert launched[1]['env']['THREADKEEPER_MEMORY_ACCESS'] == access
    assert launched[1]['env']['THREADKEEPER_MEMORY_NAMESPACE'] == launched[0]['env']['THREADKEEPER_MEMORY_NAMESPACE']
    with monkeypatch.context() as child:
        child.setattr(pkg['config'], 'SPAWNED_CHILD', True)
        child.setenv('THREADKEEPER_FORCE_CID', launched[1]['env']['THREADKEEPER_FORCE_CID'])
        child.setenv('THREADKEEPER_MEMORY_TOKEN', launched[1]['env']['THREADKEEPER_MEMORY_TOKEN'])
        verbatim = pkg['mcp']._tool_manager._tools['verbatim_user'].fn
        result = verbatim('generated claim')
        if access == 'propose':
            assert 'status=pending' in result
        else:
            assert result == 'ERR memory_access_denied'
    assert conn.execute('SELECT COUNT(*) FROM verbatim').fetchone()[0] == 0
    conn.close()


def test_watchdog_refuses_missing_task_grant_before_launch(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    from threadkeeper import spawn_budget

    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    assert spawn_mod.spawn(prompt='x', cwd=str(pkg['tmp']), visible=False,
                           capture_output=False).startswith('ok task=')
    conn = pkg['db'].get_db()
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    conn.execute('DELETE FROM child_memory_grants')
    conn.commit()
    spawn_budget._respawn_timed_out(conn, conn.execute('SELECT * FROM tasks').fetchone(), 3600)
    assert len(launched) == 1
    assert conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
    conn.close()


@pytest.mark.parametrize('change', ['namespace', 'access', 'task', 'policy', 'tool_config'])
def test_watchdog_refuses_inconsistent_launch_authority(mp_with_cid, monkeypatch, change):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    from threadkeeper import spawn_budget

    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    assert spawn_mod.spawn(prompt='x', cwd=str(pkg['tmp']), visible=False,
                           capture_output=False).startswith('ok task=')
    conn = pkg['db'].get_db()
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    if change == 'namespace':
        conn.execute("UPDATE child_memory_grants SET namespace='unapproved'")
    elif change == 'access':
        conn.execute("UPDATE child_memory_grants SET access='write'")
    elif change == 'task':
        conn.execute("UPDATE tasks SET role='curator', write_origin='curator'")
    elif change == 'policy':
        conn.execute('DELETE FROM child_launch_policies')
    else:
        (spawn_mod.Path.home() / '.claude.json').write_text(
            '{"mcpServers":{"thread-keeper":{"command":"changed"}}}'
        )
    conn.commit()
    spawn_budget._respawn_timed_out(conn, conn.execute('SELECT * FROM tasks').fetchone(), 3600)
    assert len(launched) == 1
    assert conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
    conn.close()


def test_watchdog_preserves_curator_report_binding(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    from threadkeeper import curator, spawn_budget
    import threadkeeper.tools.curator as curator_tools

    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    reports = pkg['tmp'] / 'reports'
    monkeypatch.setattr(curator, 'CURATOR_REPORTS_DIR', reports)
    monkeypatch.setattr(curator_tools, 'CURATOR_REPORTS_DIR', reports)
    snapshot = reports / 'snapshots' / 'pass-9'
    snapshot.mkdir(parents=True)
    out = curator._spawn_batch_child(
        'pass-9', snapshot, 'Complete the report', '', phase='verify',
        verify_batch=1, batch_index=1, batch_total=2,
    )
    assert out.startswith('ok task='), out
    conn = pkg['db'].get_db()
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    conn.commit()
    spawn_budget._respawn_timed_out(conn, conn.execute('SELECT * FROM tasks').fetchone(), 3600)
    assert len(launched) == 2
    new_env = launched[1]['env']
    assert new_env['THREADKEEPER_CURATOR_PASS_ID'] == 'pass-9'
    assert new_env['THREADKEEPER_CURATOR_SNAPSHOT_DIR'] == str(snapshot)
    assert new_env['THREADKEEPER_CURATOR_PHASE'] == 'verify'
    assert new_env['THREADKEEPER_CURATOR_VERIFY_BATCH'] == '1'
    write = pkg['mcp']._tool_manager._tools['curator_report_write'].fn
    with monkeypatch.context() as child:
        child.setattr(pkg['config'], 'SPAWNED_CHILD', True)
        child.setattr(curator_tools, 'SPAWNED_CHILD', True)
        child.setattr(curator_tools, 'WRITE_ORIGIN', 'curator')
        for key in ('THREADKEEPER_CURATOR_PASS_ID', 'THREADKEEPER_CURATOR_SNAPSHOT_DIR',
                    'THREADKEEPER_CURATOR_PHASE', 'THREADKEEPER_CURATOR_VERIFY_BATCH'):
            child.setenv(key, new_env[key])
        child.setenv('THREADKEEPER_FORCE_CID', launched[0]['env']['THREADKEEPER_FORCE_CID'])
        child.setenv('THREADKEEPER_MEMORY_TOKEN', launched[0]['env']['THREADKEEPER_MEMORY_TOKEN'])
        assert write(pass_id='pass-9', batch_index=1, batch_total=2,
                     phase='verify', content='old') == 'ERR report_write_not_authorized'
        child.setenv('THREADKEEPER_FORCE_CID', new_env['THREADKEEPER_FORCE_CID'])
        child.setenv('THREADKEEPER_MEMORY_TOKEN', new_env['THREADKEEPER_MEMORY_TOKEN'])
        assert write(pass_id='pass-9', batch_index=2, batch_total=2,
                     phase='verify', content='wrong batch') == 'ERR report_write_not_authorized'
        result = write(pass_id='pass-9', batch_index=1, batch_total=2,
                       phase='verify', content='CURATOR_VERIFY_COMPLETE')
        assert result.startswith('ok path='), result
    conn.close()


def test_failed_retry_releases_its_reservation_and_revokes_old_writer(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    from threadkeeper import spawn_budget

    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    assert spawn_mod._spawn_evolve_applier_maintenance(
        prompt='x', cwd=str(pkg['tmp']), visible=False, capture_output=False,
    ).startswith('ok task=')
    conn = pkg['db'].get_db()
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    conn.commit()
    def fail_launch(*args, **kwargs):
        raise OSError('simulated launch failure')
    monkeypatch.setattr(spawn_mod.subprocess, 'Popen', fail_launch)
    spawn_budget._respawn_timed_out(conn, conn.execute('SELECT * FROM tasks').fetchone(), 3600)
    assert conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
    assert conn.execute('SELECT timeout_respawned_as FROM tasks').fetchone()[0] is None
    assert conn.execute('SELECT count(*) FROM child_memory_grants').fetchone()[0] == 0
    assert conn.execute('SELECT count(*) FROM child_launch_policies').fetchone()[0] == 1
    assert conn.execute("SELECT 1 FROM events WHERE kind='spawn_timeout_retry_failed'").fetchone()
    conn.close()


def test_pruning_a_task_removes_its_launch_policy_and_grant(mp_with_cid, monkeypatch):
    pkg, spawn_mod, _ = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    assert spawn_mod.spawn(prompt='x', cwd=str(pkg['tmp']), visible=False,
                           capture_output=False).startswith('ok task=')
    conn = pkg['db'].get_db()
    conn.execute('DELETE FROM tasks')
    assert conn.execute('SELECT count(*) FROM child_memory_grants').fetchone()[0] == 0
    assert conn.execute('SELECT count(*) FROM child_launch_policies').fetchone()[0] == 0
    conn.close()


def test_codex_writer_retry_keeps_adapter_restrictions(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='codex')
    from threadkeeper import spawn_budget
    import threadkeeper.adapters.codex as codex

    monkeypatch.setattr(codex, 'find_cli_executable', lambda *args: '/fake/codex')
    monkeypatch.setattr(codex, '_supports_ignore_user_config', lambda _: True)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    out = spawn_mod._spawn_evolve_applier_maintenance(
        prompt='Finish', cwd=str(pkg['tmp']), visible=False, capture_output=False,
        extra_allowed_tools='mcp__thread-keeper__evolve_mark_roadmap_issue_applied',
    )
    assert out.startswith('ok task='), out
    conn = pkg['db'].get_db()
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    conn.commit()
    spawn_budget._respawn_timed_out(conn, conn.execute('SELECT * FROM tasks').fetchone(), 3600)
    assert len(launched) == 2
    assert launched[1]['env']['THREADKEEPER_MEMORY_ACCESS'] == 'write'
    def mcp_options(args):
        return [args[i + 1] for i, value in enumerate(args[:-1])
                if value == '-c' and args[i + 1].startswith('mcp_servers.')]
    assert mcp_options(launched[0]['args']) == mcp_options(launched[1]['args'])
    conn.close()


def test_watchdog_refuses_changed_curator_binding(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli='claude')
    from threadkeeper import curator, spawn_budget

    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_LIMIT', 1)
    monkeypatch.setattr(spawn_budget, 'SPAWN_TIMEOUT_RETRY_DELAY_S', 0)
    out = curator._spawn_batch_child('pass-9', None, 'report', '', batch_index=1, batch_total=2)
    assert out.startswith('ok task='), out
    conn = pkg['db'].get_db()
    conn.execute('UPDATE tasks SET ended_at=1, return_code=124')
    conn.execute(
        "UPDATE events SET summary=replace(summary, 'pass-9', 'pass-8') WHERE kind=?",
        (curator.CURATOR_CHILD_LAUNCH_KIND,),
    )
    conn.commit()
    spawn_budget._respawn_timed_out(conn, conn.execute('SELECT * FROM tasks').fetchone(), 3600)
    assert len(launched) == 1
    assert conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
    conn.close()


@pytest.mark.parametrize("missing", ["evolve_issue_create", "evolve_decide", "broadcast"])
def test_reviewer_missing_required_tool_never_reserves_or_launches(mp_with_cid, monkeypatch, missing):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")
    import threadkeeper._mcp as registry
    parent = set(registry.active_tool_names()) - {missing}
    monkeypatch.setattr(registry, "active_tool_names", lambda: parent)
    monkeypatch.setattr(spawn_mod, "_install_gh_safety_wrapper", lambda _: (pkg["tmp"], "gh"))
    result = spawn_mod._spawn_evolve_reviewer(
        "audit", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
        extra_allowed_tools="mcp__thread-keeper__evolve_issue_create,mcp__thread-keeper__evolve_decide",
    )
    assert result == f"ERR required_tools_missing catalog={missing}"
    assert not launched
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
    conn.close()


def test_reviewer_complete_catalog_launches_with_strict_child_config(mp_with_cid, monkeypatch):
    import json
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")
    import threadkeeper._mcp as registry
    parent = set(registry.active_tool_names()) - {"sync_now"}
    monkeypatch.setattr(registry, "active_tool_names", lambda: parent)
    monkeypatch.setattr(spawn_mod, "_install_gh_safety_wrapper", lambda _: (pkg["tmp"], "gh"))
    result = spawn_mod._spawn_evolve_reviewer(
        "audit", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
        extra_allowed_tools="mcp__thread-keeper__evolve_issue_create,mcp__thread-keeper__evolve_decide",
    )
    assert result.startswith("ok task="), result
    args = launched[0]["args"]
    assert "--strict-mcp-config" in args
    config = json.loads(Path(args[args.index("--mcp-config") + 1]).read_text())
    names = set(config["mcpServers"]["thread-keeper"]["env"]["THREADKEEPER_TOOL_PARENT_ALLOWLIST"].split(","))
    assert {"evolve_issue_create", "evolve_decide", "broadcast"} <= names
    assert "sync_now" not in names
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1
    conn.close()


@pytest.mark.parametrize("cli", ["claude", "codex"])
def test_adapter_grant_must_include_required_tool(mp_with_cid, monkeypatch, cli):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli=cli)
    result = spawn_mod._spawn_impl(
        "audit", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
        role="evolve_applier", allowed_tools_override=("mcp__thread-keeper__broadcast",),
        _required_tools=("broadcast", "evolve_mark_applied"),
    )
    assert result == "ERR required_tools_missing adapter=evolve_mark_applied"
    assert not launched
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
    conn.close()


@pytest.mark.parametrize("phase,missing", [("evaluate", "lesson_get"), ("verify", "curator_report_write")])
def test_curator_phase_refuses_missing_assignment_tool(mp_with_cid, monkeypatch, phase, missing):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")
    import threadkeeper._mcp as registry
    from threadkeeper import curator
    parent = set(registry.active_tool_names()) - {missing}
    monkeypatch.setattr(registry, "active_tool_names", lambda: parent)
    tools = curator._evaluation_contract("advisory", None)[1] if phase == "evaluate" else curator._verify_tools(False)
    result = curator._spawn_batch_child(
        "pass-test", curator.CURATOR_REPORTS_DIR / "snapshots" / "pass-test" if phase == "verify" else None,
        "audit", tools, phase=phase, verify_batch=1 if phase == "verify" else 0,
    )
    assert result == f"ERR required_tools_missing catalog={missing}"
    assert not launched
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
    conn.close()


@pytest.mark.parametrize("missing", [
    "evolve_mark_applied", "evolve_mark_roadmap_issue_applied",
    "evolve_mark_curator_report_applied",
])
def test_applier_completion_route_refuses_missing_tool(mp_with_cid, monkeypatch, missing):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")
    import threadkeeper._mcp as registry
    parent = set(registry.active_tool_names()) - {missing}
    monkeypatch.setattr(registry, "active_tool_names", lambda: parent)
    monkeypatch.setattr(spawn_mod, "_install_gh_safety_wrapper", lambda _: (pkg["tmp"], "gh"))
    result = spawn_mod._spawn_evolve_applier(
        "apply", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
        required_tools=("broadcast", missing),
        extra_allowed_tools="mcp__thread-keeper__" + missing,
    )
    assert result == f"ERR required_tools_missing catalog={missing}"
    assert not launched
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
    conn.close()


def test_child_profile_override_cannot_hide_required_reviewer_tools(mp_with_cid, monkeypatch):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")
    monkeypatch.setenv("THREADKEEPER_CHILD_TOOL_PROFILE", "core")
    monkeypatch.setattr(spawn_mod, "_install_gh_safety_wrapper", lambda _: (pkg["tmp"], "gh"))
    result = spawn_mod._spawn_evolve_reviewer(
        "audit", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
        extra_allowed_tools="mcp__thread-keeper__evolve_issue_create,mcp__thread-keeper__evolve_decide",
    )
    assert result == "ERR required_tools_missing catalog=evolve_decide,evolve_issue_create"
    assert not launched


@pytest.mark.parametrize("phase", ["evaluate", "verify"])
def test_curator_complete_phase_catalog_launches(mp_with_cid, monkeypatch, phase):
    pkg, spawn_mod, launched = _setup(mp_with_cid, monkeypatch, routed_cli="claude")
    from threadkeeper import curator
    tools = curator._evaluation_contract("advisory", None)[1] if phase == "evaluate" else curator._verify_tools(False)
    result = curator._spawn_batch_child(
        "pass-test", curator.CURATOR_REPORTS_DIR / "snapshots" / "pass-test" if phase == "verify" else None,
        "audit", tools, phase=phase, verify_batch=1 if phase == "verify" else 0,
    )
    assert result.startswith("ok task="), result
    assert len(launched) == 1
    assert launched[0]["env"]["THREADKEEPER_MEMORY_ACCESS"] == "write"
