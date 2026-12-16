"""Only verified, strictly better revisions can enter a production skill root."""
import json
import time

import pytest
import yaml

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
    login = root / "auth" / "caliper"
    login.mkdir(parents=True, mode=0o700)
    login.chmod(0o700)
    (login / "chatgpt.json").write_text("{}")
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
    from threadkeeper import curator_skill_eval
    calls = []

    def run(auth, inputs, outputs, arm, name, model, *, repetitions, attempt_timeout):
        phase = outputs.name
        calls.append(phase)
        if failure == "offline":
            raise OSError("private connection details")
        tasks = yaml.safe_load((inputs / f"{arm}.eval.yaml").read_text())["tasks"]
        results = []
        for entry in tasks:
            attempts = [_attempt(entry, phase, failure) for _ in range(repetitions)]
            results.append({"task_name": entry["name"], "attempts": attempts})
        meta = dict(
            backend="codex", model=model, cli_version="1", user_customizations=False,
            k=repetitions, ablated=[name] if arm == "control" else [],
        )
        if failure == "model" and phase == "with":
            meta["model"] = "other"
        (outputs / "run.json").write_text(json.dumps({"run": meta, "task_results": results}))

    monkeypatch.setattr(curator_skill_eval, "_docker_run", run)
    return calls


def _attempt(entry, phase, failure):
    import shlex
    data = json.loads(shlex.split(entry["setup"])[2])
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


def test_no_history_or_config_never_runs_model(setup_gate, monkeypatch):
    from threadkeeper import config
    calls = fake_caliper(monkeypatch)
    setup_gate["conn"].execute("UPDATE dialog_messages SET deleted=1")
    setup_gate["conn"].commit()
    assert "no_eligible_history" in create(setup_gate)
    monkeypatch.setattr(config, "CURATOR_CALIPER_DIR", None)
    assert "caliper_not_configured" in create(setup_gate)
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
    assert not h.candidate_turns(conn, DESCRIPTION, "dialog:task", "")
    conn.execute("UPDATE dialog_messages SET role='user'")
    monkeypatch.setattr(h, "is_harvest_excluded_session", lambda *_: True)
    assert not h.candidate_turns(conn, DESCRIPTION, "dialog:task", "")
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
    from threadkeeper import config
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
    monkeypatch.setattr(config, "CURATOR_CALIPER_DIR", None)
    with pytest.raises(SemanticBundleError, match="caliper_not_configured"):
        import_semantic_bundle(bundle, destination=dest, dry_run=False)
    assert not dest.execute("SELECT 1 FROM skill_usage").fetchone()
