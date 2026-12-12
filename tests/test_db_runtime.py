"""Connection-role and short write-transaction contracts."""
from __future__ import annotations

import sqlite3
import threading
import time

import pytest


def test_get_db_reuses_process_bootstrap(fresh_mp, monkeypatch):
    db = fresh_mp["db"]
    first = db.get_db()
    first.close()

    def _unexpected(*_args, **_kwargs):
        raise AssertionError("ordinary connection repeated bootstrap work")

    monkeypatch.setattr(db, "_ensure_schema", _unexpected)
    monkeypatch.setattr(db, "_execute_startup_pragma", _unexpected)
    second = db.get_db()
    try:
        assert second.execute("SELECT 1").fetchone()[0] == 1
    finally:
        second.close()


def test_managed_evolve_checkout_cannot_open_colocated_db(
    fresh_mp, monkeypatch, tmp_path
):
    db = fresh_mp["db"]
    state_dir = tmp_path / "guarded-state"
    managed_root = state_dir / "evolve-repo"
    monkeypatch.setattr(db, "DB_PATH", state_dir / "db.sqlite")
    monkeypatch.setattr(
        db,
        "__file__",
        str(managed_root / "threadkeeper" / "db.py"),
    )
    db._BOOTSTRAPPED = False

    with pytest.raises(RuntimeError, match="managed evolve checkout"):
        db.bootstrap_db()

    assert not db.DB_PATH.exists()


def test_read_db_is_query_only_and_closes(fresh_mp):
    db = fresh_mp["db"]
    with db.read_db() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute(
                "INSERT INTO style(key, value, updated_at) VALUES ('x','y',1)"
            )
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")


def test_run_write_retries_at_transaction_boundary(fresh_mp):
    db = fresh_mp["db"]
    seed = db.get_db()
    seed.close()

    holder = sqlite3.connect(str(fresh_mp["config"].DB_PATH), isolation_level=None)
    holder.execute("PRAGMA journal_mode=WAL")
    holder.execute("BEGIN IMMEDIATE")

    result: list[str] = []
    errors: list[BaseException] = []

    def _worker() -> None:
        try:
            out = db.run_write(
                "runtime-test",
                lambda conn: conn.execute(
                    "INSERT INTO style(key, value, updated_at) VALUES ('retry','ok',1)"
                ).rowcount,
                deadline_s=3.0,
            )
            result.append(str(out))
        except BaseException as exc:  # noqa: BLE001 — surface thread failure
            errors.append(exc)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    time.sleep(0.4)  # at least one 250ms busy slice must expire
    assert thread.is_alive()
    holder.commit()
    holder.close()
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert errors == []
    assert result == ["1"]
    conn = db.get_db()
    try:
        assert conn.execute(
            "SELECT value FROM style WHERE key='retry'"
        ).fetchone()[0] == "ok"
    finally:
        conn.close()


def test_run_write_rolls_back_callback_failure(fresh_mp):
    db = fresh_mp["db"]

    def _broken(conn):
        conn.execute(
            "INSERT INTO style(key, value, updated_at) VALUES ('broken','x',1)"
        )
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError, match="stop"):
        db.run_write("broken-test", _broken)

    conn = db.get_db()
    try:
        assert conn.execute(
            "SELECT 1 FROM style WHERE key='broken'"
        ).fetchone() is None
    finally:
        conn.close()


def _git(repo, *args):
    import subprocess
    subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True,
    )


