"""skill_manage quality gates for learning-loop and session-agent writes."""
from __future__ import annotations

import asyncio
import inspect
import time

import pytest

from tests.test_skills import _bootstrap_skills, _tool

DESCRIPTION = "Use when reviewing a pull request before merge."
BODY = """# Review a pull request

## Steps
1. Run the failing check yourself.

## Check
- Each finding reproduces.

## Not for
- Writing new features.

## Why
A finding that does not reproduce wastes the author's time.
"""


@pytest.fixture()
def gated(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch)
    import threadkeeper.skill_catalog as catalog
    import threadkeeper.tools.skills as skills_mod

    monkeypatch.setattr(skills_mod, "SKILL_QUALITY_GATES", True)
    monkeypatch.setattr(catalog, "semantic_neighbors", lambda *a, **k: [])
    pkg["skills_mod"] = skills_mod
    pkg["catalog"] = catalog
    return pkg


def _as_loop(pkg, monkeypatch, origin="candidate_review"):
    monkeypatch.setattr(pkg["skills_mod"], "WRITE_ORIGIN", origin)


def _two_sessions(pkg) -> str:
    conn = pkg["db"].get_db()
    now = int(time.time())
    for index, session in enumerate(("sess-aaaa1111", "sess-bbbb2222")):
        conn.execute(
            "INSERT INTO dialog_messages (uuid, source, session_id, role, content, created_at) "
            "VALUES (?, 'claude_code', ?, 'user', 'review this PR please', ?)",
            (f"u{index}", session, now - index * 86400),
        )
    conn.commit()
    return "sess-aaaa1111,sess-bbbb2222"


def _create(pkg, **kwargs):
    args = {"action": "create", "name": "pr-review", "description": DESCRIPTION, "content": BODY}
    args.update(kwargs)
    return _tool(pkg, "skill_manage")(**args)


def test_loop_create_needs_template(gated, monkeypatch):
    _as_loop(gated, monkeypatch)
    result = _create(gated, content="# Title\n\nJust text.", evidence_sessions=_two_sessions(gated))
    assert result.startswith("ERR skill_template")
    assert "missing_section:not_for" in result


def test_loop_create_refuses_history_noise_but_session_only_warns(gated, monkeypatch):
    sessions = _two_sessions(gated)
    noisy = BODY.replace("Run the failing check", "As in thread T5a3, run the failing check")
    _as_loop(gated, monkeypatch)
    assert _create(gated, content=noisy, evidence_sessions=sessions).startswith(
        "ERR skill_history_noise"
    )
    _as_loop(gated, monkeypatch, "foreground")
    result = _create(gated, content=noisy)
    assert result.startswith("ok path=SKILL.md")
    assert "warn skill_history_noise" in result


def test_wikilinks_are_refused_for_every_writer(gated):
    result = _create(gated, content=BODY + "\nSee [[some-lesson]].\n")
    assert result.startswith("ERR skill_wikilink")


def test_duplicate_by_meaning_is_refused_unless_new_despite(gated, monkeypatch):
    monkeypatch.setattr(gated["catalog"], "semantic_neighbors", lambda *a, **k: [("code-review", 0.81)])
    result = _create(gated)
    assert result.startswith("ERR likely_duplicate_skill neighbor=code-review score=0.81")
    assert _create(gated, new_despite="code-review").startswith("ok path=SKILL.md")


def test_loop_create_needs_two_sessions(gated, monkeypatch):
    _as_loop(gated, monkeypatch)
    assert _create(gated).startswith("ERR skill_needs_repetition sessions=0")
    assert _create(gated, evidence_sessions="sess-aaaa1111").startswith("ERR skill_needs_repetition")
    _two_sessions(gated)
    assert _create(gated, evidence_sessions="sess-aaaa1111,sess-bbbb2222").startswith("ok path=SKILL.md")


def test_project_examples_need_a_project_scope(gated, monkeypatch):
    monkeypatch.setattr(gated["skills_mod"], "SKILL_PROJECT_TERMS", ("naris",))
    naris_body = BODY.replace("Run the failing check", "Run the Naris check")
    assert _create(gated, content=naris_body).startswith("ERR skill_project_examples")
    assert _create(gated, content=naris_body, project="naris").startswith(
        "ERR skill_project_not_in_description"
    )
    result = _create(
        gated, content=naris_body, project="naris",
        description="Use when reviewing a Naris pull request before merge.",
    )
    assert result.startswith("ok path=SKILL.md")
    text = (gated["skills_root"] / "pr-review" / "SKILL.md").read_text()
    assert 'threadkeeper-project: "naris"' in text


