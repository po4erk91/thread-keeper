"""Git worktree isolation on the shared spawn path."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


_FAKE_CID = "aaaa0000-bbbb-1111-cccc-222233334444"


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "tracked.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "tracked.txt")
    _git(repo, "commit", "-m", "base")
    return repo


def _configure_spawn(monkeypatch, pkg):
    import threadkeeper.identity as identity
    import threadkeeper.spawn_config as spawn_config
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(spawn_mod, "_claude_bin", lambda: "/bin/true")
    monkeypatch.setattr(identity, "_active_cli", "claude")
    monkeypatch.setattr(
        spawn_config, "resolve_agent", lambda role, active_cli=None: "claude"
    )
    monkeypatch.setattr(spawn_config, "resolve_model", lambda cli, role="": "")
    return spawn_mod


def test_git_spawns_get_distinct_branch_worktrees(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    repo = _init_repo(pkg["tmp"])
    spawn_mod = _configure_spawn(monkeypatch, pkg)
    child_cwds: list[Path] = []

    class _FakePopen:
        def __init__(self, _args, **kwargs):
            child_cwds.append(Path(kwargs["cwd"]))
            self.pid = 4200 + len(child_cwds)

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _FakePopen)

    first = spawn_mod.spawn(
        prompt="first child", cwd=str(repo), visible=False, capture_output=False
    )
    second = spawn_mod.spawn(
        prompt="second child", cwd=str(repo), visible=False, capture_output=False
    )

    assert first.startswith("ok task="), first
    assert second.startswith("ok task="), second
    assert len(child_cwds) == 2
    assert child_cwds[0] != child_cwds[1]
    assert all(path != repo and path.is_dir() for path in child_cwds)
    roots = [
        spawn_mod._git_result(["rev-parse", "--show-toplevel"], path)[0]
        for path in child_cwds
    ]
    assert roots == [str(path) for path in child_cwds]
    branches = [
        spawn_mod._git_result(["branch", "--show-current"], path)[0]
        for path in child_cwds
    ]
    assert len(set(branches)) == 2
    assert all(branch.startswith("threadkeeper/spawn-tk_") for branch in branches)
    claims = pkg["db"].get_db().execute("SELECT * FROM task_worktrees").fetchall()
    assert {row["path"] for row in claims} == {str(path) for path in child_cwds}
    assert {row["branch"] for row in claims} == set(branches)
    assert all(row["path_ino"] and not row["eligible"] for row in claims)
    assert spawn_mod._git_result(
        ["status", "--porcelain", "--untracked-files=no"], repo
    )[0] == ""


def test_dirty_git_checkout_is_refused_before_child_launch(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    repo = _init_repo(pkg["tmp"])
    spawn_mod = _configure_spawn(monkeypatch, pkg)
    (repo / "tracked.txt").write_text("uncommitted\n", encoding="utf-8")

    def _unexpected_launch(*_args, **_kwargs):
        raise AssertionError("dirty checkout must be rejected before Popen")

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", _unexpected_launch)

    out = spawn_mod.spawn(
        prompt="must not launch", cwd=str(repo), visible=False, capture_output=False
    )

    assert out == "ERR spawn_dirty_worktree mode=git"
    worktrees, err = spawn_mod._git_result(
        ["worktree", "list", "--porcelain"], repo
    )
    assert not err
    assert worktrees.count("worktree ") == 1
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_failed_launch_keeps_owned_cleanup_retry(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    repo = _init_repo(pkg["tmp"])
    spawn_mod = _configure_spawn(monkeypatch, pkg)

    def fail_launch(*args, **kwargs):
        raise OSError("injected launch failure")

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", fail_launch)
    output = spawn_mod.spawn(prompt="failed launch", cwd=str(repo), visible=False,
                             capture_output=False)
    assert "ERR spawn_failed=" in output
    conn = pkg["db"].get_db()
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
    claim = conn.execute("SELECT * FROM task_worktrees").fetchone()
    assert claim["eligible"] == 1
    assert claim["path_ino"]
    consolidate = pkg["mcp"]._tool_manager._tools["consolidate"].fn
    assert "worktrees_removed=1" in consolidate(dry_run=False)
    assert not Path(claim["path"]).exists()


def _audit_repo(tmp_path: Path) -> tuple[Path, Path, str]:
    upstream = _init_repo(tmp_path)
    _git(upstream, "checkout", "-b", "stable")
    old = _git(upstream, "rev-parse", "HEAD")
    clone = tmp_path / "pinned"
    subprocess.run(["git", "clone", "--quiet", str(upstream), str(clone)], check=True)
    _git(clone, "checkout", "--detach", old)
    (upstream / "tracked.txt").write_text("current\n", encoding="utf-8")
    _git(upstream, "add", "tracked.txt")
    _git(upstream, "commit", "-m", "current")
    return upstream, clone, old


def _audit_launch(monkeypatch, pkg, repo, base="stable", failure=""):
    import threadkeeper.evolve_daemon as daemon

    spawn_mod = _configure_spawn(monkeypatch, pkg)
    monkeypatch.setattr(daemon, "_base_branch_name", lambda: base)
    monkeypatch.setattr(daemon, "_roadmap_doc_pr_context", lambda *_: (
        "docs/roadmap-audit-existing", "existing open PR"))
    monkeypatch.setattr(
        spawn_mod, "_install_gh_safety_wrapper", lambda _: (pkg["tmp"], "gh")
    )
    launches = []
    git_result = spawn_mod._git_result

    def failing_git(args, cwd):
        is_resolve = args[:2] == ["rev-parse", "--verify"]
        if failure == "unresolved" and is_resolve and "refs/threadkeeper/audit/" in args[-1]:
            return "", "injected unresolved base"
        status_cmd = ["status", "--porcelain", "--untracked-files=all", "--ignored=matching"]
        if failure == "unsafe" and args == status_cmd:
            return "?? local-work", ""
        if failure == "checkout" and args[:2] == ["reset", "--hard"]:
            return "", "injected checkout failure"
        head_cmd = ["rev-parse", "--verify", "HEAD^{commit}"]
        if failure == "verification" and args == head_cmd:
            return "", "injected verification failure"
        return git_result(args, cwd)

    if failure:
        monkeypatch.setattr(spawn_mod, "_git_result", failing_git)

    class FakePopen:
        def __init__(self, _args, **kwargs):
            cwd = Path(kwargs["cwd"])
            launches.append((cwd, (cwd / "tracked.txt").read_text()))
            self.pid = 4201

    monkeypatch.setattr(spawn_mod.subprocess, "Popen", FakePopen)
    result = daemon._spawn_audit(repo, [], "")
    return spawn_mod, launches, result


def test_audit_launch_reads_fetched_configured_base(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    upstream, repo, old = _audit_repo(pkg["tmp"])
    _git(upstream, "branch", "docs/roadmap-audit-existing")
    other = pkg["tmp"] / "other-worktree"
    _git(repo, "worktree", "add", "--detach", str(other), old)
    from threadkeeper import evolve_daemon as daemon
    monkeypatch.setattr(daemon, "_base_branch_name", lambda: "stable")
    assert _git(repo, "rev-parse", "HEAD") == old
    assert daemon._review_base_head(repo) == (_git(upstream, "rev-parse", "stable"), "")
    spawn_mod, launches, result = _audit_launch(monkeypatch, pkg, repo)
    assert result.startswith("spawned audit"), result
    assert len(launches) == 1
    audit, contents = launches[0]
    assert contents == "current\n"
    assert spawn_mod._git_result(["rev-parse", "HEAD"], audit)[0] == (
        spawn_mod._git_result(["rev-parse", "stable"], upstream)[0]
    )
    assert spawn_mod._git_result(["rev-parse", "HEAD"], repo)[0] == old
    assert spawn_mod._git_result(["rev-parse", "HEAD"], other)[0] == old
    assert (repo / "tracked.txt").read_text() == "base\n"
    prompt = pkg["db"].get_db().execute(
        "SELECT prompt FROM tasks ORDER BY started_at DESC LIMIT 1"
    ).fetchone()[0]
    assert "git checkout docs/roadmap-audit-existing" in prompt
    assert not spawn_mod._git_result(["for-each-ref", "refs/threadkeeper/audit"], repo)[0]
    from threadkeeper.task_worktrees import inspect_worktree
    conn = pkg["db"].get_db()
    conn.execute("UPDATE tasks SET ended_at=1")
    row = dict(conn.execute("SELECT * FROM task_worktrees").fetchone())
    result = inspect_worktree(conn, row, pkg["config"].TASK_LOG_DIR, {row["task_id"]})
    assert result["status"] == "candidate", result
    # Execute the actual prompt's branch-reuse recipe against the remote branch.
    import textwrap
    recipe = prompt.split("   branch when it already exists:\n", 1)[1].split(
        "   Do not implement product/code fixes", 1
    )[0]
    monkeypatch.setattr(spawn_mod.subprocess, "Popen", spawn_mod._GIT_POPEN)
    subprocess.run(["sh", "-c", textwrap.dedent(recipe)], cwd=audit, check=True)
    assert _git(audit, "branch", "--show-current") == "docs/roadmap-audit-existing"
    assert _git(other, "rev-parse", "HEAD") == old


def test_audit_launch_fails_before_reads_when_base_fetch_fails(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    _, repo, old = _audit_repo(pkg["tmp"])
    spawn_mod, launches, result = _audit_launch(monkeypatch, pkg, repo, base="missing")
    assert result.startswith("spawn_error:") and "audit_snapshot_fetch_failed" in result
    assert launches == []
    assert spawn_mod._git_result(["rev-parse", "HEAD"], repo)[0] == old
    assert pkg["db"].get_db().execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


@pytest.mark.parametrize("failure", ["unresolved", "unsafe", "checkout", "verification"])
def test_audit_preparation_failure_never_launches_reader(mp_with_cid, monkeypatch, failure):
    pkg = mp_with_cid(_FAKE_CID)
    _, repo, old = _audit_repo(pkg["tmp"])
    spawn_mod, launches, result = _audit_launch(monkeypatch, pkg, repo, failure=failure)
    assert result.startswith("spawn_error:") and "audit_snapshot_" in result
    assert launches == []
    assert spawn_mod._git_result(["rev-parse", "HEAD"], repo)[0] == old
    assert pkg["db"].get_db().execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_audit_preparation_rejects_unverifiable_and_unsafe_worktrees(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    _, repo, _ = _audit_repo(pkg["tmp"])
    spawn_mod = _configure_spawn(monkeypatch, pkg)
    plan, error = spawn_mod._spawn_worktree_plan(str(repo), "tk_audit_verify")
    assert not error
    assert not spawn_mod._create_spawn_worktree(plan)
    (plan.path / "untracked").write_text("local work")
    assert "audit_snapshot_unsafe" in spawn_mod._prepare_audit_worktree(plan, "stable")
    (plan.path / "untracked").unlink()
    excludes = pkg["tmp"] / "excludes"
    excludes.write_text("ignored-work\n")
    assert not spawn_mod._git_result(["config", "core.excludesFile", str(excludes)], repo)[1]
    (plan.path / "ignored-work").write_text("keep this work")
    assert "audit_snapshot_unsafe" in spawn_mod._prepare_audit_worktree(plan, "stable")
    assert (plan.path / "ignored-work").read_text() == "keep this work"
    (plan.path / "ignored-work").unlink()
    git_result = spawn_mod._git_result

    def fail_verification(args, cwd):
        if args == ["rev-parse", "--verify", "HEAD^{commit}"]:
            return "", "injected verification failure"
        return git_result(args, cwd)

    monkeypatch.setattr(spawn_mod, "_git_result", fail_verification)
    assert "audit_snapshot_verification_failed" in spawn_mod._prepare_audit_worktree(plan, "stable")
