"""Only verified, strictly better revisions can enter a production skill root."""
import json
import time

import pytest

from tests.test_skills import _bootstrap_skills, _tool
from tests.test_skill_write_gates import _decide

NAME = "tab-check"
DESCRIPTION = "Use when validating browser navigation."
REQUEST = "How do I test that a click opens another tab if the old tab stays visible?"
RULES = ["Checks new tab count", "Verify target URL", "Preserve first tab"]


@pytest.fixture
def setup_gate(monkeypatch, tmp_path):
    pkg = _bootstrap_skills(tmp_path, monkeypatch)
    from threadkeeper import config, skill_history
    root = tmp_path / "private"
    from threadkeeper import caliper_client
    client = caliper_client.Client("codex", "codex", "judge-model")
    monkeypatch.setattr(caliper_client, "select_client", lambda model: client)
    monkeypatch.setattr(config, "SKILL_HISTORY_GATE", True)
    monkeypatch.setattr(config, "CURATOR_CALIPER_DIR", root)
    monkeypatch.setattr(config, "CURATOR_CALIPER_MODEL", "judge-model")
    monkeypatch.setattr(skill_history, "retrieve_dialogs", lambda *a, **k: [])
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO dialog_messages(uuid,source,session_id,role,content,created_at,memory_scope) "
        "VALUES ('task','codex','user-session','user',?,?,'global')", (REQUEST, int(time.time())),
    )
    conn.commit()
    pkg.update(root=root, conn=conn, md=pkg["skills_root"] / NAME / "SKILL.md")
    return pkg


def create(pkg, **args):
    return _tool(pkg, "skill_manage")(
        "create", NAME, description=DESCRIPTION, content="# Validate the new tab",
        evidence_sessions="user-session", **args,
    )


def fake_caliper(monkeypatch, failure=""):
    from threadkeeper import caliper_runner, history_caliper
    calls = []

    def run(client, skill, tasks, *, control, repetitions, attempt_timeout):
        name, model = skill.name, client.model
        phase = "without" if control else "with"
        if tasks[0]["prompt"].startswith(history_caliper.SELECT):
            phase = "plan"
        if tasks[0]["prompt"].startswith(history_caliper.GRADE):
            phase = "grade"
        calls.append(phase)
        if failure == "offline":
            raise OSError("private connection details")
        results = []
        for entry in tasks:
            attempts = [_attempt(entry, phase, failure) for _ in range(repetitions)]
            results.append({"task_name": entry["name"], "attempts": attempts})
        meta = dict(
            backend="codex", model=model, cli_version="1", user_customizations=False,
            k=repetitions, ablated=[name] if control else [],
        )
        if failure == "model" and phase == "with":
            meta["model"] = "other"
        return {"run": meta, "task_results": results}

    monkeypatch.setattr(caliper_runner, "run_arm", run)
    return calls


def _attempt(entry, phase, failure):
    data = json.loads(entry["prompt"].rsplit("\n\n", 1)[1])
    if phase == "plan":
        assert data["requests"] == {"0": REQUEST}
        index = 77 if failure == "made_up" else 0
        output = json.dumps([] if failure == "unrelated" else [{"index": index, "criteria": RULES}])
    elif phase == "grade":
        assert data["criteria"] == RULES
        marks = {key: ("111" if answer == "specific" else "100")
                 for key, answer in data["answers"].items()}
        output = "{}" if failure == "bad_vote" else json.dumps(marks)
    else:
        assert data == REQUEST
        better = "without" if failure == "worse" else "with"
        output = "specific" if phase == better and failure != "tie" else "generic"
    loaded = phase == "with" and failure != "unloaded"
    return dict(output=output, activated=[NAME] if loaded else [], outcome="pass",
                cheated=failure == "cheat")