def test_template_exception_needs_force_from_session(gated):
    assert _create(gated, content="# Title\n\nShort.").startswith("ERR skill_template")
    result = _create(gated, content="# Title\n\nShort.", force=True)
    assert result.startswith("ok path=SKILL.md")
    assert "warn" in result


def _record_use(pkg, name, ago_s=0):
    conn = pkg["db"].get_db()
    conn.execute(
        "UPDATE skill_usage SET last_used_at=?, use_count=use_count+1 WHERE name=?",
        (int(time.time()) - ago_s, name),
    )
    conn.commit()


def test_loop_patch_needs_reason_use_and_evidence(gated, monkeypatch):
    assert _create(gated).startswith("ok")
    _as_loop(gated, monkeypatch)
    patch = {"action": "patch", "name": "pr-review",
             "old_string": "- Each finding reproduces.", "new_string": "- Each finding reproduces twice."}
    sm = _tool(gated, "skill_manage")
    assert sm(**patch).startswith("ERR skill_patch_reason_required")
    assert sm(**patch, patch_reason="used_failed", evidence="the review missed a flaky test").startswith(
        "ERR skill_patch_without_use"
    )
    _record_use(gated, "pr-review")
    assert sm(**patch, patch_reason="used_failed").startswith("ERR skill_patch_evidence_required")
    result = sm(**patch, patch_reason="used_failed", evidence="the review missed a flaky test")
    assert result.startswith("ok")


def test_loop_patches_without_use_are_capped(gated, monkeypatch):
    assert _create(gated).startswith("ok")
    _record_use(gated, "pr-review", ago_s=60)
    _as_loop(gated, monkeypatch)
    sm = _tool(gated, "skill_manage")
    lines = ["- Each finding reproduces.", "- Line one.", "- Line two.", "- Line three."]
    for before, after in zip(lines, lines[1:3]):
        result = sm(action="patch", name="pr-review", old_string=before, new_string=after,
                    patch_reason="contradicted", evidence="a newer release changed this check")
        assert result.startswith("ok"), result
    result = sm(action="patch", name="pr-review", old_string=lines[2], new_string=lines[3],
                patch_reason="contradicted", evidence="a newer release changed this check")
    assert result.startswith("ERR skill_patch_cap_without_use patches=2")


def _decide(pkg, proposal_id, accept=True):
    value = _tool(pkg, "memory_proposal_decide")(proposal_id, accept)
    return asyncio.run(value) if inspect.isawaitable(value) else value


def test_session_writes_are_queued_as_proposals(gated, monkeypatch):
    monkeypatch.setattr(gated["skills_mod"], "SESSION_SKILL_WRITES", "propose")
    result = _create(gated)
    assert result.startswith("ok proposal=1 status=pending action=create name=pr-review")
    assert not (gated["skills_root"] / "pr-review").exists()
    assert _create(gated, content="# Title\n\nShort.").startswith("ERR skill_template")
    decided = _decide(gated, 1)
    assert "status=accepted" in decided
    assert (gated["skills_root"] / "pr-review" / "SKILL.md").exists()
    origin = gated["db"].get_db().execute(
        "SELECT created_by_origin FROM skill_usage WHERE name='pr-review'"
    ).fetchone()[0]
    assert origin == "foreground"


def test_accepted_child_proposal_keeps_loop_origin_and_gates(gated, monkeypatch):
    import json

    sessions = _two_sessions(gated)
    conn = gated["db"].get_db()
    conn.execute(
        "INSERT INTO child_memory_grants VALUES ('child-1','tk','x','propose','','candidate_review',1)"
    )
    arguments = {"action": "create", "name": "pr-review", "description": DESCRIPTION, "content": BODY}
    for proposal in (arguments, {**arguments, "evidence_sessions": sessions}):
        conn.execute(
            "INSERT INTO memory_proposals (child_cid, tool_name, arguments, memory_scope, created_at) "
            "VALUES ('child-1', 'skill_manage', ?, 'unresolved', 1)",
            (json.dumps(proposal),),
        )
    conn.commit()
    assert "ERR skill_needs_repetition" in _decide(gated, 1)
    assert "status=accepted" in _decide(gated, 2)
    origin = conn.execute("SELECT created_by_origin FROM skill_usage WHERE name='pr-review'").fetchone()[0]
    assert origin == "candidate_review"


