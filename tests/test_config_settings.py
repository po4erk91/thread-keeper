"""Task 2 tests: pydantic-settings Settings class in config.py.

Uses importlib.reload so each test can set/clear env before re-importing.
"""
import importlib
import logging
import os
import sqlite3
import tempfile
from pathlib import Path

import pytest


def _fresh_config(monkeypatch, env=None, env_file=None):
    """Reload threadkeeper.config with a clean env slate."""
    for k in list(os.environ):
        if k.startswith("THREADKEEPER_") or k in (
            "CLAUDE_SKILLS_DIR",
            "CLAUDE_PROJECTS_DIR",
        ):
            monkeypatch.delenv(k, raising=False)
    if env_file:
        monkeypatch.setenv("THREADKEEPER_ENV_FILE", env_file)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    from threadkeeper import source_guard
    monkeypatch.setattr(source_guard, "_verified_merged_checkout", lambda root: True)
    import threadkeeper.config as c
    return importlib.reload(c)


def test_defaults_match(monkeypatch):
    c = _fresh_config(monkeypatch)
    assert c.MEMORY_NUDGE_INTERVAL == 10
    assert c.SKILL_NUDGE_INTERVAL == 10
    assert c.BRIEF_LEAN is False
    assert c.SPAWN_BUDGET_MB == 3072
    assert c.SPAWN_TOKEN_BUDGET == 0
    assert c.SPAWN_COST_BUDGET_USD == 0.0
    assert c.SPAWN_TIMEOUT_RETRY_LIMIT == 3
    assert c.SPAWN_TIMEOUT_RETRY_DELAY_S == 0.0
    assert c.AUTO_UPDATE_INTERVAL_S == 86400
    assert c.AUTO_UPDATE_RESTART is True
    assert c.AUTO_UPDATE_SETUP == "check"
    assert c.OTEL_ENABLED is False
    assert c.OTEL_ENDPOINT == ""
    assert c.OTEL_EXPORT_QUEUE_SIZE == 256
    assert c.RETENTION_INTERVAL_S == 0.0
    assert c.DIALOG_RETENTION_DAYS == 0.0
    assert c.TASK_RETENTION_DAYS == 30
    assert c.SIGNAL_RETENTION_DAYS == 0.0
    assert c.EVENTS_RETENTION_DAYS == 0.0
    assert c.PROBE_RESULT_RETENTION_DAYS == 0.0
    assert c.RETENTION_WAL_CHECKPOINT is False
    assert c.RETENTION_VACUUM_AFTER_ROWS == 0
    assert c.AUTO_UPDATE_VERIFY_PROVENANCE is True
    assert c.AUTO_UPDATE_PYPI_BASE_URL == "https://pypi.org"
    assert c.AUTO_UPDATE_EXPECTED_PUBLISHER_REPOSITORY == "po4erk91/thread-keeper"
    assert c.AUTO_UPDATE_EXPECTED_PUBLISHER_WORKFLOW == "publish.yml"
    assert c.AUTO_UPDATE_EXPECTED_PUBLISHER_ENVIRONMENT == "pypi"
    assert c.EMBED_REVISION == c.DEFAULT_FASTEMBED_EMBED_REVISION
    assert c.EMBED_LOCAL_FILES_ONLY is False
    assert c.EMBED_CACHE_DIR == Path.home() / ".cache" / "huggingface" / "hub"
    assert c.SKILL_UPDATE_INTERVAL_S == 302400
    assert c.SKILL_UPDATE_INFER_SOURCES is True
    assert c.CURATOR_SNAPSHOT_RETENTION == 10
    assert c.LEARNING_LOOP_SKILL_CREATE_LIMIT == 2
    assert str(c.DB_PATH).endswith("/.threadkeeper/db.sqlite")
    assert c.TASK_LOG_DIR == Path.home() / ".threadkeeper" / "tasks"


def test_env_overrides_default(monkeypatch):
    c = _fresh_config(monkeypatch, env={"THREADKEEPER_MEMORY_NUDGE_INTERVAL": "3"})
    assert c.MEMORY_NUDGE_INTERVAL == 3


def test_embed_revision_is_backend_pinned_and_configurable(monkeypatch):
    c = _fresh_config(monkeypatch, env={
        "THREADKEEPER_EMBED_BACKEND": "sentence-transformers",
    })
    assert c.EMBED_REVISION == c.DEFAULT_SENTENCE_TRANSFORMERS_EMBED_REVISION

    c = _fresh_config(monkeypatch, env={
        "THREADKEEPER_EMBED_REVISION": "custom-snapshot",
        "THREADKEEPER_EMBED_LOCAL_FILES_ONLY": "1",
        "THREADKEEPER_EMBED_CACHE_DIR": "/tmp/pinned-model-cache",
    })
    assert c.EMBED_REVISION == "custom-snapshot"
    assert c.EMBED_LOCAL_FILES_ONLY is True
    assert c.EMBED_CACHE_DIR == Path("/tmp/pinned-model-cache")


