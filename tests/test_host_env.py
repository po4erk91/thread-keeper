# tests/test_host_env.py
"""ensure_host_running() must not let a spawned review child's env markers
leak into the detached daemon-host process (Task 8 fix #1). Left unsanitized,
an inherited THREADKEEPER_SPAWNED_CHILD=1 / non-foreground WRITE_ORIGIN would
make config.BACKGROUND_DAEMONS_ALLOWED false in the host too, so ~13 of its 18
daemon starters would self-gate off — a loop-less zombie host that still binds
the embed socket and heartbeats (looks alive, holds the election lock)."""
from __future__ import annotations
import sys, importlib, uuid
from pathlib import Path


def _reimport(monkeypatch, tmp_path, **env_overrides):
    for key in (
        "THREADKEEPER_ROLE",
        "THREADKEEPER_SPAWNED_CHILD",
        "THREADKEEPER_WRITE_ORIGIN",
    ):
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / "empty.env"
    env_file.touch()
    env = {"THREADKEEPER_DB": str(tmp_path / "db.sqlite"),
           "THREADKEEPER_ENV_FILE": str(env_file),
           "THREADKEEPER_DAEMON_HOST": "1",
           "THREADKEEPER_DISABLE_BG_DAEMONS": "1"}
    env.update(env_overrides)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    for name in [m for m in list(sys.modules) if m.startswith("threadkeeper")]:
        del sys.modules[name]
    importlib.import_module("threadkeeper.server")
    return importlib.import_module("threadkeeper.host")


def test_ensure_host_running_sanitizes_spawned_child_env(monkeypatch, tmp_path):
    # Simulate a spawned review child (a background_review evolve/curator
    # fork, carrying THREADKEEPER_SPAWNED_CHILD=1 + a non-foreground
    # WRITE_ORIGIN) being the first process to call ensure_host_running().
    host = _reimport(
        monkeypatch, tmp_path,
        THREADKEEPER_SPAWNED_CHILD="1",
        THREADKEEPER_WRITE_ORIGIN="background_review",
    )
    # The test env keeps THREADKEEPER_DISABLE_BG_DAEMONS=1 so the import stays
    # quiet; clear the derived flag and the temp-dir DB guard so
    # ensure_host_running() reaches the spawn whose env this test is about.
    monkeypatch.setattr(host.config, "DISABLE_BG_DAEMONS", False)
    monkeypatch.setattr(host, "_db_is_disposable", lambda: False)
    monkeypatch.setattr(host, "_host_alive", lambda: False)

    captured: dict = {}

    def fake_popen(args, **kwargs):
        captured["env"] = kwargs.get("env")
        return None

    monkeypatch.setattr(host.subprocess, "Popen", fake_popen)

    assert host.ensure_host_running() is True
    env = captured.get("env")
    assert env is not None
    assert "THREADKEEPER_SPAWNED_CHILD" not in env
    assert env.get("THREADKEEPER_WRITE_ORIGIN") == "foreground"
    assert env.get("THREADKEEPER_ROLE") == "host"


def test_ensure_host_running_skips_when_daemons_disabled(monkeypatch, tmp_path):
    """An explicit operator pause must not spawn a (loop-less) host.

    The spawned-host env sanitization below deliberately clears
    THREADKEEPER_DISABLE_BG_DAEMONS for the child, so the pause gate has to
    fire before the spawn — otherwise the menu-bar power button would be a
    no-op under daemon-host mode."""
    host = _reimport(monkeypatch, tmp_path)
    assert host.config.DISABLE_BG_DAEMONS is True  # from the test env
    monkeypatch.setattr(host, "_host_alive", lambda: False)

    def _boom(*args, **kwargs):
        raise AssertionError("paused install must not spawn a host")

    monkeypatch.setattr(host.subprocess, "Popen", _boom)

    assert host.ensure_host_running() is False


def test_ensure_host_running_never_spawns_a_host_for_a_temp_db(
    monkeypatch, tmp_path,
):
    """A test or eval process on a throwaway DB must not leave a live host.

    The spawned host drops the daemon gates on purpose and reads
    ~/.threadkeeper/.env, so a host spawned for a temp-dir DB runs every
    loop — GitHub writes and LLM children included — against that DB until
    someone kills it, long after the run deleted its directory."""
    host = _reimport(monkeypatch, tmp_path)
    monkeypatch.setattr(host.config, "DISABLE_BG_DAEMONS", False)
    monkeypatch.setattr(host, "_host_alive", lambda: False)

    def _boom(*args, **kwargs):
        raise AssertionError("a temp-dir DB must never spawn a detached host")

    monkeypatch.setattr(host.subprocess, "Popen", _boom)

    assert host.ensure_host_running() is False