def test_child_proposal_text_gates_run_at_queue_time(gated):
    from threadkeeper.tools.skills import proposal_quality_refusal

    arguments = {"action": "create", "name": "pr-review", "description": DESCRIPTION,
                 "content": BODY + "\nSee [[a-lesson]].\n"}
    assert proposal_quality_refusal(arguments, "shadow_review").startswith("ERR skill_wikilink")
    arguments["content"] = BODY
    assert proposal_quality_refusal(arguments, "shadow_review") == ""


def test_gates_off_restores_legacy_behaviour(gated, monkeypatch):
    monkeypatch.setattr(gated["skills_mod"], "SKILL_QUALITY_GATES", False)
    assert _create(gated, content="# Title\n\nSee [[a]].").startswith("ok path=SKILL.md")


def test_project_skill_patch_may_name_its_project(gated, monkeypatch):
    monkeypatch.setattr(gated["skills_mod"], "SKILL_PROJECT_TERMS", ("naris",))
    result = _create(
        gated, project="naris", description="Use when reviewing a Naris pull request before merge.",
    )
    assert result.startswith("ok path=SKILL.md")
    patched = _tool(gated, "skill_manage")(
        action="patch", name="pr-review", old_string="- Each finding reproduces.",
        new_string="- Each finding reproduces on the Naris stand.",
    )
    assert patched.startswith("ok")


def test_maintenance_writers_only_get_the_wikilink_rule(gated, monkeypatch):
    _as_loop(gated, monkeypatch, "curator")
    monkeypatch.setattr(gated["skills_mod"], "curator_skill_refusal", lambda name, action: "")
    assert _create(gated, content="# Merged umbrella\n\nT5a3 notes.").startswith("ok path=SKILL.md")
    second = _create(gated, name="other", content="# x\n\n[[a-lesson]]")
    assert second.startswith("ERR skill_wikilink")


def test_brief_shows_pending_skill_proposals(gated, monkeypatch):
    monkeypatch.setattr(gated["skills_mod"], "SESSION_SKILL_WRITES", "propose")
    assert _create(gated).startswith("ok proposal=1")
    from threadkeeper import brief

    rendered = brief.render_brief(gated["db"].get_db())
    assert "memory_proposals pending=1 (skills=1 lessons=0 other=0;" in rendered


def test_brief_counts_every_kind_of_pending_proposal(gated):
    """Lesson proposals from background agents waited unseen for weeks
    because the brief counted skill proposals only."""
    conn = gated["db"].get_db()
    for tool_name in ("lesson_append", "lesson_patch", "dialectic_claim"):
        conn.execute(
            "INSERT INTO memory_proposals "
            "(child_cid, tool_name, arguments, memory_scope, created_at) "
            "VALUES ('child', ?, '{}', 'unresolved', 1)",
            (tool_name,),
        )
    conn.commit()
    from threadkeeper import brief

    rendered = brief.render_brief(conn)

    assert "memory_proposals pending=3 (skills=0 lessons=2 other=1;" in rendered


def test_brief_leaves_out_proposals_of_another_project(gated):
    conn = gated["db"].get_db()
    conn.execute(
        "INSERT INTO memory_proposals "
        "(child_cid, tool_name, arguments, project_id, memory_scope, created_at) "
        "VALUES ('child', 'lesson_append', '{}', 'prj_aaaaaaaaaaaaaaaaaaaa', "
        "'project', 1)"
    )
    conn.commit()
    from threadkeeper import brief

    assert "memory_proposals pending=" not in brief.render_brief(conn)


def test_child_proposals_keep_the_per_pass_create_limit(fresh_mp, monkeypatch):
    from threadkeeper import config
    from threadkeeper.memory_access import token_digest

    conn = fresh_mp["db"].get_db()
    conn.execute(
        "INSERT INTO child_memory_grants VALUES (?,?,?,?,?,?,?)",
        ("child-9", "tk", token_digest("tok"), "propose", "", "spawned", 1),
    )
    conn.commit()
    monkeypatch.setenv("THREADKEEPER_FORCE_CID", "child-9")
    monkeypatch.setenv("THREADKEEPER_MEMORY_TOKEN", "tok")
    monkeypatch.setattr(config, "SPAWNED_CHILD", True)
    monkeypatch.setattr(config, "LEARNING_LOOP_SKILL_CREATE_LIMIT", 1)
    sm = fresh_mp["mcp"]._tool_manager._tools["skill_manage"].fn
    first = sm(action="create", name="one", description=DESCRIPTION, content=BODY)
    assert first.startswith("ok proposal=")
    second = sm(action="create", name="two", description=DESCRIPTION, content=BODY)
    assert second.startswith("ERR autonomous_skill_create_limit_exceeded origin=spawned")