@pytest.fixture
def guard_checkout(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.invalid")
    (repo / "threadkeeper").mkdir()
    (repo / "threadkeeper" / "db.py").write_text("# base\n")
    (repo / "pyproject.toml").write_text("[project]\nname = 'threadkeeper'\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


@pytest.mark.parametrize("worktree", [False, True])
@pytest.mark.parametrize("change", ["commit", "modified"])
@pytest.mark.parametrize("entry", ["bootstrap_db", "get_db", "read_db", "proposal_db", "run_write"])
def test_unsafe_checkout_refuses_shared_db_before_side_effects(
    fresh_mp, monkeypatch, tmp_path, guard_checkout, worktree, change, entry
):
    repo = guard_checkout
    if worktree:
        repo = tmp_path / "task"
        _git(guard_checkout, "worktree", "add", "-qb", "task", str(repo))
    (repo / "threadkeeper" / "db.py").write_text("# changed\n")
    if change == "commit":
        _git(repo, "commit", "-qam", "unmerged")
    db = fresh_mp["db"]
    shared = tmp_path / "shared" / "db.sqlite"
    monkeypatch.setattr(db, "DB_PATH", shared)
    monkeypatch.setattr(db, "__file__", str(repo / "threadkeeper" / "db.py"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config_dir = tmp_path / "home" / ".threadkeeper"
    config_dir.mkdir(parents=True)
    (config_dir / ".env").write_text(f"THREADKEEPER_DB={shared}\n")
    db._BOOTSTRAPPED = False
    with pytest.raises(RuntimeError, match="isolated"):
        if entry in ("read_db", "proposal_db"):
            with getattr(db, entry)():
                pass
        elif entry == "run_write":
            db.run_write("guard-test", lambda conn: None)
        else:
            getattr(db, entry)()
    assert not shared.parent.exists()


def test_unsafe_checkout_rejects_shared_database_alias_without_mutation(
    fresh_mp, monkeypatch, tmp_path, guard_checkout
):
    db = fresh_mp["db"]
    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    shared = tmp_path / "shared" / "db.sqlite"
    shared.parent.mkdir()
    with sqlite3.connect(shared) as conn:
        conn.execute("PRAGMA user_version=1")
    before = (shared.read_bytes(), shared.stat().st_mode, shared.stat().st_mtime_ns)
    alias = tmp_path / "alias"
    alias.symlink_to(shared.parent, target_is_directory=True)
    home = tmp_path / "home" / ".threadkeeper"
    home.mkdir(parents=True)
    (home / ".env").write_text(f"THREADKEEPER_DB={shared}\n")
    monkeypatch.setenv("HOME", str(home.parent))
    monkeypatch.setattr(db, "DB_PATH", alias / "db.sqlite")
    monkeypatch.setattr(db, "__file__", str(guard_checkout / "threadkeeper" / "db.py"))
    with pytest.raises(RuntimeError, match="isolated"):
        db.bootstrap_db(force=True)
    assert (shared.read_bytes(), shared.stat().st_mode, shared.stat().st_mtime_ns) == before
    assert sorted(p.name for p in shared.parent.iterdir()) == ["db.sqlite"]


def test_merged_checkout_and_disposable_database_remain_usable(
    fresh_mp, monkeypatch, tmp_path, guard_checkout
):
    db = fresh_mp["db"]
    home = tmp_path / "home" / ".threadkeeper"
    home.mkdir(parents=True)
    shared = home / "db.sqlite"
    monkeypatch.setenv("HOME", str(home.parent))
    monkeypatch.setattr(db, "__file__", str(guard_checkout / "threadkeeper" / "db.py"))
    monkeypatch.setattr(db, "DB_PATH", shared)
    db._BOOTSTRAPPED = False
    db.bootstrap_db()
    assert shared.exists()
    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    disposable = tmp_path / "disposable" / "db.sqlite"
    disposable.parent.mkdir()
    monkeypatch.setattr(db, "DB_PATH", disposable)
    db.bootstrap_db(force=True)
    assert disposable.exists()


def test_refusal_precedes_config_import_side_effects(tmp_path, guard_checkout):
    import os
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    package = Path(__file__).resolve().parents[1] / "threadkeeper"
    shutil.copytree(package, guard_checkout / "threadkeeper", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    _git(guard_checkout, "add", ".")
    _git(guard_checkout, "commit", "-qm", "package")
    _git(guard_checkout, "update-ref", "refs/remotes/origin/main", "HEAD")
    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    home = tmp_path
    state = home / ".threadkeeper"
    state.mkdir(parents=True)
    env_file = state / ".env"
    shared = state / "db.sqlite"
    env_file.write_text(f"THREADKEEPER_DB={shared}\n")
    state.chmod(0o755)
    env_file.chmod(0o644)
    env = os.environ.copy()
    env.update(HOME=str(home), PYTHONPATH=str(guard_checkout),
               THREADKEEPER_DB=str(shared), THREADKEEPER_ENV_FILE=str(env_file))
    result = subprocess.run([sys.executable, "-c", "import threadkeeper.config"],
                            cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert "isolated disposable database" in result.stderr
    assert str(home) not in result.stderr
    assert "Traceback" not in result.stderr
    assert not shared.exists()
    assert state.stat().st_mode & 0o777 == 0o755
    assert env_file.stat().st_mode & 0o777 == 0o644


def test_maintenance_paths_reject_shared_alias(fresh_mp, monkeypatch, tmp_path, guard_checkout):
    from threadkeeper import backup, semantic_bundle, storage

    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    home = tmp_path / "home"
    state = home / ".threadkeeper"
    state.mkdir(parents=True)
    shared = state / "db.sqlite"
    with sqlite3.connect(shared) as conn:
        conn.execute("PRAGMA user_version=1")
    alias = tmp_path / "hardlink.sqlite"
    import os
    os.link(shared, alias)
    monkeypatch.setenv("HOME", str(home))
    for module in (backup, semantic_bundle, storage):
        monkeypatch.setattr(module, "__file__", str(guard_checkout / "threadkeeper" / "db.py"))
    before = shared.read_bytes()
    with pytest.raises(RuntimeError, match="isolated"):
        backup.restore_backup(tmp_path / "missing", destination=alias)
    with pytest.raises(RuntimeError, match="isolated"):
        storage.connect(alias, profile="sqlite")
    with pytest.raises(RuntimeError, match="isolated"):
        with semantic_bundle._destination_connection(alias):
            pass
    assert shared.read_bytes() == before
    assert sorted(p.name for p in state.iterdir()) == ["db.sqlite"]


def test_unsafe_checkout_requires_explicit_isolation_for_custom_target(
    fresh_mp, monkeypatch, tmp_path, guard_checkout
):
    db = fresh_mp["db"]
    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    monkeypatch.setattr(db, "__file__", str(guard_checkout / "threadkeeper" / "db.py"))
    target = tmp_path / "custom" / "db.sqlite"
    monkeypatch.setattr(db, "DB_PATH", target)
    monkeypatch.delenv("THREADKEEPER_ISOLATED_DB", raising=False)
    with pytest.raises(RuntimeError, match="isolated"):
        db.bootstrap_db(force=True)
    assert not target.parent.exists()
    target.parent.mkdir()
    monkeypatch.setenv("THREADKEEPER_ISOLATED_DB", "1")
    db.bootstrap_db(force=True)
    assert target.exists()


def test_reload_refuses_shared_db_before_permission_changes(
    fresh_mp, monkeypatch, tmp_path, guard_checkout
):
    config = fresh_mp["config"]
    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    home = tmp_path / "home"
    state = home / ".threadkeeper"
    state.mkdir(parents=True)
    shared = state / "db.sqlite"
    shared.write_bytes(b"not a sqlite database")
    shared.chmod(0o644)
    before_settings = config.settings
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(config, "__file__", str(guard_checkout / "threadkeeper" / "config.py"))
    with pytest.raises(RuntimeError, match="isolated"):
        config.reload_settings(env={"THREADKEEPER_DB": str(shared)})
    assert config.settings is before_settings
    assert config.os.environ["THREADKEEPER_DB"] == str(before_settings.db)
    assert shared.stat().st_mode & 0o777 == 0o644


def test_exit_recorder_refuses_shared_database(fresh_mp, monkeypatch, tmp_path, guard_checkout):
    from threadkeeper import _spawn_wrap

    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    home = tmp_path / "home"
    state = home / ".threadkeeper"
    state.mkdir(parents=True)
    shared = state / "db.sqlite"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(_spawn_wrap, "__file__", str(guard_checkout / "threadkeeper" / "_spawn_wrap.py"))
    _spawn_wrap._record(str(shared), "test", 0)
    assert not shared.exists()


def test_missing_base_or_untracked_file_refuses_shared_db(fresh_mp, monkeypatch, tmp_path, guard_checkout):
    from threadkeeper.source_guard import guard_shared_database

    shared = tmp_path / "home" / ".threadkeeper" / "db.sqlite"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    package = str(guard_checkout / "threadkeeper" / "db.py")
    _git(guard_checkout, "update-ref", "-d", "refs/remotes/origin/main")
    with pytest.raises(RuntimeError, match="isolated"):
        guard_shared_database(shared, package)
    _git(guard_checkout, "update-ref", "refs/remotes/origin/main", "HEAD")
    (guard_checkout / "threadkeeper" / "new.py").write_text("# untracked\n")
    with pytest.raises(RuntimeError, match="isolated"):
        guard_shared_database(shared, package)
    assert not shared.parent.exists()


def test_installed_package_without_git_metadata_can_use_shared_path(fresh_mp, tmp_path, monkeypatch):
    from threadkeeper.source_guard import guard_shared_database

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    package = tmp_path / "site-packages" / "threadkeeper" / "db.py"
    guard_shared_database(tmp_path / "home" / ".threadkeeper" / "db.sqlite", str(package))


def test_selected_env_file_alias_is_shared_even_with_isolation_flag(
    fresh_mp, monkeypatch, tmp_path, guard_checkout
):
    from threadkeeper.source_guard import guard_shared_database

    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    configured = tmp_path / "configured" / "db.sqlite"
    env_file = tmp_path / "custom.env"
    env_file.write_text(f"THREADKEEPER_DB={configured}\n")
    alias = tmp_path / "alias"
    alias.symlink_to(configured.parent, target_is_directory=True)
    with pytest.raises(RuntimeError, match="isolated"):
        guard_shared_database(alias / "db.sqlite", str(guard_checkout / "threadkeeper" / "db.py"), str(env_file))
    assert not configured.parent.exists()


def test_dashboard_and_default_backup_recheck_shared_target(
    fresh_mp, monkeypatch, tmp_path, guard_checkout
):
    from threadkeeper import backup, dashboard_app

    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    home = tmp_path / "home"
    state = home / ".threadkeeper"
    state.mkdir(parents=True)
    shared = state / "db.sqlite"
    with sqlite3.connect(shared) as conn:
        conn.execute("PRAGMA user_version=1")
    before = shared.read_bytes()
    monkeypatch.setenv("HOME", str(home))
    for module in (backup, dashboard_app):
        monkeypatch.setattr(module, "__file__", str(guard_checkout / "threadkeeper" / "db.py"))
    monkeypatch.setattr(dashboard_app, "DB_PATH", shared)
    monkeypatch.setattr(fresh_mp["config"], "DB_PATH", shared)
    with pytest.raises(RuntimeError, match="isolated"):
        with dashboard_app._read_existing_db():
            pass
    with pytest.raises(RuntimeError, match="isolated"):
        backup.create_backup(tmp_path / "backup.sqlite")
    assert shared.read_bytes() == before
    assert sorted(p.name for p in state.iterdir()) == ["db.sqlite"]


def test_source_marker_removal_cannot_bypass_guard(fresh_mp, monkeypatch, tmp_path, guard_checkout):
    from threadkeeper.source_guard import guard_shared_database

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    shared = home / ".threadkeeper" / "db.sqlite"
    package = str(guard_checkout / "threadkeeper" / "db.py")
    project_file = guard_checkout / "pyproject.toml"
    contents = project_file.read_text()
    project_file.unlink()
    with pytest.raises(RuntimeError, match="isolated"):
        guard_shared_database(shared, package)
    project_file.write_text(contents)
    (guard_checkout / ".git").rename(guard_checkout / ".git-unavailable")
    with pytest.raises(RuntimeError, match="isolated"):
        guard_shared_database(shared, package)
    assert not shared.parent.exists()


def test_storage_cli_refusal_does_not_print_private_paths(
    fresh_mp, monkeypatch, tmp_path, guard_checkout, capsys
):
    from threadkeeper import storage

    (guard_checkout / "threadkeeper" / "db.py").write_text("# modified\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(storage, "__file__", str(guard_checkout / "threadkeeper" / "storage.py"))
    shared = tmp_path / ".threadkeeper" / "db.sqlite"
    assert storage.main(["integrity-check", "--db", str(shared)]) == 1
    output = capsys.readouterr().out
    assert "isolated disposable database" in output
    assert str(tmp_path) not in output