def test_only_a_db_under_a_temp_dir_is_disposable(monkeypatch, tmp_path):
    host = _reimport(monkeypatch, tmp_path)

    assert host._db_is_disposable() is True
    monkeypatch.setattr(host.config, "DB_PATH", Path("/tmp/tk-run/db.sqlite"))
    assert host._db_is_disposable() is True
    monkeypatch.setattr(
        host.config, "DB_PATH", Path("/srv/threadkeeper/db.sqlite"),
    )
    assert host._db_is_disposable() is False


_CHILD_CID = "11111111-2222-3333-4444-555555555555"
_PER_CHILD_IDENTITY = {
    "THREADKEEPER_CURATOR_PASS_ID": "20261012T101949",
    "THREADKEEPER_CURATOR_SNAPSHOT_DIR": "/tmp/curator-snapshot",
    "THREADKEEPER_MODEL_ROUTER_PASS_ID": "mr-1-abc123",
    "THREADKEEPER_EGRESS_CONSUMER": "codex",
}


def _host_spawn_env(monkeypatch, tmp_path, **env_overrides):
    host = _reimport(monkeypatch, tmp_path, **env_overrides)
    monkeypatch.setattr(host.config, "DISABLE_BG_DAEMONS", False)
    monkeypatch.setattr(host, "_db_is_disposable", lambda: False)
    monkeypatch.setattr(host, "_host_alive", lambda: False)
    captured: dict = {}
    monkeypatch.setattr(host.subprocess, "Popen",
                        lambda args, **kwargs: captured.setdefault("env", kwargs["env"]))
    assert host.ensure_host_running() is True
    return captured["env"]


def test_ensure_host_running_drops_per_child_identity(monkeypatch, tmp_path):
    # A curator or router child's thin MCP server can be the process that
    # spawns the host; its pass identity must not become the host's default.
    env = _host_spawn_env(monkeypatch, tmp_path, **_PER_CHILD_IDENTITY)
    leaked = sorted(key for key in _PER_CHILD_IDENTITY if key in env)
    assert leaked == []
    assert env["THREADKEEPER_DB"] == str(tmp_path / "db.sqlite")


def test_ensure_host_running_gives_the_host_its_own_cid(monkeypatch, tmp_path):
    env = _host_spawn_env(monkeypatch, tmp_path, THREADKEEPER_FORCE_CID=_CHILD_CID)
    host_cid = env["THREADKEEPER_FORCE_CID"]
    assert host_cid != _CHILD_CID
    assert uuid.UUID(host_cid).version == 4



def _write_env_file(tmp_path, body: str) -> str:
    env_file = tmp_path / "shared.env"
    env_file.write_text(body)
    return str(env_file)


def test_host_takes_a_knob_from_the_env_file_not_from_the_spawning_client(
    monkeypatch, tmp_path,
):
    # One client's env block says weekly, the shared env-file says 3 hours.
    # The host serves every client, so the shared file must decide.
    env_file = _write_env_file(
        tmp_path, "THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S=10800\n",
    )
    env = _host_spawn_env(
        monkeypatch, tmp_path,
        THREADKEEPER_ENV_FILE=env_file,
        THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S="604800",
    )
    assert "THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S" not in env
    assert env["THREADKEEPER_ENV_FILE"] == env_file


def test_host_keeps_client_knobs_the_env_file_does_not_set(
    monkeypatch, tmp_path,
):
    env_file = _write_env_file(tmp_path, "THREADKEEPER_CURATOR_INTERVAL_S=\n")
    env = _host_spawn_env(
        monkeypatch, tmp_path,
        THREADKEEPER_ENV_FILE=env_file,
        THREADKEEPER_CURATOR_INTERVAL_S="604800",
        THREADKEEPER_SHADOW_REVIEW_MIN_CHARS="1500",
    )
    # An empty value in the file is ignored by Settings, so it sets nothing.
    assert env["THREADKEEPER_CURATOR_INTERVAL_S"] == "604800"
    assert env["THREADKEEPER_SHADOW_REVIEW_MIN_CHARS"] == "1500"


def test_host_opens_the_database_of_the_session_that_spawned_it(
    monkeypatch, tmp_path,
):
    env_file = _write_env_file(
        tmp_path, "THREADKEEPER_DB=/srv/threadkeeper/other.sqlite\n",
    )
    env = _host_spawn_env(
        monkeypatch, tmp_path, THREADKEEPER_ENV_FILE=env_file,
    )
    assert env["THREADKEEPER_DB"] == str(tmp_path / "db.sqlite")