def test_retention_env_overrides(monkeypatch):
    c = _fresh_config(monkeypatch, env={
        "THREADKEEPER_RETENTION_INTERVAL_S": "3600",
        "THREADKEEPER_DIALOG_RETENTION_DAYS": "90",
        "THREADKEEPER_TASK_RETENTION_DAYS": "14",
        "THREADKEEPER_SIGNAL_RETENTION_DAYS": "7",
        "THREADKEEPER_EVENTS_RETENTION_DAYS": "30",
        "THREADKEEPER_PROBE_RESULT_RETENTION_DAYS": "60",
        "THREADKEEPER_RETENTION_WAL_CHECKPOINT": "1",
        "THREADKEEPER_RETENTION_VACUUM_AFTER_ROWS": "1000",
    })
    assert c.RETENTION_INTERVAL_S == 3600
    assert c.DIALOG_RETENTION_DAYS == 90
    assert c.TASK_RETENTION_DAYS == 14
    assert c.SIGNAL_RETENTION_DAYS == 7
    assert c.EVENTS_RETENTION_DAYS == 30
    assert c.PROBE_RESULT_RETENTION_DAYS == 60
    assert c.RETENTION_WAL_CHECKPOINT is True
    assert c.RETENTION_VACUUM_AFTER_ROWS == 1000


def test_auto_update_setup_mode_normalizes_aliases(monkeypatch):
    c = _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_AUTO_UPDATE_SETUP": "dry-run"},
    )
    assert c.AUTO_UPDATE_SETUP == "check"

    c = _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_AUTO_UPDATE_SETUP": "1"},
    )
    assert c.AUTO_UPDATE_SETUP == "apply"

    c = _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_AUTO_UPDATE_SETUP": "off"},
    )
    assert c.AUTO_UPDATE_SETUP == "skip"


def test_unknown_threadkeeper_env_key_warns(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="threadkeeper.config")
    _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_CURATOR_DESCTRUCTIVE": "0"},
    )
    messages = [
        rec.getMessage()
        for rec in caplog.records
        if rec.name == "threadkeeper.config"
    ]
    assert any("THREADKEEPER_CURATOR_DESCTRUCTIVE" in msg for msg in messages)
    assert any("unknown THREADKEEPER_* env key" in msg for msg in messages)


def test_known_threadkeeper_env_key_does_not_warn(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="threadkeeper.config")
    c = _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_CURATOR_DESTRUCTIVE": "0"},
    )
    assert c.CURATOR_DESTRUCTIVE is False
    assert not [
        rec for rec in caplog.records
        if rec.name == "threadkeeper.config"
        and "unknown THREADKEEPER_* env key" in rec.getMessage()
    ]


def test_dotenv_read_and_env_wins(monkeypatch):
    with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
        f.write("THREADKEEPER_MEMORY_NUDGE_INTERVAL=7\n")
        path = f.name
    c = _fresh_config(monkeypatch, env_file=path)
    assert c.MEMORY_NUDGE_INTERVAL == 7  # from .env
    c2 = _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_MEMORY_NUDGE_INTERVAL": "99"},
        env_file=path,
    )
    assert c2.MEMORY_NUDGE_INTERVAL == 99  # real env beats .env


def test_claude_dir_bare_alias(monkeypatch):
    c = _fresh_config(monkeypatch, env={"CLAUDE_SKILLS_DIR": "/tmp/x"})
    assert str(c.CLAUDE_SKILLS_DIR) == "/tmp/x"


def test_legacy_db_migration_uses_online_backup_for_dirty_wal(
    tmp_path, monkeypatch
):
    c = _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_DB": str(tmp_path / "unused.sqlite")},
    )
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    legacy_db = legacy_dir / "db.sqlite"
    migrated_db = tmp_path / "new" / "db.sqlite"

    writer = sqlite3.connect(str(legacy_db))
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY, body TEXT)")
        writer.execute("INSERT INTO memories (body) VALUES ('committed in wal')")
        writer.commit()

        assert legacy_db.with_name(legacy_db.name + "-wal").exists()
        assert legacy_db.with_name(legacy_db.name + "-shm").exists()

        c._migrate_legacy_db(legacy_db, migrated_db)
    finally:
        writer.close()

    migrated_wal = migrated_db.with_name(migrated_db.name + "-wal")
    migrated_shm = migrated_db.with_name(migrated_db.name + "-shm")
    assert migrated_db.exists()
    assert not migrated_wal.exists()
    assert not migrated_shm.exists()

    with sqlite3.connect(str(migrated_db)) as migrated:
        assert migrated.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        row = migrated.execute("SELECT body FROM memories").fetchone()
    assert row == ("committed in wal",)