def test_accept_exact_revision_after_blind_comparison(setup_gate, monkeypatch):
    pkg = setup_gate
    calls = fake_caliper(monkeypatch)
    assert create(pkg).startswith("ok")
    assert calls[0] == "plan" and calls[-1] == "grade"
    assert sorted(calls[1:3]) == ["with", "without"]
    from threadkeeper.skill_audit import _tree_hash
    receipt, = (pkg["root"] / "publication").glob("*.json")
    proof = json.loads(receipt.read_text())
    assert proof["passed"] and proof["tree"] == _tree_hash(pkg["md"].parent)
    assert pkg["conn"].execute(
        "SELECT target FROM events WHERE kind='caliper_comparison'"
    ).fetchone()[0] == "improved"
    assert (proof["cases"][0]["with"], proof["cases"][0]["without"]) == (9, 3)
    assert REQUEST not in receipt.read_text()
    assert not list(pkg["root"].glob("assessment-*"))


@pytest.mark.parametrize("failure", [
    "offline", "tie", "worse", "unloaded", "bad_vote", "made_up", "unrelated", "model", "cheat",
])
def test_failure_never_publishes_even_with_force(setup_gate, monkeypatch, failure):
    fake_caliper(monkeypatch, failure)
    result = create(setup_gate, force=True)
    assert result.startswith("ERR skill_history_gate"), result
    assert "private connection" not in result
    assert not setup_gate["md"].exists()
    if failure == "tie":
        assert setup_gate["conn"].execute(
            "SELECT target FROM events WHERE kind='caliper_comparison'"
        ).fetchone()[0] == "no_improvement"
    assert not setup_gate["conn"].execute("SELECT 1 FROM skill_usage WHERE name=?", (NAME,)).fetchone()


def test_proposal_acceptance_does_not_skip_replay(setup_gate, monkeypatch):
    from threadkeeper.tools import skills
    monkeypatch.setattr(skills, "SESSION_SKILL_WRITES", "propose")
    calls = fake_caliper(monkeypatch, "tie")
    assert "status=pending" in create(setup_gate)
    assert not calls
    assert "status=failed" in _decide(setup_gate, 1)
    assert calls[-1] == "grade"
    assert not setup_gate["md"].exists()


def test_no_history_never_runs_model(setup_gate, monkeypatch):
    calls = fake_caliper(monkeypatch)
    setup_gate["conn"].execute("UPDATE dialog_messages SET deleted=1")
    setup_gate["conn"].commit()
    assert "no_eligible_history" in create(setup_gate)
    assert not calls


def test_recheck_patches_and_support_files(setup_gate, monkeypatch):
    pkg = setup_gate
    fake_caliper(monkeypatch)
    assert create(pkg).startswith("ok")
    fake_caliper(monkeypatch, "tie")
    original = pkg["md"].read_bytes()
    write = _tool(pkg, "skill_manage")
    assert "no_improvement" in write("patch", NAME, old_string="new tab", new_string="next tab",
                                     evidence_sessions="user-session")
    assert "no_improvement" in write("write_file", NAME, sub_path="references/tab.md",
                                     content="Reload", evidence_sessions="user-session")
    assert not (pkg["md"].parent / "references").exists()
    assert pkg["md"].read_bytes() == original


def test_user_only_and_sanitized(setup_gate, monkeypatch):
    from threadkeeper import skill_history as h
    assert not h.clean_request("You were spawned in the background. " + REQUEST)
    assert not h.clean_request("[tool_result] " + REQUEST)
    assert not h.clean_request("Authorization: Bearer abcdef1234567890")
    assert "somebody@" not in h.clean_request(REQUEST + " somebody@example.org")
    conn = setup_gate["conn"]
    conn.execute("UPDATE dialog_messages SET role='assistant'")
    assert not h.candidate_turns(conn, DESCRIPTION, "dialog:task", "", "codex")
    conn.execute("UPDATE dialog_messages SET role='user'")
    monkeypatch.setattr(h, "is_harvest_excluded_session", lambda *_: True)
    assert not h.candidate_turns(conn, DESCRIPTION, "dialog:task", "", "codex")
    conn.rollback()


