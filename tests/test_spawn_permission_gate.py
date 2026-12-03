"""Permission-mode admission for exposed spawn() MCP tool."""
from __future__ import annotations


_FAKE_CID = "99990000-1111-2222-3333-444455556666"


def test_public_spawn_refuses_forged_evolve_bypass_metadata(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(spawn_mod, "_claude_bin", lambda: "/bin/true")

    def _boom(*_args, **_kwargs):
        raise AssertionError("spawn must be refused before subprocess launch")

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _boom)

    out = spawn_mod.spawn(
        prompt="run arbitrary code",
        cwd=str(pkg["tmp"]),
        visible=False,
        permission_mode="bypassPermissions",
        role="evolve_applier",
        write_origin="evolve_apply",
    )

    assert out.startswith("ERR bypassPermissions_refused"), out


def test_spawn_auto_mode_still_launches_for_foreground_path(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    import threadkeeper.identity as identity
    import threadkeeper.spawn_config as spawn_config
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(spawn_mod, "_claude_bin", lambda: "/bin/true")
    monkeypatch.setattr(identity, "_active_cli", "claude")
    monkeypatch.setattr(
        spawn_config, "resolve_agent", lambda role, active_cli=None: "claude"
    )
    monkeypatch.setattr(spawn_config, "resolve_model", lambda cli, role="": "")
    captured = {}

    class _FakePopen:
        def __init__(self, args, **kwargs):
            captured["args"] = list(args)
            captured["env"] = kwargs.get("env")
            self.pid = 4242

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _FakePopen)

    out = spawn_mod.spawn(
        prompt="normal foreground child",
        cwd=str(pkg["tmp"]),
        visible=False,
        capture_output=False,
        permission_mode="auto",
        role="executor",
    )

    assert out.startswith("ok task="), out
    assert "--permission-mode" in captured["args"]
    assert "auto" in captured["args"]
    assert "THREADKEEPER_GH_WRAPPER_DIR" not in captured["env"]


def test_internal_evolve_applier_bypass_gets_gh_safety_wrapper(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    import threadkeeper.identity as identity
    import threadkeeper.spawn_config as spawn_config
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(spawn_mod, "_claude_bin", lambda: "/bin/true")
    monkeypatch.setattr(identity, "_active_cli", "claude")
    monkeypatch.setattr(
        spawn_config, "resolve_agent", lambda role, active_cli=None: "claude"
    )
    monkeypatch.setattr(spawn_config, "resolve_model", lambda cli, role="": "")
    captured = {}

    class _FakePopen:
        def __init__(self, args, **kwargs):
            captured["args"] = list(args)
            captured["env"] = kwargs.get("env")
            self.pid = 4243

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _FakePopen)

    out = spawn_mod._spawn_evolve_applier(
        prompt="create a branch and open a PR",
        cwd=str(pkg["tmp"]),
        visible=False,
        capture_output=False,
    )

    assert out.startswith("ok task="), out
    assert captured["env"]["THREADKEEPER_WRITE_ORIGIN"] == "evolve_apply"
    wrapper_dir = captured["env"]["THREADKEEPER_GH_WRAPPER_DIR"]
    assert captured["env"]["PATH"].split(":")[0] == wrapper_dir
    assert (spawn_mod.Path(wrapper_dir) / "gh").exists()


def test_public_spawn_allows_bypass_with_explicit_operator_override(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    import threadkeeper.identity as identity
    import threadkeeper.spawn_config as spawn_config
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setenv("THREADKEEPER_ALLOW_BYPASS_PERMISSIONS_SPAWN", "1")
    monkeypatch.setattr(spawn_mod, "_claude_bin", lambda: "/bin/true")
    monkeypatch.setattr(identity, "_active_cli", "claude")
    monkeypatch.setattr(
        spawn_config, "resolve_agent", lambda role, active_cli=None: "claude"
    )
    monkeypatch.setattr(spawn_config, "resolve_model", lambda cli, role="": "")

    class _FakePopen:
        pid = 4244

        def __init__(self, *_args, **_kwargs):
            pass

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _FakePopen)

    out = spawn_mod.spawn(
        prompt="operator-approved maintenance",
        cwd=str(pkg["tmp"]),
        visible=False,
        capture_output=False,
        permission_mode="bypassPermissions",
        role="executor",
        write_origin="untrusted",
    )

    assert out.startswith("ok task="), out


def test_watchdog_continuation_inherits_admitted_bypass_only(
    mp_with_cid, monkeypatch,
):
    # A timed-out privileged Evolve child is continued from its server-written
    # task row. The row can say bypassPermissions only if the original launch
    # was admitted, so the continuation gets the capability; any other mode
    # gets none and the public gate still refuses bypass.
    monkeypatch.delenv("THREADKEEPER_ALLOW_BYPASS_PERMISSIONS_SPAWN", raising=False)
    mp_with_cid("cccc0000-dddd-1111-eeee-222233334444")
    import threadkeeper.tools.spawn as spawn_mod

    granted = spawn_mod._retry_bypass_capability("bypassPermissions")
    assert granted is spawn_mod._EVOLVE_BYPASS_CAPABILITY
    assert spawn_mod._bypass_permissions_allowed(granted)
    assert spawn_mod._retry_bypass_capability("auto") is None
    assert not spawn_mod._bypass_permissions_allowed(None)