def test_bad_type_raises(monkeypatch):
    with pytest.raises(Exception):
        _fresh_config(
            monkeypatch, env={"THREADKEEPER_MEMORY_NUDGE_INTERVAL": "nope"}
        )


def test_all_exported_names_present(monkeypatch):
    """Every name that the package imports from .config must exist as a module attr."""
    c = _fresh_config(monkeypatch)
    required = [
        "AUTO_REVIEW_ENABLED",
        "AUTO_UPDATE_INTERVAL_S",
        "AUTO_UPDATE_EXPECTED_PUBLISHER_ENVIRONMENT",
        "AUTO_UPDATE_EXPECTED_PUBLISHER_REPOSITORY",
        "AUTO_UPDATE_EXPECTED_PUBLISHER_WORKFLOW",
        "AUTO_UPDATE_PYPI_BASE_URL",
        "AUTO_UPDATE_RESTART",
        "AUTO_UPDATE_SETUP",
        "AUTO_UPDATE_TIMEOUT_S",
        "AUTO_UPDATE_VERIFY_PROVENANCE",
        "BACKGROUND_DAEMONS_ALLOWED",
        "BRIEF_LEAN",
        "BRIEF_NO_THREAD_NUDGE",
        "CANDIDATE_REVIEW_INTERVAL_S",
        "CANDIDATE_REVIEW_MIN",
        "LEARNING_LOOP_SKILL_CREATE_LIMIT",
        "CLIENT_LABEL",
        "CLAUDE_PROJECTS_DIR",
        "CLAUDE_SKILLS_DIR",
        "CURATOR_DESTRUCTIVE",
        "CURATOR_INTERVAL_S",
        "CURATOR_MIN_LESSONS",
        "CURATOR_REPORTS_DIR",
        "CURATOR_SNAPSHOT_RETENTION",
        "DB_PATH",
        "DIALECTIC_MAX_NEW_CLAIMS",
        "DIALECTIC_MINE_INTERVAL_S",
        "DIALECTIC_VALIDATE_BATCH_SIZE",
        "DIALECTIC_VALIDATE_INTERVAL_S",
        "DIALECTIC_VALIDATE_MIN",
        "DIALOG_LOG",
        "EMBED_BACKEND",
        "EMBED_CACHE_DIR",
        "EMBED_LOCAL_FILES_ONLY",
        "EMBED_MODEL_NAME",
        "EMBED_REVISION",
        "EVOLVE_REVIEW_INTERVAL_S",
        "EVOLVE_REVIEW_MIN",
        "EVOLVE_REVIEW_BACKLOG_MAX",
        "EXTRACT_INTERVAL_S",
        "EXTRACT_WINDOW_MIN",
        "FASTEMBED_MODEL_ID",
        "INGEST_CAP_PER_CALL",
        "INGEST_INTERVAL_S",
        "INGEST_RECENT_WINDOW_S",
        "RETENTION_INTERVAL_S",
        "DIALOG_RETENTION_DAYS",
        "TASK_RETENTION_DAYS",
        "SIGNAL_RETENTION_DAYS",
        "EVENTS_RETENTION_DAYS",
        "PROBE_RESULT_RETENTION_DAYS",
        "RETENTION_WAL_CHECKPOINT",
        "RETENTION_VACUUM_AFTER_ROWS",
        "MEMORY_GUARD_AGG_KILL_MB",
        "MEMORY_GUARD_AGG_WARN_MB",
        "MEMORY_GUARD_COOLDOWN_S",
        "MEMORY_GUARD_KILL_MB",
        "MEMORY_GUARD_NOTIFY",
        "MEMORY_GUARD_POLL_S",
        "MEMORY_GUARD_RECLAIM_MB",
        "MEMORY_GUARD_RETIRE_IDLE_S",
        "MEMORY_GUARD_RETIRE_LIVE",
        "MEMORY_GUARD_TARGET_SERVERS",
        "MEMORY_GUARD_WARN_MB",
        "MENUBAR_AUTO_LAUNCH",
        "MEMORY_NUDGE_INTERVAL",
        "NO_EMBEDDINGS",
        "PANEL_EFFORT",
        "PANEL_MODEL",
        "PANEL_REQUIRE_SKEPTIC",
        "PANEL_ROLES",
        "PANEL_SIZE",
        "PANEL_VOTE_WEIGHT",
        "PROBE_COOLDOWN_S",
        "PROBE_INTERVAL_S",
        "PROPOSAL_REVIEW_BATCH_SIZE",
        "PROPOSAL_REVIEW_INTERVAL_S",
        "SELF_CID_TTL_S",
        "SEMANTIC_AVAILABLE",
        "SHADOW_REVIEW_INTERVAL_S",
        "SHADOW_REVIEW_MIN_CHARS",
        "SHADOW_REVIEW_WINDOW_S",
        "SKILL_UPDATE_ALLOW_UNTRACKED_OVERWRITE",
        "SKILL_UPDATE_INFER_SOURCES",
        "SKILL_UPDATE_INTERVAL_S",
        "SKILL_UPDATE_SOURCES",
        "SKILL_UPDATE_TIMEOUT_S",
        "SKILL_NUDGE_INTERVAL",
        "SPAWN_BUDGET_MB",
        "SPAWN_BUDGET_POLL_S",
        "SPAWN_COST_BUDGET_USD",
        "SPAWN_ESTIMATE_FULL_MB",
        "SPAWN_ESTIMATE_SLIM_MB",
        "SPAWN_TOKEN_BUDGET",
        "SPAWN_TIMEOUT_RETRY_DELAY_S",
        "SPAWN_TIMEOUT_RETRY_LIMIT",
        "SPAWNED_CHILD",
        "TASK_LOG_DIR",
        "TASK_RETENTION_COUNT",
        "TASK_RETENTION_DAYS",
        "THREAD_IDLE_CLOSE_DAYS",
        "THREAD_JANITOR_INTERVAL_S",
        "WRITE_ORIGIN",
    ]
    for name in required:
        assert hasattr(c, name), f"config.{name} is missing"