def test_accepted_proposal_from_an_untrusted_child_gets_loop_gates(gated):
    import json

    conn = gated["db"].get_db()
    conn.execute(
        "INSERT INTO child_memory_grants VALUES ('child-2','tk','x','propose','','spawned',1)"
    )
    arguments = {"action": "create", "name": "pr-review", "description": DESCRIPTION, "content": BODY}
    conn.execute(
        "INSERT INTO memory_proposals (child_cid, tool_name, arguments, memory_scope, created_at) "
        "VALUES ('child-2', 'skill_manage', ?, 'unresolved', 1)",
        (json.dumps(arguments),),
    )
    conn.commit()
    assert "ERR skill_needs_repetition" in _decide(gated, 1)


def _lessons(pkg, *lessons):
    from threadkeeper import lessons as store
    for title, body in lessons:
        store.append_lesson(title, body)


UNRELATED_LESSONS = (
    ("Rotate leaked tokens before history cleanup",
     "Revoke and reissue a leaked credential before rewriting git history."),
    ("Pin toolchains on self-hosted runners",
     "Install exact Node and Python versions so a runner upgrade cannot break CI."),
)


def test_new_skill_that_restates_a_lesson_is_refused_unless_new_despite(gated, monkeypatch):
    sessions = _two_sessions(gated)
    _lessons(gated, *UNRELATED_LESSONS)
    _as_loop(gated, monkeypatch)
    assert _create(gated, evidence_sessions=sessions).startswith("ok"), "unrelated lessons pass"

    _lessons(gated, ("Reproduce every review finding before reporting it",
                     "When reviewing a pull request, run the failing check yourself; "
                     "a finding that does not reproduce wastes the author's time."))
    restated = _create(gated, name="pr-findings", evidence_sessions=sessions)
    slug = "reproduce-every-review-finding-before-reporting-it"
    assert restated.startswith(f"ERR skill_repeats_lesson lesson={slug}")
    accepted = _create(gated, name="pr-findings", evidence_sessions=sessions, new_despite=slug)
    assert accepted.startswith("ok")


def test_new_reference_file_must_be_linked_from_skill_md(gated, monkeypatch):
    from threadkeeper.skill_write_gates import patches_since_last_use

    _as_loop(gated, monkeypatch)
    assert _create(gated, evidence_sessions=_two_sessions(gated)).startswith("ok")
    sm = _tool(gated, "skill_manage")
    reference = {"action": "write_file", "name": "pr-review",
                 "sub_path": "references/flaky-checks.md",
                 "content": "# Flaky checks\n\nRerun a flaky check three times before you report it.\n"}
    assert sm(**reference).startswith("ERR skill_reference_unlinked sub_path=references/flaky-checks.md")

    pointer = sm(action="patch", name="pr-review", old_string="- Each finding reproduces.",
                 new_string="- Each finding reproduces.\n"
                            "- When a check is flaky, read references/flaky-checks.md.")
    assert pointer.startswith("ok"), "a pointer-only patch needs no failure evidence"
    assert sm(**reference).startswith("ok")
    conn = gated["db"].get_db()
    assert patches_since_last_use(conn, "pr-review") == 1, "the pointer does not count"


def test_child_reference_proposal_may_rely_on_its_pending_pointer(gated, monkeypatch):
    import json
    from threadkeeper.tools.skills import proposal_quality_refusal

    _as_loop(gated, monkeypatch)
    assert _create(gated, evidence_sessions=_two_sessions(gated)).startswith("ok")
    conn = gated["db"].get_db()
    arguments = {"action": "write_file", "name": "pr-review",
                 "sub_path": "references/flaky-checks.md", "content": "# Flaky checks\n\nRerun first.\n"}
    refusal = proposal_quality_refusal(arguments, "candidate_review", conn)
    assert refusal.startswith("ERR skill_reference_unlinked")

    patch = {"action": "patch", "name": "pr-review", "old_string": "- Each finding reproduces.",
             "new_string": "- Each finding reproduces.\n- Read references/flaky-checks.md for flaky checks."}
    conn.execute(
        "INSERT INTO memory_proposals (child_cid, tool_name, arguments, memory_scope, created_at) "
        "VALUES ('child-3', 'skill_manage', ?, 'unresolved', 1)",
        (json.dumps(patch),),
    )
    conn.commit()
    assert proposal_quality_refusal(arguments, "candidate_review", conn) == ""