def test_regression_on_one_task_cannot_be_averaged_away():
    from threadkeeper.skill_publication import improved
    assert not improved([{"without": 1, "with": 9}, {"without": 5, "with": 4}])



def test_cannot_mark_an_external_skill_after_refusal(setup_gate, tmp_path):
    pkg = setup_gate
    folder = tmp_path / "external"
    folder.mkdir()
    (folder / "SKILL.md").write_text(f"---\nname: {NAME}\ndescription: {DESCRIPTION}\n---\nTest")
    mark = _tool(pkg, "mark_skill_materialized")
    assert "external_skill_not_published" in mark("T001", str(folder))
    assert not pkg["md"].exists()
    assert not pkg["conn"].execute("SELECT 1 FROM events WHERE kind='skill_materialized'").fetchone()


def test_stale_tree_is_rejected(setup_gate, monkeypatch):
    from threadkeeper.history_caliper import Replay

    pkg = setup_gate
    fake_caliper(monkeypatch)

    def change_during_test(self, cases):
        (self.base / "input" / "frozen" / NAME / "SKILL.md").write_text("different")
        return [{"without": 1, "with": 9}]

    monkeypatch.setattr(Replay, "compare", change_during_test)
    assert "stale_or_incomplete" in create(pkg)
    assert not pkg["md"].exists()


def test_import_refusal_precedes_database_commit(setup_gate, tmp_path, monkeypatch):
    from tests.test_semantic_bundle import _copy_empty_store
    from threadkeeper import caliper_client
    from threadkeeper.semantic_bundle import (
        SemanticBundleError, export_semantic_bundle, import_semantic_bundle,
    )

    pkg = setup_gate
    fake_caliper(monkeypatch)
    assert create(pkg).startswith("ok")
    source = pkg["conn"]
    bundle = tmp_path / "source.bundle"
    export_semantic_bundle(bundle, source=source, source_namespace="test")
    source.execute("DELETE FROM skill_usage")
    source.commit()
    dest = _copy_empty_store(source, tmp_path / "other.sqlite")
    def offline(model):
        raise caliper_client.ClientUnavailable(caliper_client.LOGIN_HINT)

    monkeypatch.setattr(caliper_client, "select_client", offline)
    with pytest.raises(SemanticBundleError, match="cli_login_required"):
        import_semantic_bundle(bundle, destination=dest, dry_run=False)
    assert not dest.execute("SELECT 1 FROM skill_usage").fetchone()


def test_possible_secret_in_support_file_stops_before_first_request(setup_gate, monkeypatch):
    from threadkeeper.skill_publication import publication_refusal

    calls = fake_caliper(monkeypatch)
    md = setup_gate["md"]
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(f"---\nname: {NAME}\ndescription: {DESCRIPTION}\n---\nCheck navigation.")
    private = "private-example-only"
    refusal = publication_refusal(
        setup_gate["conn"], NAME, md.parent,
        change=("guide.md", "Authorization: Bearer " + private),
    )
    assert "possible_secret_in_skill" in refusal
    assert private not in refusal and not calls
    assert not list(setup_gate["root"].glob("assessment-*"))


def test_default_proof_path_uses_database_directory(setup_gate, monkeypatch, tmp_path):
    from threadkeeper import config

    monkeypatch.setattr(config, "CURATOR_CALIPER_DIR", None)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "store" / "db.sqlite")
    fake_caliper(monkeypatch)
    assert create(setup_gate).startswith("ok")
    root = config.DB_PATH.parent / "caliper"
    assert not (root / "auth").exists()
    receipt, = (root / "publication").glob("*.json")
    assert receipt.stat().st_mode & 0o077 == 0
    assert json.loads(receipt.read_text())["runtime"][-1] == "codex"
