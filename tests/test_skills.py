"""skill_manage, skill_record, curator_run, review_thread — Learning loop
machinery for ~/.claude/skills/.

Tests use a sandboxed CLAUDE_SKILLS_DIR (under tmp_path) so writes never
touch the real ~/.claude/skills/.
"""
from __future__ import annotations

import json
import os
import threading
import shutil
import time
from pathlib import Path

import pytest


_FAKE_CID = "cccccccc-dddd-eeee-ffff-000011112222"


def _bootstrap_skills(tmp_path, monkeypatch, write_origin="foreground"):
    """Like mp_with_cid but also points CLAUDE_SKILLS_DIR at a sandbox AND
    pins WRITE_ORIGIN='foreground' for predictable provenance assertions."""
    import importlib
    import sys

    skills_root = tmp_path / "claude_skills"
    skills_root.mkdir(parents=True, exist_ok=True)

    env = {
        "THREADKEEPER_DB": str(tmp_path / "db.sqlite"),
        "CLAUDE_PROJECTS_DIR": str(tmp_path / "fake_claude_projects"),
        "THREADKEEPER_INGEST_INTERVAL_S": "0",
        "THREADKEEPER_INGEST_CAP": "0",
        # Disable every background daemon. Without this the skill_watcher
        # daemon runs live and races delete tests: it scans CLAUDE_SKILLS_DIR
        # on a timer and re-INSERTs a skill_usage row right after a test's
        # delete removed dir+row, making test_delete_removes_skill_dir_and_
        # usage_row flake (~2 in 20). Same daemon-vs-test TOCTOU the conftest
        # _force_clean_env guards against; this bespoke fixture must mirror it.
        "THREADKEEPER_SKILL_WATCH_INTERVAL_S": "0",
        "THREADKEEPER_SPAWN_BUDGET_POLL_S": "0",
        "THREADKEEPER_MEMORY_GUARD_POLL_S": "0",
        "THREADKEEPER_SEARCH_PROXY_POLL_S": "0",
        "THREADKEEPER_SHADOW_REVIEW_INTERVAL_S": "0",
        "THREADKEEPER_CURATOR_INTERVAL_S": "0",
        "THREADKEEPER_CURATOR_MANAGE_FOREGROUND_SKILLS": "0",
        "THREADKEEPER_EXTRACT_INTERVAL_S": "0",
        "THREADKEEPER_CANDIDATE_REVIEW_INTERVAL_S": "0",
        "THREADKEEPER_PROBE_INTERVAL_S": "0",
        "THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S": "0",
        "THREADKEEPER_TASK_LOG_DIR": str(tmp_path / "tasks"),
        "THREADKEEPER_CLIENT": "pytest",
        "THREADKEEPER_FORCE_CID": _FAKE_CID,
        "CLAUDE_SKILLS_DIR": str(skills_root),
        "THREADKEEPER_LESSONS": str(tmp_path / "lessons.md"),
        "THREADKEEPER_WRITE_ORIGIN": write_origin,
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    Path(env["CLAUDE_PROJECTS_DIR"]).mkdir(parents=True, exist_ok=True)

    for name in [m for m in list(sys.modules) if m.startswith("threadkeeper")]:
        del sys.modules[name]

    import threadkeeper.server  # noqa: F401
    from threadkeeper import _mcp, identity, db

    return {
        "mcp": _mcp.mcp,
        "identity": identity,
        "db": db,
        "skills_root": skills_root,
        "tmp": tmp_path,
    }


@pytest.fixture()
def skills_pkg(tmp_path, monkeypatch):
    return _bootstrap_skills(tmp_path, monkeypatch)


def _tool(pkg, name):
    return pkg["mcp"]._tool_manager._tools[name].fn


def _file_tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


# ──────────────────────────────────────────────────────────────────────
# Validator + create
# ──────────────────────────────────────────────────────────────────────

def test_create_writes_valid_skill(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    result = sm(
        action="create",
        name="my-test-skill",
        description="Use when testing the skill_manage tool.",
        content="# Test\n\nBody goes here.",
    )
    assert result.startswith("ok path=")
    md = skills_pkg["skills_root"] / "my-test-skill" / "SKILL.md"
    assert md.exists()
    body = md.read_text()
    assert body.startswith("---")
    assert 'name: "my-test-skill"' in body
    assert 'description: "Use when testing' in body


def test_create_rejects_invalid_name(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    result = sm(action="create", name="BAD_NAME", description="x", content="y")
    assert result.startswith("ERR")
    assert "invalid name" in result.lower()


def test_create_rejects_oversized_description(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    huge_desc = "x" * 2000
    result = sm(action="create", name="foo", description=huge_desc, content="body")
    assert result.startswith("ERR")
    assert "description exceeds" in result


def test_create_rejects_duplicate(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    sm(action="create", name="dup", description="first", content="body")
    second = sm(action="create", name="dup", description="second", content="body")
    assert second == "ERR skill_exists=dup"


def test_create_accepts_full_content_with_own_frontmatter(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    body = (
        "---\nname: bring-your-own\n"
        "description: Use when shipping a custom frontmatter.\n---\n\n"
        "# Body\n"
    )
    result = sm(action="create", name="bring-your-own", content=body)
    assert result.startswith("ok"), result


def test_create_rejects_invalid_yaml_frontmatter(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    body = (
        "---\nname: bad-yaml\n"
        "description: Use when descriptions contain colons: quote them.\n"
        "---\n\n# Body\n"
    )
    result = sm(action="create", name="bad-yaml", content=body)
    assert result.startswith("ERR")
    assert "frontmatter invalid YAML" in result


def test_create_rejects_mismatched_frontmatter_name(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    body = (
        "---\nname: wrong-name\n"
        "description: Use when the frontmatter lies about its name.\n---\n\n"
        "# Body\n"
    )
    result = sm(action="create", name="actual-name", content=body)
    assert result.startswith("ERR")
    assert "does not match directory name" in result


# ──────────────────────────────────────────────────────────────────────
# Patch / edit / delete
# ──────────────────────────────────────────────────────────────────────

def _seed_skill(pkg, name="seed-skill"):
    _tool(pkg, "skill_manage")(
        action="create",
        name=name,
        description=f"Use when seeding {name} for a test.",
        content="# Seed\n\nOriginal body.\n",
    )
    return pkg["skills_root"] / name / "SKILL.md"


def _set_skill_origin(pkg, name, origin):
    conn = pkg["db"].get_db()
    conn.execute(
        "UPDATE skill_usage SET created_by_origin=? WHERE name=?",
        (origin, name),
    )
    conn.commit()


def test_patch_find_and_replace(skills_pkg):
    md = _seed_skill(skills_pkg)
    sm = _tool(skills_pkg, "skill_manage")
    result = sm(
        action="patch",
        name="seed-skill",
        old_string="Original body.",
        new_string="Updated body.",
    )
    assert result == "ok"
    assert "Updated body." in md.read_text()


def test_patch_refuses_ambiguous_old_string(skills_pkg):
    md = _seed_skill(skills_pkg)
    sm = _tool(skills_pkg, "skill_manage")
    # write a body with duplicate sentinel
    sm(action="edit", name="seed-skill", content=md.read_text().replace(
        "Original body.", "dupe line\ndupe line\n"
    ))
    result = sm(
        action="patch",
        name="seed-skill",
        old_string="dupe line",
        new_string="changed",
    )
    assert result.startswith("ERR")
    assert "ambiguous" in result


def test_patch_validates_after_replacement(skills_pkg):
    _seed_skill(skills_pkg)
    sm = _tool(skills_pkg, "skill_manage")
    # remove the closing frontmatter --- to make the patched result invalid
    result = sm(
        action="patch",
        name="seed-skill",
        old_string="---\n\n# Seed",
        new_string="(no closing fence)\n\n# Seed",
    )
    assert result.startswith("ERR")
    assert "validate_failed_after_patch" in result


def test_delete_removes_skill_dir_and_usage_row(skills_pkg):
    _seed_skill(skills_pkg, name="goner")
    _set_skill_origin(skills_pkg, "goner", "background_review")
    sm = _tool(skills_pkg, "skill_manage")
    sdir = skills_pkg["skills_root"] / "goner"
    assert sdir.exists()
    assert sm(action="delete", name="goner") == "ok"
    assert not sdir.exists()
    conn = skills_pkg["db"].get_db()
    assert conn.execute(
        "SELECT 1 FROM skill_usage WHERE name='goner'"
    ).fetchone() is None
    trash_root = skills_pkg["tmp"] / "curator" / "trash"
    artifacts = list(trash_root.glob("*-skill-goner"))
    assert len(artifacts) == 1
    assert (artifacts[0] / "skill" / "SKILL.md").exists()


def test_skill_consolidation_rewrites_inbound_wikilinks(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    _seed_skill(skills_pkg, name="umbrella-skill")
    _seed_skill(skills_pkg, name="retired-skill")
    sm(
        action="create",
        name="consumer-skill",
        description="Uses the retired skill in a test.",
        content="# Consumer\n\nSee [[retired-skill|the old rule]].\n",
    )

    out = sm(
        action="delete",
        name="retired-skill",
        force=True,
        replacement_name="umbrella-skill",
    )

    assert out == "ok inbound_rewritten=skill:consumer-skill"
    consumer = (
        skills_pkg["skills_root"] / "consumer-skill" / "SKILL.md"
    ).read_text()
    assert "[[umbrella-skill|the old rule]]" in consumer
    assert "[[retired-skill" not in consumer


def test_delete_restore_recreates_skill_tree_and_usage_row(skills_pkg):
    sm = _tool(skills_pkg, "skill_manage")
    rec = _tool(skills_pkg, "skill_record")
    _seed_skill(skills_pkg, name="recover-me")
    _set_skill_origin(skills_pkg, "recover-me", "background_review")
    assert sm(
        action="write_file",
        name="recover-me",
        sub_path="references/detail.md",
        content="# Detail\n\nKeep this byte-for-byte.\n",
    ).startswith("ok")
    rec(name="recover-me", kind="use")
    sdir = skills_pkg["skills_root"] / "recover-me"
    before_files = _file_tree_bytes(sdir)
    conn = skills_pkg["db"].get_db()
    before_row = dict(conn.execute(
        "SELECT use_count, patch_count, state FROM skill_usage WHERE name=?",
        ("recover-me",),
    ).fetchone())

    assert sm(action="delete", name="recover-me") == "ok"
    assert sm(action="restore", name="recover-me").startswith("ok path=")

    assert _file_tree_bytes(sdir) == before_files
    after_row = dict(conn.execute(
        "SELECT use_count, patch_count, state FROM skill_usage WHERE name=?",
        ("recover-me",),
    ).fetchone())
    assert after_row == before_row


def test_delete_refuses_pinned(skills_pkg):
    _seed_skill(skills_pkg, name="pinned-one")
    conn = skills_pkg["db"].get_db()
    conn.execute(
        "UPDATE skill_usage SET pinned=1 WHERE name='pinned-one'"
    )
    conn.commit()
    sm = _tool(skills_pkg, "skill_manage")
    result = sm(action="delete", name="pinned-one")
    assert result.startswith("ERR pinned=")
    assert not (skills_pkg["tmp"] / "curator" / "trash").exists()


def test_delete_refuses_foreground_without_force(skills_pkg):
    _seed_skill(skills_pkg, name="user-owned")
    sm = _tool(skills_pkg, "skill_manage")

    result = sm(action="delete", name="user-owned")

    assert result.startswith("ERR protected_skill")
    assert "reason=foreground" in result
    assert (skills_pkg["skills_root"] / "user-owned").exists()
    assert not (skills_pkg["tmp"] / "curator" / "trash").exists()
    assert sm(action="delete", name="user-owned", force=True) == "ok"


def test_delete_refuses_unknown_origin_without_force(skills_pkg):
    _seed_skill(skills_pkg, name="unknown-origin")
    conn = skills_pkg["db"].get_db()
    conn.execute("DELETE FROM skill_usage WHERE name='unknown-origin'")
    conn.commit()
    sm = _tool(skills_pkg, "skill_manage")

    result = sm(action="delete", name="unknown-origin")

    assert result.startswith("ERR protected_skill")
    assert "reason=unknown_origin" in result
    assert (skills_pkg["skills_root"] / "unknown-origin").exists()
    assert sm(action="delete", name="unknown-origin", force=True) == "ok"


def test_loop_origin_cannot_force_delete_foreground_skill(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="spawned")
    _seed_skill(pkg, name="human-skill")
    _set_skill_origin(pkg, "human-skill", "foreground")
    sm = _tool(pkg, "skill_manage")

    result = sm(action="delete", name="human-skill", force=True)

    assert result.startswith("ERR protected_skill")
    assert "force_ignored_origin=spawned" in result
    assert (pkg["skills_root"] / "human-skill").exists()
    assert not (pkg["tmp"] / "curator" / "trash").exists()


def _enter_curator_pass(tmp_path, monkeypatch, *, phase: str, scope: tuple = ()):
    snapshot = tmp_path / "curator" / "snapshots" / "pass-1"
    snapshot.mkdir(parents=True)
    monkeypatch.setenv("THREADKEEPER_CURATOR_PASS_ID", "pass-1")
    monkeypatch.setenv("THREADKEEPER_CURATOR_SNAPSHOT_DIR", str(snapshot))
    monkeypatch.setenv("THREADKEEPER_CURATOR_PHASE", phase)
    monkeypatch.setenv("THREADKEEPER_CURATOR_VERIFY_BATCH", "1")
    from threadkeeper.curator_snapshots import write_verify_scope

    write_verify_scope(snapshot, 1, "pass-1", "PROPOSAL 1: " + " ".join(scope))
    return snapshot


def _seed_skill_as_foreground(pkg, name):
    """Seed through skill_manage without the curator write limits."""
    import threadkeeper.tools.skills as skills_mod

    original = skills_mod.WRITE_ORIGIN
    skills_mod.WRITE_ORIGIN = "foreground"
    try:
        return _seed_skill(pkg, name)
    finally:
        skills_mod.WRITE_ORIGIN = original


def test_curator_evaluator_must_propose_every_skill_delete(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    _seed_skill_as_foreground(pkg, "loop-duplicate")
    _set_skill_origin(pkg, "loop-duplicate", "shadow_review")
    _enter_curator_pass(tmp_path, monkeypatch, phase="evaluate")
    sm = _tool(pkg, "skill_manage")

    result = sm(action="delete", name="loop-duplicate", force=True)

    assert result.startswith("ERR verification_required action=skill_delete")
    assert (pkg["skills_root"] / "loop-duplicate").exists()


def test_curator_verifier_can_delete_foreground_skill_in_snapshotted_pass(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    _seed_skill_as_foreground(pkg, "foreground-duplicate")
    _set_skill_origin(pkg, "foreground-duplicate", "foreground")
    snapshot = _enter_curator_pass(
        tmp_path, monkeypatch, phase="verify", scope=("foreground-duplicate",),
    )
    sm = _tool(pkg, "skill_manage")

    result = sm(action="delete", name="foreground-duplicate")

    assert result == "ok"
    assert not (pkg["skills_root"] / "foreground-duplicate").exists()
    assert (
        snapshot / "tombstones" / "skills" / "skill_deleted"
        / "foreground-duplicate" / "SKILL.md"
    ).is_file()


def test_curator_verifier_cannot_delete_pinned_skill(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    _seed_skill_as_foreground(pkg, "pinned-rule")
    conn = pkg["db"].get_db()
    conn.execute("UPDATE skill_usage SET pinned=1 WHERE name='pinned-rule'")
    conn.commit()
    _enter_curator_pass(tmp_path, monkeypatch, phase="verify", scope=("pinned-rule",))
    sm = _tool(pkg, "skill_manage")

    assert sm(action="delete", name="pinned-rule").startswith("ERR pinned=pinned-rule")
    assert (pkg["skills_root"] / "pinned-rule").exists()


def test_curator_archives_confirmed_registry_only_orphan(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    import threadkeeper.tools.skills as skill_tools

    monkeypatch.setattr(skill_tools, "_skill_roots", lambda: [pkg["skills_root"]])
    _seed_skill_as_foreground(pkg, "registry-orphan")
    shutil.rmtree(pkg["skills_root"] / "registry-orphan")
    validate = _tool(pkg, "skill_validate")
    assert json.loads(validate(name="registry-orphan"))["skill"]["availability"] == "unavailable"
    _enter_curator_pass(
        tmp_path, monkeypatch, phase="verify", scope=("registry-orphan",),
    )

    manage = _tool(pkg, "skill_manage")
    result = manage(
        action="cleanup_orphan", name="registry-orphan", orphan_action="archive",
    )

    assert result.startswith("ok registry_orphan_archived=registry-orphan trash=")
    conn = pkg["db"].get_db()
    row = conn.execute(
        "SELECT state, availability FROM skill_usage WHERE name='registry-orphan'",
    ).fetchone()
    assert dict(row) == {"state": "archived", "availability": "unavailable"}
    artifacts = list((tmp_path / "curator" / "trash").glob("*-skill-registry-registry-orphan"))
    assert len(artifacts) == 1
    meta = json.loads((artifacts[0] / "meta.json").read_text(encoding="utf-8"))
    assert meta["kind"] == "skill_registry"
    assert meta["usage_row"]["name"] == "registry-orphan"
    assert meta["audit_record"]["source_path"] is None
    assert manage(
        action="cleanup_orphan", name="registry-orphan", orphan_action="archive",
    ) == "ok registry_orphan_already_archived=registry-orphan"
    assert manage(
        action="cleanup_orphan", name="registry-orphan", orphan_action="remove",
    ).startswith("ok registry_orphan_removed=registry-orphan trash=")
    assert conn.execute(
        "SELECT 1 FROM skill_usage WHERE name='registry-orphan'",
    ).fetchone() is None
    assert manage(
        action="cleanup_orphan", name="registry-orphan", orphan_action="remove",
    ) == "ok registry_orphan_already_removed=registry-orphan"


def test_curator_orphan_cleanup_refuses_source_restored_after_validation(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    import threadkeeper.tools.skills as skill_tools

    monkeypatch.setattr(skill_tools, "_skill_roots", lambda: [pkg["skills_root"]])
    md = _seed_skill_as_foreground(pkg, "returned-source")
    body = md.read_text(encoding="utf-8")
    shutil.rmtree(md.parent)
    validate = _tool(pkg, "skill_validate")
    assert json.loads(validate(name="returned-source"))["skill"]["availability"] == "unavailable"
    md.parent.mkdir()
    md.write_text(body, encoding="utf-8")
    _enter_curator_pass(
        tmp_path, monkeypatch, phase="verify", scope=("returned-source",),
    )

    result = _tool(pkg, "skill_manage")(
        action="cleanup_orphan", name="returned-source", orphan_action="remove",
    )

    assert result.startswith("ERR registry_orphan_source_present name=returned-source")
    conn = pkg["db"].get_db()
    assert conn.execute(
        "SELECT 1 FROM skill_usage WHERE name='returned-source'",
    ).fetchone()


# ──────────────────────────────────────────────────────────────────────
# write_file
# ──────────────────────────────────────────────────────────────────────

def test_write_file_under_references(skills_pkg):
    _seed_skill(skills_pkg)
    sm = _tool(skills_pkg, "skill_manage")
    result = sm(
        action="write_file",
        name="seed-skill",
        sub_path="references/extra.md",
        content="# Reference detail",
    )
    assert result.startswith("ok")
    assert (skills_pkg["skills_root"] / "seed-skill" / "references" /
            "extra.md").exists()


def test_write_file_rejects_disallowed_subdir(skills_pkg):
    _seed_skill(skills_pkg)
    sm = _tool(skills_pkg, "skill_manage")
    result = sm(
        action="write_file",
        name="seed-skill",
        sub_path="evil/payload.sh",
        content="rm -rf /",
    )
    assert result.startswith("ERR")
    assert "subdir_not_allowed" in result


def test_write_file_blocks_traversal(skills_pkg):
    _seed_skill(skills_pkg)
    sm = _tool(skills_pkg, "skill_manage")
    result = sm(
        action="write_file",
        name="seed-skill",
        sub_path="references/../../../../etc/passwd",
        content="x",
    )
    assert result.startswith("ERR")
    assert "path_traversal" in result


# ──────────────────────────────────────────────────────────────────────
# skill_record + skill_list + provenance
# ──────────────────────────────────────────────────────────────────────

def test_create_records_provenance_from_env(skills_pkg):
    _seed_skill(skills_pkg, name="prov-test")
    conn = skills_pkg["db"].get_db()
    row = conn.execute(
        "SELECT created_by_origin FROM skill_usage WHERE name='prov-test'"
    ).fetchone()
    assert row["created_by_origin"] == "foreground"


def test_skill_record_bumps_counters(skills_pkg):
    _seed_skill(skills_pkg, name="counter-test")
    rec = _tool(skills_pkg, "skill_record")
    assert rec(name="counter-test", kind="use") == "ok"
    assert rec(name="counter-test", kind="view") == "ok"
    assert rec(name="counter-test", kind="view") == "ok"
    conn = skills_pkg["db"].get_db()
    r = conn.execute(
        "SELECT use_count, view_count, last_used_at, last_viewed_at "
        "FROM skill_usage WHERE name='counter-test'"
    ).fetchone()
    assert r["use_count"] == 1
    assert r["view_count"] == 2
    assert r["last_used_at"] is not None
    assert r["last_viewed_at"] is not None


def test_skill_list_leaves_view_telemetry_and_stale_state_alone(skills_pkg):
    _seed_skill(skills_pkg, name="listed-active")
    _seed_skill(skills_pkg, name="listed-stale")
    conn = skills_pkg["db"].get_db()
    conn.execute("UPDATE skill_usage SET state='stale' WHERE name='listed-stale'")
    conn.commit()

    listed = _tool(skills_pkg, "skill_list")
    rendered = listed()
    rendered_again = listed(include_archived=True)

    assert "listed-active" in rendered
    assert "views=0" in rendered
    assert "listed-stale tier=hypothesis origin=foreground state=stale" in rendered_again
    rows = {
        row["name"]: row
        for row in conn.execute(
            "SELECT name, view_count, last_viewed_at, state FROM skill_usage "
            "WHERE name IN ('listed-active', 'listed-stale')"
        ).fetchall()
    }
    assert rows["listed-active"]["view_count"] == 0
    assert rows["listed-active"]["last_viewed_at"] is None
    assert rows["listed-stale"]["state"] == "stale"


def test_skill_list_omits_archived_by_default(skills_pkg):
    _seed_skill(skills_pkg, name="alive")
    _seed_skill(skills_pkg, name="ghost")
    conn = skills_pkg["db"].get_db()
    conn.execute("UPDATE skill_usage SET state='archived' WHERE name='ghost'")
    conn.commit()
    sl = _tool(skills_pkg, "skill_list")
    txt = sl()
    assert "alive" in txt
    assert "ghost" not in txt
    txt_all = sl(include_archived=True)
    assert "ghost" in txt_all


def test_validation_marks_missing_source_unavailable_and_restores_lifecycle(
    skills_pkg, monkeypatch,
):
    import threadkeeper.tools.skills as skill_tools

    monkeypatch.setattr(skill_tools, "_skill_roots", lambda: [skills_pkg["skills_root"]])
    md = _seed_skill(skills_pkg, name="missing-source")
    body = md.read_text(encoding="utf-8")
    conn = skills_pkg["db"].get_db()
    conn.execute(
        "UPDATE skill_usage SET state='stale' WHERE name='missing-source'",
    )
    conn.commit()
    shutil.rmtree(md.parent)

    validate = _tool(skills_pkg, "skill_validate")
    first = json.loads(validate(name="missing-source"))
    second = json.loads(validate(name="missing-source"))

    assert first["reconciled"] is True
    assert second["reconciled"] is False
    assert first["skill"]["availability"] == "unavailable"
    assert first["skill"]["compatible"] is False
    assert first["skill"]["owner_action"] == "restore_source"
    row = conn.execute(
        "SELECT state, availability, unavailable_prior_state FROM skill_usage "
        "WHERE name='missing-source'",
    ).fetchone()
    assert dict(row) == {
        "state": "stale",
        "availability": "unavailable",
        "unavailable_prior_state": "stale",
    }

    md.parent.mkdir()
    md.write_text(body, encoding="utf-8")
    restored = json.loads(validate(name="missing-source"))

    assert restored["reconciled"] is True
    assert restored["skill"]["availability"] == "available"
    assert restored["skill"]["compatible"] is True
    assert restored["skill"]["owner_action"] is None
    row = conn.execute(
        "SELECT state, availability, unavailable_prior_state FROM skill_usage "
        "WHERE name='missing-source'",
    ).fetchone()
    assert dict(row) == {
        "state": "stale",
        "availability": "available",
        "unavailable_prior_state": None,
    }


# ──────────────────────────────────────────────────────────────────────
# curator
# ──────────────────────────────────────────────────────────────────────

def _seed_agent_created_skill(pkg, name, created_at_offset_days=0):
    """Seed an agent-created skill by overriding provenance after create."""
    _seed_skill(pkg, name=name)
    conn = pkg["db"].get_db()
    now = int(time.time())
    activity = now - created_at_offset_days * 86400
    conn.execute(
        "UPDATE skill_usage SET created_by_origin='background_review', "
        "created_at=?, last_used_at=?, last_viewed_at=?, last_patched_at=? "
        "WHERE name=?",
        (activity, activity, activity, activity, name),
    )
    conn.commit()


def test_curator_skips_foreground(skills_pkg):
    _seed_skill(skills_pkg, name="user-wrote")
    conn = skills_pkg["db"].get_db()
    # age it to ancient
    conn.execute(
        "UPDATE skill_usage SET created_at=?, last_used_at=? WHERE name=?",
        (1, 1, "user-wrote"),
    )
    conn.commit()
    cur = _tool(skills_pkg, "curator_run")
    assert cur(dry_run=False) == "nothing_to_do"


def test_curator_marks_stale_and_archives(skills_pkg):
    # 40 days idle → active → stale (default stale_after=30)
    _seed_agent_created_skill(skills_pkg, "fresh-agent", created_at_offset_days=5)
    _seed_agent_created_skill(skills_pkg, "stale-agent", created_at_offset_days=40)
    # 100 days idle but already stale → archived (default archive_after=90)
    _seed_agent_created_skill(skills_pkg, "old-stale", created_at_offset_days=100)
    conn = skills_pkg["db"].get_db()
    conn.execute(
        "UPDATE skill_usage SET state='stale', stale_since=? WHERE name='old-stale'",
        (int(time.time()) - 70 * 86400,),
    )
    conn.commit()

    cur = _tool(skills_pkg, "curator_run")
    plan = cur(dry_run=True)
    assert "stale-agent: active → stale" in plan
    assert "old-stale: stale → archived" in plan
    # fresh-agent should not appear
    assert "fresh-agent" not in plan

    apply = cur(dry_run=False)
    assert apply.startswith("plan")
    # On apply, old-stale directory moved into .archive/
    arch_dst = skills_pkg["skills_root"] / ".archive" / "old-stale"
    assert arch_dst.exists()
    # stale-agent stays in place but state=stale
    assert (skills_pkg["skills_root"] / "stale-agent").exists()
    row = conn.execute(
        "SELECT state FROM skill_usage WHERE name='stale-agent'"
    ).fetchone()
    assert row["state"] == "stale"


def test_curator_skips_pinned(skills_pkg):
    _seed_agent_created_skill(skills_pkg, "pinned-agent",
                              created_at_offset_days=100)
    conn = skills_pkg["db"].get_db()
    conn.execute("UPDATE skill_usage SET pinned=1 WHERE name='pinned-agent'")
    conn.commit()
    cur = _tool(skills_pkg, "curator_run")
    assert cur(dry_run=True) == "nothing_to_do"


# ──────────────────────────────────────────────────────────────────────
# review_thread (inline mode only — auto mode would spawn real claude)
# ──────────────────────────────────────────────────────────────────────

def test_review_thread_inline_returns_prompt_with_notes(skills_pkg):
    # Seed a closed thread with a couple of notes.
    open_t = _tool(skills_pkg, "open_thread")
    note = _tool(skills_pkg, "note")
    close = _tool(skills_pkg, "close_thread")
    tid = open_t(question="something useful happened")
    note(thread_id=tid, content="we learned X", kind="insight")
    note(thread_id=tid, content="and we tried Y", kind="move")
    close(thread_id=tid, outcome="captured X and Y")

    rev = _tool(skills_pkg, "review_thread")
    out = rev(thread_id=tid, focus="skills", mode="inline")
    assert "reviewing closed thread" in out.lower()
    assert "we learned X" in out
    assert "we tried Y" in out
    assert "skill_manage" in out
    assert "Do NOT capture" in out
    assert "mark_skill_materialized" in out


def test_review_thread_auto_bumps_learning_loop_counter(skills_pkg, monkeypatch):
    """Auto-mode spawns a learning child — record that as a use of the
    ai-memory-learning-loop skill so the counter reflects how many times
    the learning loop actually fired.

    Pin AUTO_REVIEW_ENABLED=False so close_thread doesn't ALSO trigger an
    auto-review (which would double the count). We're testing the bump
    logic inside review_thread itself, not the close_thread → review path.
    """
    monkeypatch.setenv("THREADKEEPER_AUTO_REVIEW", "")
    import threadkeeper.config as cfg
    monkeypatch.setattr(cfg, "AUTO_REVIEW_ENABLED", False)

    import threadkeeper.tools.spawn as spawn_mod

    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return "spawn task_id=fake-task pid=0"

    monkeypatch.setattr(spawn_mod, "spawn", fake_spawn)

    open_t = _tool(skills_pkg, "open_thread")
    note = _tool(skills_pkg, "note")
    close = _tool(skills_pkg, "close_thread")
    tid = open_t(question="rich thread for auto-review")
    for i in range(3):
        note(thread_id=tid, content=f"insight number {i}", kind="insight")
        note(thread_id=tid, content=f"move number {i}", kind="move")
    close(thread_id=tid, outcome="ready for materialization")

    rev = _tool(skills_pkg, "review_thread")
    result = rev(thread_id=tid, focus="skills", mode="auto")
    assert "fake-task" in result  # confirms fake_spawn was called

    conn = skills_pkg["db"].get_db()
    row = conn.execute(
        "SELECT use_count, created_by_origin "
        "FROM skill_usage WHERE name='ai-memory-learning-loop'"
    ).fetchone()
    assert row is not None, "auto-mode spawn must bump learning-loop counter"
    assert row["use_count"] == 1
    assert row["created_by_origin"] == "background_review"

    # Second auto-review should increment again
    tid2 = open_t(question="second rich thread")
    for i in range(3):
        note(thread_id=tid2, content=f"another insight {i}", kind="insight")
        note(thread_id=tid2, content=f"another move {i}", kind="move")
    close(thread_id=tid2, outcome="second one ready")
    rev(thread_id=tid2, focus="skills", mode="auto")
    row = conn.execute(
        "SELECT use_count FROM skill_usage WHERE name='ai-memory-learning-loop'"
    ).fetchone()
    assert row["use_count"] == 2


def test_review_thread_returned_spawn_error_does_not_record_skill_use(
    skills_pkg, monkeypatch,
):
    import threadkeeper.config as cfg
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(cfg, "AUTO_REVIEW_ENABLED", False)
    monkeypatch.setattr(
        spawn_mod, "spawn", lambda **kw: "ERR spawn_reservation_failed=busy",
    )
    open_t = _tool(skills_pkg, "open_thread")
    close = _tool(skills_pkg, "close_thread")
    tid = open_t(question="review spawn failure")
    close(thread_id=tid, outcome="done")

    out = _tool(skills_pkg, "review_thread")(thread_id=tid, mode="auto")

    assert out == "spawn_error: spawn_reservation_failed=busy"
    conn = skills_pkg["db"].get_db()
    row = conn.execute(
        "SELECT use_count FROM skill_usage WHERE name='ai-memory-learning-loop'"
    ).fetchone()
    assert row is None


def test_review_thread_rejects_unknown_thread(skills_pkg):
    rev = _tool(skills_pkg, "review_thread")
    result = rev(thread_id="T_nope", mode="inline")
    assert result.startswith("ERR thread_not_found")


def test_review_thread_inline_injects_full_skill_catalog(skills_pkg):
    """The review fork sees every installed skill (name + description), not
    only recently active ones, so an old skill is never re-created under a
    new name. A thread with no matching session elsewhere is a single
    episode and gets the lesson-not-skill note."""
    root = skills_pkg["skills_root"]
    for name, description in (
        ("ios-testing-recovery", "Use when an iOS test run needs recovery."),
        ("plaid-network-flake", "Use when Plaid flakes on the network."),
        ("ancient-skill", "Use when an old task comes back."),
    ):
        (root / name).mkdir(parents=True)
        (root / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {description}\n---\n\nBody\n"
        )

    open_t = _tool(skills_pkg, "open_thread")
    note = _tool(skills_pkg, "note")
    close = _tool(skills_pkg, "close_thread")
    tid = open_t(question="rich thread to review")
    note(thread_id=tid, content="user said: always reset wifi proxy "
         "before WDA start", kind="insight")
    note(thread_id=tid, content="captured the recovery pattern",
         kind="move")
    close(thread_id=tid, outcome="ready")

    rev = _tool(skills_pkg, "review_thread")
    out = rev(thread_id=tid, focus="skills", mode="inline")

    assert "SKILL CATALOG — all 3 installed skills (3 local, 0 plugin)" in out
    for name in ("ios-testing-recovery", "plaid-network-flake", "ancient-skill"):
        assert name in out
    assert "Use when Plaid flakes on the network." in out
    assert "RELATED SESSIONS: fewer than two sessions" in out
    assert "SKILL WRITING RULES" in out
    assert "Q4." in out


def test_skill_record_outcome_emits_skill_outcome_event(skills_pkg):
    """skill_record(name, kind='use', outcome='wrong') writes an
    events.kind='skill_outcome' row so curator can spot false positives.
    Empty outcome stays silent (backwards compat)."""
    sr = _tool(skills_pkg, "skill_record")
    # No outcome → no event row
    assert sr(name="some-skill", kind="use") == "ok"
    conn = skills_pkg["db"].get_db()
    n = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='skill_outcome'"
    ).fetchone()[0]
    assert n == 0
    # With outcome → exactly one event row, summary == outcome
    assert sr(name="some-skill", kind="use", outcome="wrong") == "ok"
    row = conn.execute(
        "SELECT target, summary FROM events WHERE kind='skill_outcome' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row["target"] == "some-skill"
    assert row["summary"] == "wrong"
    # Invalid outcome → reject
    assert sr(name="some-skill", outcome="kinda").startswith("ERR invalid_outcome")


def test_skill_manage_mirrors_skill_across_detected_clis(
    skills_pkg, monkeypatch,
):
    """skill_manage(create) must write SKILL.md not only to the canonical
    primary skills root but also to every configured skills_dir() —
    so one materialization reaches every native skill consumer at once."""
    # Pin two mirror targets that we own (in tmp_path) so the test is
    # hermetic — don't touch the developer's ~/.codex/ or ~/.threadkeeper/.
    mirror_codex = skills_pkg["tmp"] / "fake_codex_skills"
    mirror_canonical = skills_pkg["tmp"] / "fake_canonical_skills"

    from threadkeeper.tools import skills as st

    def fake_mirror_targets(name):
        return [mirror_codex / name, mirror_canonical / name]

    monkeypatch.setattr(st, "_mirror_targets", fake_mirror_targets)

    sm = _tool(skills_pkg, "skill_manage")
    result = sm(
        action="create",
        name="mirrored-skill",
        description="Use when testing the mirror.",
        content="# Body",
    )
    assert result.startswith("ok path=")
    # Canonical landed
    canonical = skills_pkg["skills_root"] / "mirrored-skill" / "SKILL.md"
    assert canonical.exists()
    # Mirrors landed
    assert (mirror_codex / "mirrored-skill" / "SKILL.md").exists()
    assert (mirror_canonical / "mirrored-skill" / "SKILL.md").exists()
    # Mirror content identical to canonical
    assert (mirror_codex / "mirrored-skill" / "SKILL.md").read_text() == \
        canonical.read_text()


def test_mirror_targets_include_known_skill_roots_without_install_detection(
    skills_pkg, monkeypatch,
):
    """Mirror planning should include native skill roots even when an
    adapter's executable/config detection would be false. Skill roots are
    cheap paths; creation should not depend on whether the CLI has already
    written a config file."""
    from threadkeeper.tools import skills as st
    import threadkeeper.adapters as adapters

    class FakeAdapter:
        def skills_dir(self):
            return skills_pkg["tmp"] / "future_cli_skills"

    monkeypatch.setattr(adapters, "ADAPTERS", [FakeAdapter()])

    targets = st._mirror_targets("future-skill")
    assert skills_pkg["tmp"] / "future_cli_skills" / "future-skill" in targets


def test_mark_skill_materialized_mirrors_external_skill_dir(
    skills_pkg, monkeypatch,
):
    """If an agent created a skill directly in Codex/Claude and then calls
    mark_skill_materialized(skill_path=...), thread-keeper should copy the
    whole skill dir to canonical + mirrors."""
    mirror_codex = skills_pkg["tmp"] / "fake_codex_skills"
    mirror_agents = skills_pkg["tmp"] / "fake_agents_skills"

    from threadkeeper.tools import skills as st

    def fake_mirror_targets(name):
        return [mirror_codex / name, mirror_agents / name]

    monkeypatch.setattr(st, "_mirror_targets", fake_mirror_targets)

    external = skills_pkg["tmp"] / "external_codex" / "external-sync"
    (external / "agents").mkdir(parents=True)
    (external / "SKILL.md").write_text(
        "---\n"
        "name: external-sync\n"
        "description: Use when testing external skill sync.\n"
        "---\n\n"
        "# external-sync\n",
        encoding="utf-8",
    )
    (external / "agents" / "openai.yaml").write_text(
        "interface:\n"
        "  display_name: \"External Sync\"\n",
        encoding="utf-8",
    )

    open_t = _tool(skills_pkg, "open_thread")
    mark = _tool(skills_pkg, "mark_skill_materialized")
    tid = open_t(question="external skill sync")

    assert mark(thread_id=tid, skill_path=str(external / "SKILL.md")) == "ok"

    canonical = skills_pkg["skills_root"] / "external-sync"
    assert (canonical / "SKILL.md").exists()
    assert (canonical / "agents" / "openai.yaml").exists()
    assert (mirror_codex / "external-sync" / "SKILL.md").exists()
    assert (mirror_agents / "external-sync" / "agents" / "openai.yaml").exists()


def test_skill_manage_delete_removes_mirrors(skills_pkg, monkeypatch):
    """delete must propagate to every mirror target — otherwise stale
    SKILL.md files keep auto-triggering in Codex / canonical store."""
    mirror_dir = skills_pkg["tmp"] / "fake_codex_skills"
    from threadkeeper.tools import skills as st

    def fake_mirror_targets(name):
        return [mirror_dir / name]

    monkeypatch.setattr(st, "_mirror_targets", fake_mirror_targets)

    sm = _tool(skills_pkg, "skill_manage")
    sm(action="create", name="will-be-deleted",
       description="Use for the test.", content="# body")
    _set_skill_origin(skills_pkg, "will-be-deleted", "background_review")
    assert (mirror_dir / "will-be-deleted" / "SKILL.md").exists()
    assert sm(action="delete", name="will-be-deleted") == "ok"
    assert not (mirror_dir / "will-be-deleted").exists()


def _mirror_failure_diagnostics(result: str) -> list[dict]:
    assert result.startswith("ERR mirror_partial_failure diagnostics=")
    return json.loads(result.split("diagnostics=", 1)[1])


def test_mirror_failure_is_redacted_recoverable_and_reconcilable(
    skills_pkg, monkeypatch,
):
    """A failed mirror never turns a canonical write into a false success."""
    mirror_root = skills_pkg["tmp"] / "private-mirror-root"
    from threadkeeper.tools import skills as st

    monkeypatch.setattr(
        st, "_mirror_targets", lambda name: [mirror_root / name],
    )
    original_copy = st._copy_skill_tree
    monkeypatch.setattr(
        st, "_copy_skill_tree",
        lambda src, dst: (_ for _ in ()).throw(PermissionError("denied")),
    )
    sm = _tool(skills_pkg, "skill_manage")

    result = sm(
        action="create",
        name="recoverable-mirror",
        description="Exercises mirror recovery.",
        content="# Canonical content",
    )

    diagnostics = _mirror_failure_diagnostics(result)
    assert len(diagnostics) == 1
    assert diagnostics[0]["attempts"] == 3
    assert diagnostics[0]["files"] == [{"path": "SKILL.md", "status": "copy_failed"}]
    assert diagnostics[0]["status"] == "permissionerror"
    assert diagnostics[0]["consumer"].startswith("configured-")
    assert str(mirror_root) not in result
    assert str(skills_pkg["skills_root"]) not in result
    canonical = skills_pkg["skills_root"] / "recoverable-mirror"
    assert (canonical / "SKILL.md").exists()
    assert not (mirror_root / "recoverable-mirror").exists()
    conn = skills_pkg["db"].get_db()
    assert conn.execute(
        "SELECT COUNT(*) FROM skill_usage WHERE name='recoverable-mirror'",
    ).fetchone()[0] == 1
    event_summary = conn.execute(
        "SELECT summary FROM events WHERE kind='skill_create' ORDER BY id DESC LIMIT 1",
    ).fetchone()[0]
    assert event_summary == "file=SKILL.md"
    assert str(skills_pkg["skills_root"]) not in event_summary

    monkeypatch.setattr(st, "_copy_skill_tree", original_copy)
    assert sm(action="reconcile", name="recoverable-mirror") == "ok mirror_reconciled=copy"
    assert _file_tree_bytes(mirror_root / "recoverable-mirror") == _file_tree_bytes(canonical)
    assert conn.execute(
        "SELECT COUNT(*) FROM skill_usage WHERE name='recoverable-mirror'",
    ).fetchone()[0] == 1


def test_mirror_retries_and_replaces_every_stale_file(skills_pkg, monkeypatch):
    mirror_root = skills_pkg["tmp"] / "retry-mirror-root"
    from threadkeeper.tools import skills as st

    monkeypatch.setattr(
        st, "_mirror_targets", lambda name: [mirror_root / name],
    )
    original_copy = st._copy_skill_tree
    attempts = 0

    def flaky_copy(src, dst):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("temporary copy failure")
        original_copy(src, dst)

    monkeypatch.setattr(st, "_copy_skill_tree", flaky_copy)
    sm = _tool(skills_pkg, "skill_manage")
    result = sm(
        action="create",
        name="retry-mirror",
        description="Exercises bounded mirror retries.",
        content="# First revision",
    )
    assert result.startswith("ok path=SKILL.md mirror_retries=")
    assert '"attempts":2' in result
    assert attempts == 2

    mirror_skill = mirror_root / "retry-mirror"
    (mirror_skill / "references").mkdir()
    (mirror_skill / "references" / "stale.md").write_text("stale", encoding="utf-8")
    monkeypatch.setattr(st, "_copy_skill_tree", original_copy)
    updated = "---\nname: retry-mirror\ndescription: Exercises bounded mirror retries.\n---\n\n# Second revision\n"
    assert sm(action="edit", name="retry-mirror", content=updated) == "ok path=SKILL.md"
    assert not (mirror_skill / "references" / "stale.md").exists()
    assert _file_tree_bytes(mirror_skill) == _file_tree_bytes(
        skills_pkg["skills_root"] / "retry-mirror",
    )


def test_patch_and_remove_file_report_mirror_copy_failures(skills_pkg, monkeypatch):
    mirror_root = skills_pkg["tmp"] / "patch-mirror-root"
    from threadkeeper.tools import skills as st

    monkeypatch.setattr(
        st, "_mirror_targets", lambda name: [mirror_root / name],
    )
    sm = _tool(skills_pkg, "skill_manage")
    assert sm(
        action="create", name="partial-writes",
        description="Exercises partial mirror write errors.", content="# Before",
    ).startswith("ok")
    assert sm(
        action="write_file", name="partial-writes",
        sub_path="references/detail.md", content="Before removal.",
    ).startswith("ok")
    original_copy = st._copy_skill_tree
    monkeypatch.setattr(
        st, "_copy_skill_tree",
        lambda src, dst: (_ for _ in ()).throw(OSError("copy interrupted")),
    )

    patch_result = sm(
        action="patch", name="partial-writes",
        old_string="# Before", new_string="# After",
    )
    remove_result = sm(
        action="remove_file", name="partial-writes",
        sub_path="references/detail.md",
    )
    assert _mirror_failure_diagnostics(patch_result)[0]["files"] == [
        {"path": "SKILL.md", "status": "copy_failed"},
    ]
    assert _mirror_failure_diagnostics(remove_result)[0]["files"] == [
        {"path": "SKILL.md", "status": "copy_failed"},
    ]
    canonical = skills_pkg["skills_root"] / "partial-writes"
    assert "# After" in (canonical / "SKILL.md").read_text(encoding="utf-8")
    assert not (canonical / "references" / "detail.md").exists()

    monkeypatch.setattr(st, "_copy_skill_tree", original_copy)
    assert sm(action="reconcile", name="partial-writes") == "ok mirror_reconciled=copy"
    assert _file_tree_bytes(mirror_root / "partial-writes") == _file_tree_bytes(canonical)


def test_delete_and_restore_report_mirror_failures_and_reconcile(
    skills_pkg, monkeypatch,
):
    mirror_root = skills_pkg["tmp"] / "remove-mirror-root"
    from threadkeeper.tools import skills as st

    monkeypatch.setattr(
        st, "_mirror_targets", lambda name: [mirror_root / name],
    )
    sm = _tool(skills_pkg, "skill_manage")
    assert sm(
        action="create", name="remove-and-restore",
        description="Exercises removal recovery.", content="# Body",
    ).startswith("ok")
    original_remove = st._remove_mirror_tree
    monkeypatch.setattr(
        st, "_remove_mirror_tree",
        lambda dst: (_ for _ in ()).throw(PermissionError("denied")),
    )

    delete_result = sm(action="delete", name="remove-and-restore", force=True)
    assert _mirror_failure_diagnostics(delete_result)[0]["status"] == "permissionerror"
    assert not (skills_pkg["skills_root"] / "remove-and-restore").exists()
    assert (mirror_root / "remove-and-restore").exists()

    monkeypatch.setattr(st, "_remove_mirror_tree", original_remove)
    assert sm(action="reconcile", name="remove-and-restore") == "ok mirror_reconciled=removal"
    assert not (mirror_root / "remove-and-restore").exists()

    original_copy = st._copy_skill_tree
    monkeypatch.setattr(
        st, "_copy_skill_tree",
        lambda src, dst: (_ for _ in ()).throw(OSError("copy interrupted")),
    )
    restore_result = sm(action="restore", name="remove-and-restore")
    assert _mirror_failure_diagnostics(restore_result)[0]["status"] == "oserror"
    canonical = skills_pkg["skills_root"] / "remove-and-restore"
    assert (canonical / "SKILL.md").exists()

    monkeypatch.setattr(st, "_copy_skill_tree", original_copy)
    assert sm(action="reconcile", name="remove-and-restore") == "ok mirror_reconciled=copy"
    assert _file_tree_bytes(mirror_root / "remove-and-restore") == _file_tree_bytes(canonical)


def test_concurrent_managed_writes_do_not_publish_mixed_revisions(
    skills_pkg, monkeypatch,
):
    mirror_root = skills_pkg["tmp"] / "concurrent-mirror-root"
    from threadkeeper.tools import skills as st

    monkeypatch.setattr(
        st, "_mirror_targets", lambda name: [mirror_root / name],
    )
    original_copy = st._copy_skill_tree
    copy_started = threading.Event()
    release_copy = threading.Event()

    def delayed_copy(src, dst):
        copy_started.set()
        assert release_copy.wait(timeout=2)
        original_copy(src, dst)

    monkeypatch.setattr(st, "_copy_skill_tree", delayed_copy)
    sm = _tool(skills_pkg, "skill_manage")
    create_result: list[str] = []
    worker = threading.Thread(
        target=lambda: create_result.append(sm(
            action="create", name="concurrent-skill",
            description="Exercises concurrent writes.", content="# Revision one",
        )),
    )
    worker.start()
    assert copy_started.wait(timeout=2)
    assert sm(
        action="patch", name="concurrent-skill",
        old_string="# Revision one", new_string="# Revision two",
    ) == "ERR skill_write_in_progress name=concurrent-skill"
    release_copy.set()
    worker.join(timeout=2)
    assert create_result == ["ok path=SKILL.md"]
    assert _file_tree_bytes(mirror_root / "concurrent-skill") == _file_tree_bytes(
        skills_pkg["skills_root"] / "concurrent-skill",
    )


def test_review_thread_inline_skips_block_when_no_recent_skills(skills_pkg):
    """Fresh-install case: empty skill_usage → no RECENTLY ACTIVE
    SKILLS section in the prompt at all (don't show empty header)."""
    open_t = _tool(skills_pkg, "open_thread")
    note = _tool(skills_pkg, "note")
    close = _tool(skills_pkg, "close_thread")
    tid = open_t(question="thread for fresh-install case")
    note(thread_id=tid, content="some insight", kind="insight")
    close(thread_id=tid, outcome="done")

    rev = _tool(skills_pkg, "review_thread")
    out = rev(thread_id=tid, focus="skills", mode="inline")
    # Header block absent — only the rubric body reference remains
    assert "RECENTLY ACTIVE SKILLS (prefer PATCH/extend over CREATE" not in out


def test_review_thread_rejects_bad_focus(skills_pkg):
    open_t = _tool(skills_pkg, "open_thread")
    tid = open_t(question="x")
    rev = _tool(skills_pkg, "review_thread")
    assert rev(thread_id=tid, focus="garbage",
               mode="inline").startswith("ERR invalid_focus")


def test_loop_writer_cannot_grow_skill_md_past_soft_cap(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="shadow_review")
    import threadkeeper.tools.skills as skills_mod

    monkeypatch.setattr(skills_mod, "SKILL_MD_SOFT_CAP_CHARS", 400)
    sm = _tool(pkg, "skill_manage")
    assert sm(
        action="create", name="growing-skill",
        description="Use when testing the SKILL.md soft cap.",
        content="# Growing\n\nShort body.",
    ).startswith("ok")

    grown = sm(
        action="patch", name="growing-skill",
        old_string="Short body.", new_string="Short body. " + "x" * 500,
    )
    shrunk = sm(action="patch", name="growing-skill", old_string="Short body.", new_string="Short.")

    assert grown.startswith("ERR skill_md_too_large")
    assert "references/<topic>.md" in grown
    assert shrunk == "ok"


def test_skill_roots_used_by_tests_stay_inside_the_test_home(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch)
    import threadkeeper.tools.skills as skills_mod

    import pwd

    real_home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    roots = [Path(root).resolve() for root in skills_mod._skill_roots()]

    assert roots
    assert all(str(root).startswith(str(tmp_path.resolve())) for root in roots), roots
    assert not any(root == real_home / ".claude" / "skills" for root in roots)


def test_curator_evaluator_cannot_edit_protected_or_pinned_skills(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    _seed_skill_as_foreground(pkg, "human-skill")
    _seed_skill_as_foreground(pkg, "pinned-loop-skill")
    _seed_skill_as_foreground(pkg, "loop-skill")
    _set_skill_origin(pkg, "pinned-loop-skill", "shadow_review")
    _set_skill_origin(pkg, "loop-skill", "shadow_review")
    conn = pkg["db"].get_db()
    conn.execute("UPDATE skill_usage SET pinned=1 WHERE name='pinned-loop-skill'")
    conn.commit()
    _enter_curator_pass(tmp_path, monkeypatch, phase="evaluate")
    sm = _tool(pkg, "skill_manage")

    def patch(name):
        return sm(action="patch", name=name, old_string="Original body.", new_string="Changed.")

    assert patch("human-skill").startswith("ERR verification_required action=skill_patch")
    assert patch("pinned-loop-skill") == "ERR pinned=pinned-loop-skill"
    assert patch("loop-skill") == "ok"
    created = sm(action="create", name="new-umbrella", description="Use when testing.", content="# x")
    assert created.startswith("ERR verification_required action=skill_create")


def test_curator_verifier_only_changes_skills_its_proposals_name(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    _seed_skill_as_foreground(pkg, "named-skill")
    _seed_skill_as_foreground(pkg, "bystander-skill")
    _enter_curator_pass(tmp_path, monkeypatch, phase="verify", scope=("named-skill",))
    sm = _tool(pkg, "skill_manage")

    assert sm(action="delete", name="bystander-skill").startswith(
        "ERR outside_verify_scope key=bystander-skill"
    )
    assert sm(action="delete", name="named-skill") == "ok"
    assert (pkg["skills_root"] / "bystander-skill").exists()


def test_evolve_report_applier_cannot_delete_skills(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="evolve_apply")
    _seed_skill_as_foreground(pkg, "loop-skill")
    _set_skill_origin(pkg, "loop-skill", "shadow_review")

    out = _tool(pkg, "skill_manage")(action="delete", name="loop-skill")

    assert out.startswith("ERR verification_required action=skill_delete")
    assert (pkg["skills_root"] / "loop-skill").exists()


def test_curator_cannot_edit_a_skill_with_caliper_context_without_tested_bytes(tmp_path, monkeypatch):
    settings = tmp_path / "caliper"
    settings.mkdir()
    monkeypatch.setenv("THREADKEEPER_CURATOR_CALIPER_DIR", str(settings))
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    _seed_skill_as_foreground(pkg, "testable-skill")
    _enter_curator_pass(tmp_path, monkeypatch, phase="verify", scope=("testable-skill",))
    source = pkg["skills_root"] / "testable-skill" / "SKILL.md"
    original = source.read_text().replace(
        "\n---\n",
        "\nmetadata:\n  threadkeeper-eval-context: The user needs to sort items by state.\n---\n",
        1,
    )
    source.write_text(original)
    sm = _tool(pkg, "skill_manage")

    edit = sm(action="edit", name="testable-skill", content=original + "\nUnverified change.\n")
    removal = sm(action="delete", name="testable-skill")
    assert edit.startswith("ERR caliper_evidence_required")
    assert removal.startswith("ERR caliper_evidence_required")
    assert source.read_text() == original


def test_curator_retires_a_low_value_rule_and_logs_the_reason(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    name = "rule-only-skill"
    slug = "keep-release-evidence"
    rule = "Keep the final validation output with the release evidence."
    _seed_skill_as_foreground(pkg, name)
    _enter_curator_pass(tmp_path, monkeypatch, phase="verify", scope=(name, slug))
    source = pkg["skills_root"] / name / "SKILL.md"
    source.write_text(
        f"---\nname: {name}\ndescription: A release rule.\n---\n## Rule\n\n{rule}\n",
    )
    from threadkeeper.lessons import get_path

    get_path().write_text(
        f"<!-- LESSON:BEGIN slug={slug} ts=1 -->\n## Keep release evidence\n\n"
        f"{rule}\n<!-- LESSON:END slug={slug} -->\n"
        f"<!-- LESSON:BEGIN slug=related-release-rule ts=1 -->\n"
        f"See [[{name}]].\n<!-- LESSON:END slug=related-release-rule -->\n",
    )
    manage = _tool(pkg, "skill_manage")
    log = _tool(pkg, "skill_deletion_log")
    reason = "The skill contains one durable rule already covered by the release lesson."
    args = {
        "action": "delete", "name": name, "rule_lesson_slug": slug,
        "rule_excerpt": rule, "deletion_reason": reason,
    }
    assert manage(**args, usefulness_score=3).startswith("ERR rule_retirement_requires_low_score")
    assert source.is_file()
    assert json.loads(log()) == []

    support = source.parent / "references"
    support.mkdir()
    assert manage(**args, usefulness_score=2).startswith("ERR rule_retirement_has_support_files")
    support.rmdir()

    result = manage(**args, usefulness_score=2)
    assert result == "ok inbound_rewritten=lesson:related-release-rule"
    assert not source.exists()
    [entry] = json.loads(log())
    assert entry["name"] == name
    assert entry["usefulness_score"] == 2
    assert entry["reason"] == reason
    assert entry["retained_lesson"] == slug
    assert entry["deleted_at"] > 0
    assert entry["mirrors_complete"]
    assert json.loads(log(name="another-skill")) == []
    assert rule in get_path().read_text()
    assert f"See [[{slug}]]." in get_path().read_text()
    from threadkeeper.config import CURATOR_TRASH_DIR

    recovery = json.loads((CURATOR_TRASH_DIR / entry["recovery"] / "meta.json").read_text())
    assert recovery["retirement"]["reason"] == reason


def test_curator_cannot_retire_a_rule_without_a_matching_lesson(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch, write_origin="curator")
    name = "rule-only-skill"
    _seed_skill_as_foreground(pkg, name)
    _enter_curator_pass(tmp_path, monkeypatch, phase="verify", scope=(name,))
    source = pkg["skills_root"] / name / "SKILL.md"
    rule = "Keep the final validation output with the release evidence."
    source.write_text(
        f"---\nname: {name}\ndescription: A release rule.\n---\n## Rule\n\n{rule}\n",
    )

    result = _tool(pkg, "skill_manage")(
        action="delete", name=name, usefulness_score=1,
        rule_lesson_slug="missing-lesson", rule_excerpt=rule,
        deletion_reason="A single rule with no workflow.",
    )

    assert result.startswith("ERR rule_retirement_lesson_missing")
    assert source.is_file()
    assert json.loads(_tool(pkg, "skill_deletion_log")()) == []


def test_manifest_streams_compatible_hashes_with_bounded_allocation(tmp_path, monkeypatch):
    import hashlib
    import tracemalloc
    from threadkeeper.tools import skills as st

    nested = tmp_path / "nested"
    nested.mkdir()
    (tmp_path / "empty").touch()
    (nested / "résumé.bin").write_bytes(bytes(range(256)) * 3)
    asset = tmp_path / "large.bin"
    original_open = Path.open
    reads = []

    class BoundedReader:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def fileno(self):
            return self.stream.fileno()

        def read(self, *args):
            pytest.fail("manifest must not use unbounded reads")

        def readinto(self, buffer):
            assert 0 < len(buffer) <= 64 * 1024
            reads.append(len(buffer))
            return self.stream.readinto(buffer)

    def bounded_open(path, mode="r", *args, **kwargs):
        stream = original_open(path, mode, *args, **kwargs)
        return BoundedReader(stream) if mode == "rb" else stream

    monkeypatch.setattr(Path, "open", bounded_open)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("whole file read"))
    peaks = []
    for size in (1024 * 1024, 16 * 1024 * 1024):
        with original_open(asset, "wb") as stream:
            stream.truncate(size)
        expected = {
            "empty": hashlib.sha256(b"").hexdigest(),
            "nested/résumé.bin": hashlib.sha256(bytes(range(256)) * 3).hexdigest(),
            "large.bin": hashlib.sha256(b"\0" * size).hexdigest(),
        }
        reads.clear()
        tracemalloc.start()
        try:
            manifest, error = st._skill_tree_manifest(tmp_path)
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
        assert (manifest, error) == (expected, None)
        assert reads and max(reads) <= 64 * 1024
    assert max(peaks) < 512 * 1024
    assert peaks[1] < peaks[0] + 128 * 1024


@pytest.mark.parametrize("failure", ["missing", "unreadable", "unsupported", "changed", "tree_changed"])
def test_manifest_rejects_incomplete_or_changing_trees(tmp_path, monkeypatch, failure):
    from threadkeeper.tools import skills as st

    root = tmp_path / "skill"
    root.mkdir()
    asset = root / "asset.bin"
    asset.write_bytes(b"abc")
    if failure == "missing":
        root = tmp_path / "absent"
    elif failure == "unsupported":
        (root / "link").symlink_to(asset)
    elif failure == "unreadable":
        original_open = Path.open

        def fail_open(path, mode="r", *args, **kwargs):
            if path == asset and mode == "rb":
                raise PermissionError("private path")
            return original_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", fail_open)
    else:
        from threadkeeper import skill_audit as audit
        original_hash = audit._hash_tree_file

        def mutate(*args, **kwargs):
            result = original_hash(*args, **kwargs)
            if failure == "changed":
                asset.write_bytes(b"changed")
            else:
                (root / "new").touch()
            return result

        monkeypatch.setattr(audit, "_hash_tree_file", mutate)
    manifest, error = st._skill_tree_manifest(root)
    assert manifest is None
    assert error in {"missing", "read_failed", "unsupported_entry"}


def test_large_asset_mirror_reconciliation_remains_idempotent(skills_pkg, monkeypatch):
    from threadkeeper.tools import skills as st

    mirror_root = skills_pkg["tmp"] / "large-mirror"
    monkeypatch.setattr(st, "_mirror_targets", lambda name: [mirror_root / name])
    sm = _tool(skills_pkg, "skill_manage")
    name = "large-resource"
    assert sm(action="create", name=name, description="Check large resources.", content="# Body").startswith("ok")
    asset = skills_pkg["skills_root"] / name / "asset.bin"
    with asset.open("wb") as stream:
        stream.truncate(4 * 1024 * 1024)
    assert sm(action="reconcile", name=name) == "ok mirror_reconciled=copy"
    assert sm(action="reconcile", name=name) == "ok mirror_reconciled=copy"
    assert st._skill_tree_manifest(asset.parent) == st._skill_tree_manifest(mirror_root / name)


def test_mirror_read_failure_retries_then_reconciles(skills_pkg, monkeypatch):
    from threadkeeper.tools import skills as st

    mirror_root = skills_pkg["tmp"] / "unreadable-mirror"
    monkeypatch.setattr(st, "_mirror_targets", lambda name: [mirror_root / name])
    sm = _tool(skills_pkg, "skill_manage")
    name = "unreadable-resource"
    assert sm(action="create", name=name, description="Check read failures.", content="# Body").startswith("ok")
    canonical = skills_pkg["skills_root"] / name
    (canonical / "asset.bin").write_bytes(b"asset")
    original_open = Path.open

    def fail_mirror_read(path, mode="r", *args, **kwargs):
        if mode == "rb" and path == mirror_root / name / "asset.bin":
            raise PermissionError("private path")
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_mirror_read)
    result = sm(action="reconcile", name=name)
    failure = _mirror_failure_diagnostics(result)[0]
    assert failure["attempts"] == 3
    assert failure["status"] == "verification_failed"
    assert failure["files"] == [{"path": "SKILL.md", "status": "read_failed"}]
    assert (canonical / "asset.bin").read_bytes() == b"asset"
    monkeypatch.setattr(Path, "open", original_open)
    assert sm(action="reconcile", name=name) == "ok mirror_reconciled=copy"