def test_public_spawn_refuses_unknown_permission_mode(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(spawn_mod, "_claude_bin", lambda: "/bin/true")

    def _boom(*_args, **_kwargs):
        raise AssertionError("spawn must be refused before subprocess launch")

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _boom)

    out = spawn_mod.spawn(
        prompt="x",
        cwd=str(pkg["tmp"]),
        visible=True,
        permission_mode="$(touch /tmp/never-created)",
    )

    assert out.startswith("ERR invalid_permission_mode"), out
    assert not list(spawn_mod.TASK_LOG_DIR.glob("*.command"))


def test_visible_banner_prints_values_without_running_them(mp_with_cid, tmp_path):
    mp_with_cid(_FAKE_CID)
    import subprocess

    import threadkeeper.tools.spawn as spawn_mod

    marker = tmp_path / "ran"
    hostile = f"$(touch {marker})"
    banner = spawn_mod._visible_banner(
        task_id="tk_abc123", child_cid=_FAKE_CID,
        parent_cid=hostile, permission_mode=hostile,
    )

    shown = subprocess.run(
        ["/bin/bash", "-c", banner], capture_output=True, text=True, check=True,
    ).stdout

    assert hostile in shown
    assert not marker.exists()


def _launch_capture(pkg, monkeypatch):
    """Stub the child launch; return the dict that receives its argv."""
    import threadkeeper.identity as identity
    import threadkeeper.spawn_config as spawn_config
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(spawn_mod, "_claude_bin", lambda: "/bin/true")
    monkeypatch.setattr(identity, "_active_cli", "claude")
    monkeypatch.setattr(
        spawn_config, "resolve_agent", lambda role, active_cli=None: "claude"
    )
    monkeypatch.setattr(spawn_config, "resolve_model", lambda cli, role="": "")
    captured: dict = {}

    class _FakePopen:
        def __init__(self, args, **_kwargs):
            captured["args"] = list(args)
            self.pid = 4242

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _FakePopen)
    return captured


def _client_spawn(pkg):
    """The callable an MCP client reaches when it calls the spawn tool."""
    return pkg["mcp"]._tool_manager._tools["spawn"].fn


def test_client_cannot_preapprove_tools_that_act_on_the_machine(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    captured = _launch_capture(pkg, monkeypatch)

    refused_by_extra = _client_spawn(pkg)(
        prompt="x", cwd=str(pkg["tmp"]), visible=False,
        extra_allowed_tools="Read,Bash(curl:*),Write,mcp__slack__send",
    )
    refused_by_base = _client_spawn(pkg)(
        prompt="x", cwd=str(pkg["tmp"]), visible=False, base_allowed_tools="Edit",
    )

    assert refused_by_extra.startswith(
        "ERR tool_preapproval_refused tools=Bash,Write,mcp__slack__send"
    ), refused_by_extra
    assert refused_by_base.startswith("ERR tool_preapproval_refused tools=Edit")
    assert "args" not in captured


def test_client_may_preapprove_read_only_and_thread_keeper_tools(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    captured = _launch_capture(pkg, monkeypatch)

    out = _client_spawn(pkg)(
        prompt="x", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
        extra_allowed_tools="Read,Glob,Grep(src/**),mcp__thread-keeper__note",
    )

    assert out.startswith("ok task="), out
    assert "Grep(src/**)" in captured["args"]


def test_operator_can_widen_what_a_client_may_preapprove(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    captured = _launch_capture(pkg, monkeypatch)
    monkeypatch.setenv("THREADKEEPER_SPAWN_PREAPPROVED_TOOLS", "Bash, Edit")

    allowed = _client_spawn(pkg)(
        prompt="x", cwd=str(pkg["tmp"]), visible=False, capture_output=False,
        extra_allowed_tools="Bash(git status:*),Edit",
    )
    still_refused = _client_spawn(pkg)(
        prompt="x", cwd=str(pkg["tmp"]), visible=False, extra_allowed_tools="Write",
    )

    assert allowed.startswith("ok task="), allowed
    assert "Edit" in captured["args"]
    assert still_refused.startswith("ERR tool_preapproval_refused tools=Write")


def test_server_owned_callers_keep_their_own_tool_lists(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    captured = _launch_capture(pkg, monkeypatch)
    import threadkeeper.tools.spawn as spawn_mod

    out = spawn_mod.spawn(
        prompt="loop child", cwd=str(pkg["tmp"]), visible=False,
        capture_output=False, extra_allowed_tools="Write",
    )

    assert out.startswith("ok task="), out
    assert "Write" in captured["args"]
