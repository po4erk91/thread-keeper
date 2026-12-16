"""Test isolation. Each test gets a fresh sqlite at $TMPDIR + a stub
~/.claude/projects so live ingest never touches the user's real data."""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import zlib
from pathlib import Path

import pytest


def pytest_sessionstart(session):
    """Isolate imports during collection before per-test fixtures can run."""
    sandbox = tempfile.TemporaryDirectory(prefix="threadkeeper-pytest-")
    session.config._threadkeeper_collection_sandbox = sandbox
    os.environ.update(_force_clean_env(Path(sandbox.name)))
    for key in ("THREADKEEPER_TOOL_PARENT_ALLOWLIST", "THREADKEEPER_FORCE_CID"):
        os.environ.pop(key, None)


def pytest_unconfigure(config):
    sandbox = getattr(config, "_threadkeeper_collection_sandbox", None)
    if sandbox is not None:
        sandbox.cleanup()


def shard_of(nodeid: str, total: int) -> int:
    """1-based shard for a test id; stable across runs, machines, and Pythons."""
    return zlib.crc32(nodeid.encode("utf-8")) % total + 1


def pytest_collection_modifyitems(config, items):
    """Keep only this CI shard's tests when THREADKEEPER_TEST_SHARD=k/n.

    CI splits the suite across parallel jobs instead of xdist workers: every
    shard still runs `--forked`, so each test keeps its own process (the
    per-test package re-import leaks native thread pools in a long-lived
    worker interpreter).
    """
    spec = os.environ.get("THREADKEEPER_TEST_SHARD", "").strip()
    if not spec:
        return
    try:
        index, total = (int(part) for part in spec.split("/", 1))
    except ValueError:
        raise pytest.UsageError(
            f"THREADKEEPER_TEST_SHARD must look like k/n, got {spec!r}"
        )
    if not 1 <= index <= total:
        raise pytest.UsageError(f"THREADKEEPER_TEST_SHARD out of range: {spec!r}")
    keep, drop = [], []
    for item in items:
        (keep if shard_of(item.nodeid, total) == index else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


@pytest.fixture(autouse=True)
def isolated_cli_homes(tmp_path, monkeypatch):
    """Keep adapter defaults like ~/.codex/skills inside the test tmpdir.

    Multi-mirror code resolves several CLI homes even when a fixture only
    overrides CLAUDE_SKILLS_DIR. Without an isolated HOME/CODEX_HOME, unit
    tests can leak throwaway skills into the developer's real CLI stores.
    """
    home = tmp_path / ".threadkeeper-test-home"
    home.mkdir(parents=True, exist_ok=True)
    for key in ("THREADKEEPER_MEMORY_TOKEN", "THREADKEEPER_MEMORY_ACCESS",
                "THREADKEEPER_MEMORY_NAMESPACE", "THREADKEEPER_TOOL_PARENT_ALLOWLIST",
                "THREADKEEPER_TOOL_INCLUDE", "THREADKEEPER_TOOL_EXCLUDE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("THREADKEEPER_SPAWNED_CHILD", "0")
    monkeypatch.setenv("THREADKEEPER_WRITE_ORIGIN", "foreground")
    monkeypatch.setenv("THREADKEEPER_TOOL_PROFILE", "full")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    # Model snapshots are large and immutable. Reuse one cache across the
    # per-test HOME sandboxes so a normal local full-suite run downloads the
    # pinned artifact once rather than once per semantic test. CI's explicit
    # workspace cache continues to win when supplied.
    if "THREADKEEPER_EMBED_CACHE_DIR" not in os.environ:
        monkeypatch.setenv(
            "THREADKEEPER_EMBED_CACHE_DIR",
            str(Path(tempfile.gettempdir()) / "threadkeeper-test-hf-cache"),
        )
    monkeypatch.setenv("THREADKEEPER_AUTO_UPDATE_INTERVAL_S", "0")
    monkeypatch.setenv("THREADKEEPER_SKILL_UPDATE_INTERVAL_S", "0")
    # Skill quality gates, the session proposal queue and reviewer canaries
    # have dedicated tests that switch them on. Other tests write free-form
    # fixture skills directly and run fixed reviewer prompts.
    monkeypatch.setenv("THREADKEEPER_SKILL_HISTORY_GATE", "0")
    monkeypatch.setenv("THREADKEEPER_SKILL_QUALITY_GATES", "0")
    monkeypatch.setenv("THREADKEEPER_SESSION_SKILL_WRITES", "direct")
    monkeypatch.setenv("THREADKEEPER_CANDIDATE_REVIEW_CANARY_EVERY", "0")
    monkeypatch.delenv("THREADKEEPER_EXTRA_SKILLS_DIRS", raising=False)
    # Test fixtures need the foreground server defaults. A host process may
    # pass child-only tool and writer settings that change the behavior under
    # test or remove tools the fixture exercises.
    monkeypatch.delenv("THREADKEEPER_TOOL_PROFILE", raising=False)
    monkeypatch.delenv("THREADKEEPER_TOOL_INCLUDE", raising=False)
    monkeypatch.delenv("THREADKEEPER_TOOL_EXCLUDE", raising=False)
    monkeypatch.delenv("THREADKEEPER_TOOL_PARENT_ALLOWLIST", raising=False)
    monkeypatch.delenv("THREADKEEPER_CHILD_TOOL_PROFILE", raising=False)
    monkeypatch.delenv("THREADKEEPER_SPAWNED_CHILD", raising=False)
    monkeypatch.delenv("THREADKEEPER_WRITE_ORIGIN", raising=False)


@pytest.fixture(autouse=True)
def _drop_embed_model_after_test():
    """Drop any embedding model loaded during the test (memory hygiene).

    The ONNX backend (fastembed) holds an onnxruntime InferenceSession with a
    native thread pool; the per-test sys.modules re-import (see _bootstrap_mp)
    would otherwise let those pile up. CI runs `pytest --forked` so each test is
    process-isolated (the reliable cure for native-resource accumulation — see
    .github/workflows/test.yml); this teardown just keeps non-forked local runs
    of large subsets from ballooning. Best-effort.
    """
    yield
    import gc
    import sys as _sys
    emb = _sys.modules.get("threadkeeper.embeddings")
    if emb is not None:
        try:
            emb.unload_model()
        except Exception:
            pass
    gc.collect()


def _force_clean_env(tmp_root: Path) -> dict[str, str]:
    """Env knobs that must be set before threadkeeper.config imports.

    All background daemons are disabled in tests. Each test calls
    re-import via `del sys.modules` for isolation; daemons started
    inside that re-imported module survive the reload as zombie
    threads (Python keeps them alive as daemon=True) and continue
    pinging sqlite with stale references. Across hundreds of tests
    this becomes DB lock contention and eventually a hang.
    """
    return {
        "THREADKEEPER_DB": str(tmp_root / "db.sqlite"),
        "THREADKEEPER_ISOLATED_DB": "1",
        "THREADKEEPER_MENUBAR_AUTO_LAUNCH": "0",
        "THREADKEEPER_SKILL_HISTORY_GATE": "0",
        "CLAUDE_PROJECTS_DIR": str(tmp_root / "fake_claude_projects"),
        # A suite run from a host-spawned child inherits THREADKEEPER_ROLE=host;
        # tests must start as an ordinary server unless they opt in.
        "THREADKEEPER_ROLE": "server",
        "THREADKEEPER_SPAWNED_CHILD": "0",
        "THREADKEEPER_WRITE_ORIGIN": "foreground",
        "THREADKEEPER_MEMORY_TOKEN": "",
        "THREADKEEPER_MEMORY_ACCESS": "",
        "THREADKEEPER_MEMORY_NAMESPACE": "",
        "THREADKEEPER_TOOL_PROFILE": "full",
        "THREADKEEPER_TOOL_INCLUDE": "",
        "THREADKEEPER_TOOL_EXCLUDE": "",
        # Hard kill-switch (BACKGROUND_DAEMONS_ALLOWED=False) so a tool call's
        # _ensure_session never starts a real daemon thread — not even when a
        # test monkeypatches a single daemon's POLL_S back to >0 (e.g. the
        # memory_guard status test). A leaked daemon=True thread outlives the
        # per-test sys.modules re-import and SIGTERMs real processes.
        "THREADKEEPER_DISABLE_BG_DAEMONS": "1",
        "THREADKEEPER_AUTO_UPDATE_INTERVAL_S": "0",  # disable auto-update daemon
        "THREADKEEPER_SKILL_UPDATE_INTERVAL_S": "0",  # disable skill-updater daemon
        "THREADKEEPER_INGEST_INTERVAL_S": "0",   # disable bg ingest daemon
        "THREADKEEPER_INGEST_CAP": "0",          # don't ingest at session start
        "THREADKEEPER_SKILL_WATCH_INTERVAL_S": "0",  # disable skill_watcher
        "THREADKEEPER_SPAWN_BUDGET_POLL_S": "0",     # disable spawn_budget daemon
        "THREADKEEPER_MEMORY_GUARD_POLL_S": "0",     # disable memory_guard daemon
        "THREADKEEPER_SEARCH_PROXY_POLL_S": "0",     # disable search_proxy daemon
        "THREADKEEPER_SHADOW_REVIEW_INTERVAL_S": "0",  # disable shadow daemon
        "THREADKEEPER_CURATOR_INTERVAL_S": "0",       # disable curator daemon
        "THREADKEEPER_MODEL_ROUTER_INTERVAL_S": "0",  # disable model-router daemon
        "THREADKEEPER_CURATOR_MANAGE_FOREGROUND_SKILLS": "0",
        "THREADKEEPER_EXTRACT_INTERVAL_S": "0",       # disable extract daemon
        "THREADKEEPER_CANDIDATE_REVIEW_INTERVAL_S": "0",  # disable candidate-reviewer daemon
        "THREADKEEPER_PROPOSAL_REVIEW_INTERVAL_S": "0",  # disable proposal-reviewer daemon
        "THREADKEEPER_PROBE_INTERVAL_S": "0",         # disable probe daemon
        "THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S": "0", # disable evolve reviewer daemon
        "THREADKEEPER_THREAD_JANITOR_INTERVAL_S": "0",  # disable thread-janitor daemon
        "THREADKEEPER_CONFIG_WATCH_INTERVAL_S": "0",  # disable config_watcher daemon (#31)
        "THREADKEEPER_LESSONS": str(tmp_root / "lessons.md"),  # tempdir lessons
        "THREADKEEPER_TASK_LOG_DIR": str(tmp_root / "tasks"),
        "THREADKEEPER_CLIENT": "pytest",
        # The ONNX embedding backend (fastembed) pulls tokenizers + onnxruntime,
        # which each spawn native thread pools (tokenizers via rayon). The
        # per-test sys.modules wipe + re-import (see _bootstrap_mp) orphans those
        # pools; orphaned rayon workers deadlock sqlite connection finalize on
        # the next re-import. Disabling the parallel pools keeps re-imports clean.
        "TOKENIZERS_PARALLELISM": "false",
        "OMP_NUM_THREADS": "1",
    }


def _bootstrap_mp(tmp_path, monkeypatch, force_cid: str = ""):
    """Shared bootstrap: clean env, optional FORCE_CID, fresh package import."""
    env = _force_clean_env(tmp_path)
    if force_cid:
        env["THREADKEEPER_FORCE_CID"] = force_cid
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    Path(env["CLAUDE_PROJECTS_DIR"]).mkdir(parents=True, exist_ok=True)

    for name in [m for m in list(sys.modules) if m.startswith("threadkeeper")]:
        del sys.modules[name]

    import threadkeeper.server  # noqa: F401
    from threadkeeper import _mcp, identity, db, brief, config

    # Mechanical invariant: no test ever provisions the real evolve checkout.
    # The isolation default (#164/#214) resolves the evolve repo to an
    # UNprovisioned managed checkout (~/.threadkeeper/evolve-repo); any tool
    # that runs the apply/reviewer path (e.g. the evolve_apply* tools in the
    # tool-smoke sweep) would then do a real `git clone` + venv + `pip install`
    # (~25 s/call) against a shared dir. Pin a ready tmp checkout instead.
    # Tests that exercise repo resolution itself use their own bootstrap.
    from threadkeeper import evolve_applier as _ea
    _repo = tmp_path / "evolve-repo"
    monkeypatch.setattr(_ea, "_resolve_repo_root", lambda: _repo)
    monkeypatch.setattr(_ea, "_is_git_repo", lambda p: True)

    return {
        "mcp": _mcp.mcp,
        "identity": identity,
        "db": db,
        "brief": brief,
        "config": config,
        "tmp": tmp_path,
    }


@pytest.fixture()
def fresh_mp(tmp_path, monkeypatch):
    """Re-import the whole threadkeeper package against a clean DB.

    The package keeps process-wide state (MCP server singleton, _session_id,
    background ingester thread). For test isolation we wipe sys.modules
    of every threadkeeper submodule and re-import. Each test thus gets
    its own DB, its own session, and a clean tool registry.
    """
    return _bootstrap_mp(tmp_path, monkeypatch)


@pytest.fixture()
def mp_with_cid(tmp_path, monkeypatch):
    """Variant of fresh_mp that pins a known self_cid via FORCE_CID env.

    Returns a callable: `mp_with_cid(cid_str)` → bootstrapped pkg dict.
    Use when tests need self_cid-keyed state (tasks.parent_cid, signals
    routing, spawn_hint counters).
    """
    def _build(cid: str):
        return _bootstrap_mp(tmp_path, monkeypatch, force_cid=cid)
    return _build


def all_tool_names_from_mcp(mcp):
    """List registered tool names from the MCP server. The mcp.list_tools is async,
    we use the internal _tool_manager to avoid event-loop boilerplate."""
    tm = mcp._tool_manager
    return sorted(tm._tools.keys())