def test_db_path_type(monkeypatch):
    """DB_PATH must be a pathlib.Path, not a string."""
    c = _fresh_config(monkeypatch)
    assert isinstance(c.DB_PATH, Path)


def test_panel_roles_is_list(monkeypatch):
    """PANEL_ROLES must be a list of strings."""
    c = _fresh_config(monkeypatch)
    assert isinstance(c.PANEL_ROLES, list)
    assert "skeptic" in c.PANEL_ROLES


def test_evolve_author_trust_knobs_default_and_override(monkeypatch):
    """The autonomous-pickup and claim-comment trust gates are configurable."""
    c = _fresh_config(monkeypatch)
    assert c.EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS == [
        "OWNER", "MEMBER", "COLLABORATOR",
    ]
    assert c.EVOLVE_CLAIM_AUTOMATION_ACTORS == []
    assert c.EVOLVE_TRUST_LABELS == []

    c = _fresh_config(monkeypatch, env={
        "THREADKEEPER_EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS": "owner, collaborator",
        "THREADKEEPER_EVOLVE_CLAIM_AUTOMATION_ACTORS": "Claim-Bot, Release-Bot",
        "THREADKEEPER_EVOLVE_TRUST_LABELS": "Approved, Roadmap",
    })
    # Associations normalize to upper, labels to lower; CSV is parsed to a list.
    assert c.EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS == ["OWNER", "COLLABORATOR"]
    assert c.EVOLVE_CLAIM_AUTOMATION_ACTORS == ["claim-bot", "release-bot"]
    assert c.EVOLVE_TRUST_LABELS == ["approved", "roadmap"]


def test_spawn_settings_defaults(monkeypatch):
    """settings.spawn has the right defaults."""
    c = _fresh_config(monkeypatch)
    assert c.settings.spawn.default == ""
    assert c.settings.spawn.loop == {}
    assert c.settings.spawn.model == {}
    assert c.settings.spawn.effort == {}


def test_spawn_nested_env(monkeypatch):
    """THREADKEEPER_SPAWN__MODEL__CLAUDE populates spawn.model."""
    c = _fresh_config(
        monkeypatch, env={"THREADKEEPER_SPAWN__MODEL__CLAUDE": "sonnet"}
    )
    assert c.settings.spawn.model.get("claude") == "sonnet"


def test_spawn_nested_effort_env(monkeypatch):
    c = _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_SPAWN__EFFORT__CURATOR": "xhigh"},
    )
    assert c.settings.spawn.effort.get("curator") == "xhigh"


def test_removed_gemini_nested_keys_warn_as_unknown(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="threadkeeper.config")
    _fresh_config(
        monkeypatch,
        env={"THREADKEEPER_SPAWN__MODEL__GEMINI": "old-model"},
    )
    assert any(
        "THREADKEEPER_SPAWN__MODEL__GEMINI" in rec.getMessage()
        for rec in caplog.records
    )
