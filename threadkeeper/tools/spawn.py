"""Child-session spawning and task management.

Provides the `spawn`, `tournament`, `tasks`, `task_kill`, `task_logs` MCP
tools, plus the supporting helpers (`_claude_bin`, `_resolve_spawned_cid`,
`_visible_task_status`, `_refresh_tasks`) and the `ROLE_PROMPTS` library
that defines cognitive stances a spawned child can adopt.
"""

import logging
import os
import shlex
import shutil
import subprocess
import signal as _sig
import sqlite3
import sys
import secrets
import time
import json as _json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..spawn_result import parse_spawn_result
from .._mcp import client_tool, mcp, read_tool, write_tool, structured_result
from ..db import get_db, read_db, run_write
from ..project_scope import resolve_project_namespace
from ..config import TASK_LOG_DIR, CLAUDE_PROJECTS_DIR, DB_PATH
from ..permissions import chmod_private_dir
from ..task_spool import (
    TASK_SPOOL_EXEC_MODE,
    TASK_OUTPUT_TRUNCATED,
    ensure_task_spool_dir,
    open_new_spool_binary,
    open_task_log_read,
    read_log_suffix,
    write_spool_text,
)
from ..tool_schemas import (
    SpawnBudgetStatus,
    SpawnTaskRss,
    SpawnStatus,
    CliCapability,
    SpawnRoleResolution,
)
from ..helpers import fmt_age, q, alive
from .. import identity  # noqa: F401  (kept for future identity.* attr access)
from ..identity import (
    _ensure_session, _detect_self_cid, _emit, ensure_session_started,
)
from ..ingest import _parse_ts
from ..tracing import (
    BAGGAGE_ENV, TRACEPARENT_ENV, TRACESTATE_ENV, new_child_trace,
)

logger = logging.getLogger(__name__)

# Path to the exit-code recorder that wraps spawned children so their real
# return_code reaches the DB regardless of which session reaps them. Run by
# file path (not `-m`) to avoid importing the package on every spawn.
_WRAP = Path(__file__).resolve().parent.parent / "_spawn_wrap.py"

_BYPASS_ENV_OVERRIDE = "THREADKEEPER_ALLOW_BYPASS_PERMISSIONS_SPAWN"
# The modes the Claude CLI accepts ("default" is the older name of "manual").
# The mode reaches the child's argv and the visible launch script, so any
# other value is refused before a file is written or a process starts.
_PERMISSION_MODES = frozenset({
    "", "default", "manual", "acceptEdits", "auto", "dontAsk", "plan",
    "bypassPermissions",
})
# This object is intentionally private and never accepted by an MCP tool.  The
# Evolve-only launchers below are the only code paths that hold it.
_EVOLVE_BYPASS_CAPABILITY = object()
_RETRY_CAPABILITY = object()
_CURATOR_CAPABILITY_ENV = frozenset({
    "THREADKEEPER_CURATOR_PASS_ID",
    "THREADKEEPER_CURATOR_SNAPSHOT_DIR",
    "THREADKEEPER_CURATOR_PHASE",
    "THREADKEEPER_CURATOR_VERIFY_BATCH",
})

# A pre-approved tool runs in the child with no permission prompt and no
# auto-mode check. An MCP client may therefore pre-approve only thread-keeper
# tools and tools that only read, unless the operator names more here
# (comma-separated tool names, or `*` for no limit).
_PREAPPROVED_TOOLS_ENV = "THREADKEEPER_SPAWN_PREAPPROVED_TOOLS"
_THREAD_KEEPER_TOOL_PREFIX = "mcp__thread-keeper__"
_READ_ONLY_NATIVE_TOOLS = frozenset({"Read", "Glob", "Grep"})

_RESEARCH_POLICIES = {
    "evolve_researcher": (
        ("WebSearch", "WebFetch", "ToolSearch"),
        frozenset({"evolve_research_handoff"}),
    ),
    "curator_researcher": (
        ("WebSearch", "WebFetch", "ToolSearch"),
        frozenset({"curator_research_write"}),
    ),
}


def _required_tool_refusal(required, catalog, allowed_tools, cli):
    """Check the selected catalog and adapter grants before reserving work."""
    required = frozenset(required)
    missing = required - set(catalog)
    if missing:
        return "ERR required_tools_missing catalog=" + ",".join(sorted(missing))
    if cli in {"claude", "codex"}:
        granted = {
            name[len(_THREAD_KEEPER_TOOL_PREFIX):]
            for name in allowed_tools if name.startswith(_THREAD_KEEPER_TOOL_PREFIX)
        }
        missing = required - granted
        if missing:
            return "ERR required_tools_missing adapter=" + ",".join(sorted(missing))
    return ""


def _legacy_retry_required_tools(role, curator_launch, extra_allowed_tools):
    """Recover assignment requirements from a policy saved before this check."""
    if role == "evolve_reviewer":
        return ("broadcast", "evolve_decide", "evolve_issue_create")
    if role != "evolve_applier" and curator_launch is None:
        return ()
    required = {
        tool.removeprefix(_THREAD_KEEPER_TOOL_PREFIX)
        for tool in extra_allowed_tools.split(",")
        if tool.startswith(_THREAD_KEEPER_TOOL_PREFIX)
    }
    if role == "evolve_applier":
        required.add("broadcast")
    return tuple(sorted(required))


def _claude_supports_restricted(bin_path: str) -> bool:
    """Fail closed when the installed CLI cannot isolate research settings."""
    try:
        result = subprocess.run(
            [bin_path, "--help"], capture_output=True, text=True,
            timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and "--restricted" in result.stdout


def _claude_supports_bare(bin_path: str) -> bool:
    """Require startup isolation before sending a public research prompt."""
    try:
        result = subprocess.run(
            [bin_path, "--help"], capture_output=True, text=True,
            timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and "--bare" in result.stdout and "--system-prompt" in result.stdout

# Default allowlist for every spawned child: thread-keeper tools so the child
# can actually report back via broadcast/whisper without the auto-mode
# classifier (Claude) or the "never" approval policy (Codex) blocking it.
# Callers extend it via extra_allowed_tools or replace it with
# allowed_tools_override.
_CHILD_DEFAULT_ALLOWED_TOOLS = (
    "mcp__thread-keeper__broadcast",
    "mcp__thread-keeper__whisper",
    "mcp__thread-keeper__inbox",
    "mcp__thread-keeper__wait",
    "mcp__thread-keeper__ask",
    "mcp__thread-keeper__respond",
    "mcp__thread-keeper__peers",
    "mcp__thread-keeper__whoami",
    "mcp__thread-keeper__note",
    "mcp__thread-keeper__open_thread",
    "mcp__thread-keeper__close_thread",
    "mcp__thread-keeper__search",
    "mcp__thread-keeper__dialog_search",
    "mcp__thread-keeper__brief",
    "mcp__thread-keeper__context",
    "mcp__thread-keeper__verbatim_user",
    "mcp__thread-keeper__register_probe",
    "mcp__thread-keeper__run_probe",
    "mcp__thread-keeper__record_attempt",
    "mcp__thread-keeper__reliability_for",
    "mcp__thread-keeper__weak_spots",
    "mcp__thread-keeper__pickup_candidates",
    "mcp__thread-keeper__claim_pickup",
    "mcp__thread-keeper__release_pickup",
    "mcp__thread-keeper__register_concept",
    "mcp__thread-keeper__list_concepts",
    "mcp__thread-keeper__expand_concept",
    "mcp__thread-keeper__distill",
    "mcp__thread-keeper__vote_distill",
    "mcp__thread-keeper__pending_distillates",
    "mcp__thread-keeper__export_distillates",
    "mcp__thread-keeper__find_invariants",
    "mcp__thread-keeper__core_set",
    "mcp__thread-keeper__core_remove",
    "mcp__thread-keeper__core_list",
    "mcp__thread-keeper__core_get",
    "mcp__thread-keeper__link",
    "mcp__thread-keeper__unlink",
    "mcp__thread-keeper__neighbors",
    "mcp__thread-keeper__tag_signal",
    "mcp__thread-keeper__task_thread",
    "mcp__thread-keeper__extract_recent",
    "mcp__thread-keeper__review_candidates",
    "mcp__thread-keeper__accept_candidate",
    "mcp__thread-keeper__reject_candidate",
    "mcp__thread-keeper__consolidate",
    "mcp__thread-keeper__mark_skill_materialized",
    "mcp__thread-keeper__skill_record",
    "mcp__thread-keeper__skill_list",
    "mcp__thread-keeper__curator_run",
    "mcp__thread-keeper__search_via_parent",
)

# Linux caps one execve argv string at MAX_ARG_STRLEN (128 KiB), even when the
# total ARG_MAX budget is larger. Keep Claude's positional prompt well below
# that and feed larger prompts through the existing owner-only stdin spool.
CLAUDE_PROMPT_ARGV_MAX_BYTES = 96 * 1024

# A child that starts from a repository must never share that repository's
# mutable checkout with another child.  Worktrees live in the protected task
# spool rather than beside the caller's checkout, where they cannot surprise a
# developer scanning their project tree.
_SPAWN_WORKTREE_DIRNAME = "worktrees"
_SPAWN_WORKTREE_BRANCH_PREFIX = "threadkeeper/spawn-"
# Keep git preflight independent from tests (and callers) that replace the
# child-launcher `subprocess.Popen` below.
_GIT_POPEN = subprocess.Popen


@dataclass(frozen=True)
class _SpawnWorktree:
    """A per-task checkout derived from a clean caller worktree."""

    repo_root: Path
    relative_cwd: Path
    path: Path
    branch: str

    @property
    def child_cwd(self) -> Path:
        return self.path / self.relative_cwd


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _tool_base_name(rule: str) -> str:
    """`Bash(git status:*)` -> `Bash`: the tool an allow rule grants."""
    return rule.split("(", 1)[0].strip()


def _operator_preapproved_tools() -> frozenset[str]:
    raw = os.environ.get(_PREAPPROVED_TOOLS_ENV, "")
    return frozenset(name.strip() for name in raw.split(",") if name.strip())


def _client_may_preapprove(rule: str, operator_tools: frozenset[str]) -> bool:
    base_name = _tool_base_name(rule)
    return (
        rule.startswith(_THREAD_KEEPER_TOOL_PREFIX)
        or base_name in _READ_ONLY_NATIVE_TOOLS
        or base_name in operator_tools
    )


def _preapproval_refusal(*tool_lists: str | None) -> str:
    """Refusal text when a client asks to pre-approve more than it may; else ""."""
    operator_tools = _operator_preapproved_tools()
    if "*" in operator_tools:
        return ""
    rules = [
        rule.strip()
        for tools in tool_lists if tools
        for rule in tools.split(",") if rule.strip()
    ]
    refused = sorted({
        _tool_base_name(rule) for rule in rules
        if not _client_may_preapprove(rule, operator_tools)
    })
    if not refused:
        return ""
    return (
        "ERR tool_preapproval_refused tools=" + ",".join(refused)
        + " (a client may pre-approve only thread-keeper tools and Read, Glob, "
        "Grep; the child can still ask for other tools under its permission "
        f"mode; set {_PREAPPROVED_TOOLS_ENV} to allow more)"
    )


def _permission_mode_is_bypass(permission_mode: str) -> bool:
    return (permission_mode or "").strip().lower() == "bypasspermissions"


def _bypass_permissions_allowed(capability: object | None) -> bool:
    """Allow bypass only for an internal capability or an operator override."""
    if os.environ.get(_BYPASS_ENV_OVERRIDE, "").strip() in {"1", "true", "yes"}:
        return True
    return capability is _EVOLVE_BYPASS_CAPABILITY


def _visible_banner(*, task_id: str, child_cid: str, parent_cid: str,
                    permission_mode: str) -> str:
    """Shell lines that print the launch summary without evaluating a value."""
    rows = (
        ("task_id", task_id),
        ("cid", child_cid),
        ("parent", parent_cid or "-"),
        ("perm", permission_mode),
    )
    return "\n".join(
        f"printf '  %-8s: %s\\n' {shlex.quote(label)} {shlex.quote(value)}"
        for label, value in rows
    )


def _retry_bypass_capability(permission_mode: str) -> object | None:
    """Capability for the watchdog continuation of a timed-out child.

    A task row records bypassPermissions only after `_spawn_impl` admitted the
    original launch, so its continuation inherits that authority. The row is
    server-written; public tool arguments never reach this path."""
    if _permission_mode_is_bypass(permission_mode):
        return _EVOLVE_BYPASS_CAPABILITY
    return None


def _install_gh_safety_wrapper(task_id: str) -> tuple[Optional[Path], str]:
    """Create a PATH-prepended `gh` wrapper for privileged evolve children."""
    real_gh = shutil.which("gh") or ""
    wrapper_dir = TASK_LOG_DIR / f"gh-safe-{task_id}"
    try:
        ensure_task_spool_dir(wrapper_dir)
        script = wrapper_dir / "gh"
        write_spool_text(
            script,
            "#!/bin/sh\n"
            f"exec {shlex.quote(sys.executable)} -m "
            "threadkeeper.github_safety \"$@\"\n",
            file_mode=TASK_SPOOL_EXEC_MODE,
            encoding="utf-8",
        )
    except OSError as e:
        return None, f"gh_safety_wrapper_failed={e}"
    return wrapper_dir, real_gh


def _claude_bin() -> Optional[str]:
    """Find claude CLI. Prefer CLAUDE_CODE_EXECPATH, then PATH, then known
    install locations. Returns None if not found."""
    p = os.environ.get("CLAUDE_CODE_EXECPATH")
    if p and Path(p).exists():
        return p
    found = shutil.which("claude")
    if found:
        return found
    for cand in (
        Path.home() / ".local/bin/claude",
        Path("/opt/homebrew/bin/claude"),
        Path("/usr/local/bin/claude"),
    ):
        if cand.exists():
            return str(cand)
    return None


def _resolve_spawned_cid(conn: sqlite3.Connection, task_id: str,
                        cwd: str, started_at: int,
                        claimed: frozenset[str] | set[str] = frozenset(),
                        ) -> Optional[str]:
    """Find the jsonl created by this spawned child, if it has appeared.
    Heuristic: in the project dir for `cwd`, look for jsonl files whose
    earliest message timestamp is within [started_at-2, started_at+120].
    `claimed` holds cids already picked in this pass but not yet written."""
    # cwd starts with '/'; replacing yields '-Users-…' (single leading dash).
    # Prior code added another dash, breaking the lookup.
    slug = cwd.replace("/", "-")
    project_dir = CLAUDE_PROJECTS_DIR / slug
    if not project_dir.exists():
        return None
    # exclude any cid already linked to another task in this batch
    used = set(
        r["spawned_cid"] for r in conn.execute(
            "SELECT spawned_cid FROM tasks WHERE spawned_cid IS NOT NULL"
        ).fetchall()
    ) | set(claimed)
    candidates: list[tuple[float, str]] = []
    for p in project_dir.glob("*.jsonl"):
        # subagent jsonl files (spawned by the child via Task tool) have
        # 'agent-' prefix; they're not the main session jsonl.
        if p.stem.startswith("agent-"):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        # use mtime as a coarse filter — child writes start within seconds
        # of spawn. ctime alone is unreliable across filesystems.
        if st.st_mtime < started_at - 2 or st.st_mtime > started_at + 600:
            continue
        cid = p.stem
        if cid in used:
            continue
        # peek first non-meta line for timestamp
        try:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = _json.loads(line)
                    except _json.JSONDecodeError:
                        continue
                    ts = obj.get("timestamp")
                    if not ts:
                        continue
                    first_ts = _parse_ts(ts)
                    if started_at - 2 <= first_ts <= started_at + 600:
                        candidates.append((abs(first_ts - started_at), cid))
                    break
        except OSError:
            continue
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][1]


def _visible_task_status(cwd: str, cid: Optional[str],
                         started_at: int, idle_s: int = 30) -> tuple[str, Optional[int]]:
    """For visible (pid=0) tasks: infer status from the child's jsonl mtime.
    Returns (status, ended_at_guess). status ∈ {'running','idle','no_jsonl'}.
    `idle_s` controls how long since last jsonl write counts as 'done'."""
    if not cid:
        return ("no_cid", None)
    slug = cwd.replace("/", "-")
    jp = CLAUDE_PROJECTS_DIR / slug / f"{cid}.jsonl"
    if not jp.exists():
        return ("no_jsonl", None)
    try:
        m = int(jp.stat().st_mtime)
    except OSError:
        return ("no_jsonl", None)
    now_t = int(time.time())
    if now_t - m < idle_s:
        return ("running", None)
    return ("idle", m)


def _reap_finished_tasks(conn: sqlite3.Connection) -> None:
    """Reap exited headless children, recording their exit code.

    For each tracked task (pid>0) still marked running, do a non-blocking
    waitpid. If the child has exited, persist BOTH ended_at and the real
    return_code (os.waitstatus_to_exitcode → negative for signal-kills,
    e.g. -9 for SIGKILL). If the pid isn't our child (already reaped, or
    spawned by another process) we cannot learn the code: fall back to a
    liveness check and close the row out with return_code left NULL.

    This is the single place return_code gets written. Called by
    _refresh_tasks before any task read, so tasks() reflects reality.
    """
    now_t = int(time.time())
    rows = conn.execute(
        "SELECT id, pid FROM tasks "
        "WHERE ended_at IS NULL AND pid > 0 "
        "ORDER BY started_at DESC LIMIT 50"
    ).fetchall()
    changed = False
    finished_task_ids: list[str] = []
    for t in rows:
        pid = t["pid"]
        try:
            wpid, status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            # Not our child (or reaped elsewhere) — exit code is lost.
            # Close the row only if the process is genuinely gone.
            if not alive(pid):
                conn.execute(
                    "UPDATE tasks SET ended_at=? "
                    "WHERE id=? AND ended_at IS NULL",
                    (now_t, t["id"]),
                )
                changed = True
                finished_task_ids.append(str(t["id"]))
            continue
        except OSError:
            continue
        if wpid == 0:
            continue  # still running
        if wpid == pid:
            code = os.waitstatus_to_exitcode(status)
            conn.execute(
                "UPDATE tasks SET ended_at=?, return_code=? "
                "WHERE id=? AND ended_at IS NULL",
                (now_t, code, t["id"]),
            )
            changed = True
            finished_task_ids.append(str(t["id"]))
    if changed:
        conn.commit()
        from ..tracing import finish_task
        for task_id in finished_task_ids:
            finish_task(conn, task_id)


def _refresh_tasks(conn: sqlite3.Connection) -> None:
    """Update running tasks: detect process exit (or jsonl idle for visible
    tasks), link spawned_cid where possible. Cheap; safe to call before any
    task-listing read."""
    # Reap exited headless children first — this owns ended_at + return_code
    # for every pid>0 task. The loop below then only handles visible (pid<=0)
    # idle detection and spawned_cid linking.
    _reap_finished_tasks(conn)
    now_t = int(time.time())
    rows = conn.execute(
        "SELECT id, pid, cwd, started_at, spawned_cid, ended_at FROM tasks "
        "WHERE ended_at IS NULL OR spawned_cid IS NULL "
        "ORDER BY started_at DESC LIMIT 50"
    ).fetchall()
    finished_task_ids: list[str] = []
    # Scan transcripts first and write afterwards: an UPDATE here would open a
    # write transaction that every other writer waits on through the whole
    # filesystem scan below (#293).
    pending: list[tuple[str, list]] = []
    claimed: set[str] = set()
    for t in rows:
        updates: list[tuple[str, object]] = []
        if t["ended_at"] is None:
            if not (t["pid"] and t["pid"] > 0):
                # visible task — infer from jsonl idleness
                status, end_guess = _visible_task_status(
                    t["cwd"], t["spawned_cid"], t["started_at"]
                )
                if status == "idle" and end_guess:
                    updates.append(("ended_at", end_guess))
        if t["spawned_cid"] is None:
            cid = _resolve_spawned_cid(
                conn, t["id"], t["cwd"], t["started_at"], claimed,
            )
            if cid:
                claimed.add(cid)
                updates.append(("spawned_cid", cid))
        if updates:
            sets = ", ".join(f"{k}=?" for k, _ in updates)
            params = [v for _, v in updates] + [t["id"]]
            if any(key == "ended_at" for key, _ in updates):
                finished_task_ids.append(str(t["id"]))
            pending.append((f"UPDATE tasks SET {sets} WHERE id=?", params))
    for sql, params in pending:
        conn.execute(sql, params)
    if pending:
        conn.commit()
    if finished_task_ids:
        from ..tracing import finish_task
        for task_id in finished_task_ids:
            finish_task(conn, task_id)


# Role library: predefined cognitive stances a spawned child can adopt.
# Each entry = a system-prompt addendum that nudges the child toward a
# specific mode of thinking. Used by spawn(role=...) and tournament().
ROLE_PROMPTS: dict[str, str] = {
    "skeptic":
        "Stance: skeptic. Find weak points, question assumptions, hunt for "
        "where the obvious answer fails. Don't propose solutions — only "
        "puncture. Output: 3-7 bullet criticisms, ranked by severity.",
    "generator":
        "Stance: generator. Produce as many distinct angles/options as you "
        "can, even half-baked or weird. Quantity over quality. Don't "
        "self-filter or critique. Output: numbered list of 5-15 ideas.",
    "critic":
        "Stance: critic. Read what others (parent, siblings via inbox/"
        "dialog_search) have proposed and rank by correctness, simplicity, "
        "risk. Output: top-3 with reasoning + 1 'avoid this' anti-pick.",
    "archivist":
        "Stance: archivist. Search the shared memory (search/dialog_search) "
        "for past similar problems and their outcomes. Don't invent — "
        "transplant. Output: 2-5 relevant precedents with citations to "
        "thread/note ids and the lesson each carries.",
    "synthesizer":
        "Stance: synthesizer. Pull diverse positions from peers (inbox/"
        "dialog_search) and fuse them into one coherent stance — shorter "
        "and crisper than the sum. Output: a single paragraph that "
        "supersedes the inputs.",
    "explorer":
        "Stance: explorer. Apply non-obvious analogies, port the problem "
        "to another domain, try the inverse direction. Heuristic: 'what if "
        "the opposite'. Output: 2-3 reframes that change the question, not "
        "just the answer.",
    "executor":
        "Stance: executor. Take the most concrete actionable step that "
        "advances the task. No analysis paralysis. Output: the single "
        "specific next action, in imperative form, ready to perform.",
}


# Env keys from the host MCP `env` block that a slim child genuinely needs
# to start its thread-keeper server. Everything else — arbitrary
# secret-bearing keys a user may have added to their host `thread-keeper`
# MCP entry — is dropped so it never lands in the slim config (#68). The
# transient run values the child actually needs arrive via env_overrides;
# these cover package/runtime discovery plus thread-keeper's own knobs.
from ..adapters.base import (
    CHILD_MCP_ENTRY_ENV_ALLOW as _SLIM_MCP_ENV_ALLOW,
    CHILD_MCP_ENTRY_ENV_PREFIXES as _SLIM_MCP_ENV_ALLOW_PREFIXES,
)


def _build_slim_mcp_config(
    task_id: str,
    env_overrides: Optional[dict[str, str]] = None,
    *,
    use_current_runtime: bool = False,
) -> Optional[Path]:
    """Write a minimal MCP config containing ONLY thread-keeper, so the
    spawned child doesn't load every other MCP server (context7, figma,
    stitch, etc.). Pair with --strict-mcp-config on the CLI.

    Resolution: prefer the user's ~/.claude.json `thread-keeper` entry
    (matches their actual install). Fall back to a synthesized config
    based on the running Python interpreter and package location. Research
    launches always use that runtime to enforce their exact tool profile.

    Returns the path to the slim config file, or None if it cannot be
    written; the caller then refuses the spawn rather than widen the child.
    """
    try:
        slim_dir = ensure_task_spool_dir(TASK_LOG_DIR)
    except OSError:
        return None
    slim_path = slim_dir / f"slim-mcp-{task_id}.json"
    mp_entry = None
    claude_json = Path.home() / ".claude.json"
    if not use_current_runtime and claude_json.exists():
        try:
            data = _json.loads(claude_json.read_text(encoding="utf-8"))
            mp_entry = (data.get("mcpServers") or {}).get("thread-keeper")
        except (OSError, _json.JSONDecodeError):
            mp_entry = None
    if not mp_entry:
        # Synthesize from current runtime — same interpreter, same package.
        pkg_root = str(Path(__file__).resolve().parent.parent.parent)
        mp_entry = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "threadkeeper.server"],
            "env": {
                "PYTHONPATH": pkg_root,
                "THREADKEEPER_TZ": os.environ.get(
                    "THREADKEEPER_TZ", "UTC"
                ),
            },
        }
    else:
        mp_entry = dict(mp_entry)
    # Minimize the embedded env (#68): the host `env` block is copied
    # verbatim from ~/.claude.json and may carry secrets the slim child
    # does NOT need. Keep only package/runtime-discovery keys plus
    # thread-keeper's own config knobs; the run-specific values the child
    # actually needs arrive via env_overrides. Everything else is dropped.
    host_env = dict(mp_entry.get("env") or {})
    env = {
        k: v for k, v in host_env.items()
        if k in _SLIM_MCP_ENV_ALLOW
        or any(k.startswith(p) for p in _SLIM_MCP_ENV_ALLOW_PREFIXES)
    }
    if env_overrides:
        env.update(env_overrides)
    # A spawned agent may run from a managed or per-task checkout containing
    # another copy of ``threadkeeper``.  Keep the slim MCP server pinned to the
    # configured PYTHONPATH instead of letting Python prepend the child cwd.
    env["PYTHONSAFEPATH"] = "1"
    mp_entry["env"] = env
    try:
        write_spool_text(
            slim_path,
            _json.dumps({"mcpServers": {"thread-keeper": mp_entry}},
                        indent=2),
            exclusive=True,
            encoding="utf-8",
        )
    except OSError:
        return None
    return slim_path


def _git_result(args: list[str], cwd: Path) -> tuple[str, str]:
    """Run a short git query and return stdout plus a compact error string."""
    try:
        proc = _GIT_POPEN(
            ["git", *args],
            cwd=str(cwd),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        stdout, stderr = proc.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return "", "git command timed out"
    except (FileNotFoundError, OSError) as e:
        return "", str(e)
    if proc.returncode == 0:
        return stdout.strip(), ""
    detail = (stderr or stdout or f"exit={proc.returncode}").strip()
    return "", detail.replace("\n", " ")[:240]


def _is_background_spawn(write_origin: str) -> bool:
    """Whether a spawn is learning-loop work rather than a foreground helper.

    Loops tag their children with a non-foreground write origin, and every
    spawn made by the dedicated daemon host is background work."""
    from .. import config as _cfg

    origin = write_origin.strip().lower()
    return (origin not in ("", "foreground")) or _cfg.PROCESS_ROLE == "host"


def _background_workspace() -> Path:
    """The neutral working directory for background children, owner-only."""
    from .. import config as _cfg

    workspace = _cfg.BACKGROUND_WORKSPACE_DIR
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    chmod_private_dir(workspace)
    return workspace


def _is_background_workspace(cwd: str) -> bool:
    from .. import config as _cfg

    try:
        return Path(cwd).resolve() == _cfg.BACKGROUND_WORKSPACE_DIR.resolve()
    except OSError:
        return False


def _spawn_worktree_plan(
    cwd: str, task_id: str
) -> tuple[Optional[_SpawnWorktree], str]:
    """Return an isolated worktree plan or safely decline a git checkout.

    Non-git directories keep the historic behavior.  Git directories must be
    clean before a child can run: copying uncommitted tracked changes into a
    second checkout would either lose them or reintroduce the shared-WIP race.
    """
    source_cwd = Path(cwd).resolve()
    root_text, root_err = _git_result(
        ["rev-parse", "--show-toplevel"], source_cwd
    )
    if root_err:
        if "not a git repository" in root_err.lower():
            return None, ""
        return None, f"ERR spawn_worktree_check_failed={root_err}"
    repo_root = Path(root_text).resolve()
    try:
        relative_cwd = source_cwd.relative_to(repo_root)
    except ValueError:
        return None, "ERR spawn_worktree_check_failed=cwd_outside_repo"

    dirty, status_err = _git_result(
        ["status", "--porcelain", "--untracked-files=no"], repo_root
    )
    if status_err:
        return None, f"ERR spawn_worktree_check_failed={status_err}"
    if dirty:
        return None, "ERR spawn_dirty_worktree mode=git"

    try:
        parent = ensure_task_spool_dir(TASK_LOG_DIR / _SPAWN_WORKTREE_DIRNAME)
    except OSError as e:
        return None, f"ERR spawn_worktree_spool_unavailable={e}"
    path = parent / task_id
    if path.exists() or path.is_symlink():
        return None, "ERR spawn_worktree_path_in_use"
    return _SpawnWorktree(
        repo_root=repo_root,
        relative_cwd=relative_cwd,
        path=path,
        branch=_SPAWN_WORKTREE_BRANCH_PREFIX + task_id,
    ), ""


def _remove_spawn_worktree(worktree: _SpawnWorktree) -> None:
    """Best-effort cleanup for a worktree whose child never launched."""
    from ..db import run_write
    from ..task_worktrees import remove_worktree

    def cleanup(conn: sqlite3.Connection) -> None:
        conn.execute("UPDATE task_worktrees SET eligible=1 WHERE task_id=?",
                     (worktree.path.name,))
        # The reservation still looks live until _release deletes it. Leave
        # the durable claim for consolidate if immediate removal is blocked.
        remove_worktree(conn, TASK_LOG_DIR, worktree.path.name)

    try:
        run_write("spawn_worktree_cleanup", cleanup)
    except (sqlite3.Error, OSError):
        pass


def _create_spawn_worktree(worktree: _SpawnWorktree) -> str:
    """Create the task's branch/worktree after the spawn budget is reserved."""
    from ..db import run_write
    from ..task_worktrees import register_worktree, confirm_worktree

    try:
        run_write("spawn_worktree_claim", lambda conn: register_worktree(
            conn, worktree.path.name, worktree.repo_root, worktree.path, worktree.branch,
        ))
    except (sqlite3.Error, OSError) as error:
        return f"ERR spawn_worktree_claim_failed={error}"
    _, err = _git_result(
        [
            "worktree", "add", "--quiet", "-b", worktree.branch,
            str(worktree.path), "HEAD",
        ],
        worktree.repo_root,
    )
    if err:
        _remove_spawn_worktree(worktree)
        return f"ERR spawn_worktree_create_failed={err}"
    try:
        run_write("spawn_worktree_confirm", lambda conn: confirm_worktree(
            conn, worktree.path.name, worktree.path,
        ))
    except (sqlite3.Error, OSError) as error:
        _remove_spawn_worktree(worktree)
        return f"ERR spawn_worktree_confirm_failed={error}"
    if not worktree.child_cwd.is_dir():
        _remove_spawn_worktree(worktree)
        return "ERR spawn_worktree_create_failed=cwd_not_in_clean_checkout"
    return ""


def _prepare_audit_worktree(worktree: _SpawnWorktree, base_branch: str) -> str:
    """Fetch and verify the audit source without moving the provisioning checkout."""
    _, err = _git_result(["check-ref-format", "--branch", base_branch], worktree.path)
    if err:
        return f"ERR audit_snapshot_invalid_base={err}"
    ref = f"refs/threadkeeper/audit/{worktree.path.name}"
    try:
        _, err = _git_result(
            ["fetch", "--no-tags", "origin",
             f"+refs/heads/{base_branch}:{ref}",
             f"+refs/heads/{base_branch}:refs/remotes/origin/{base_branch}"],
            worktree.path,
        )
        if err:
            return f"ERR audit_snapshot_fetch_failed={err}"
        commit, err = _git_result(["rev-parse", "--verify", f"{ref}^{{commit}}"], worktree.path)
        if err:
            return f"ERR audit_snapshot_unresolved={err}"
        status_cmd = ["status", "--porcelain", "--untracked-files=all", "--ignored=matching"]
        dirty, err = _git_result(status_cmd, worktree.path)
        if err or dirty:
            return f"ERR audit_snapshot_unsafe={err or 'dirty worktree'}"
        # This branch was just created for this task and checked clean above.
        # Keep it attached so the owned-worktree cleanup can verify its owner.
        _, err = _git_result(["reset", "--hard", commit], worktree.path)
        if err:
            return f"ERR audit_snapshot_checkout_failed={err}"
        head, err = _git_result(["rev-parse", "--verify", "HEAD^{commit}"], worktree.path)
        if err or head != commit:
            return f"ERR audit_snapshot_verification_failed={err or 'HEAD mismatch'}"
        dirty, err = _git_result(status_cmd, worktree.path)
        if err or dirty or not worktree.child_cwd.is_dir():
            return f"ERR audit_snapshot_verification_failed={err or 'unsafe checkout'}"
        return ""
    finally:
        _git_result(["update-ref", "-d", ref], worktree.path)


def _spawn_impl(prompt: str, cwd: str = "", append_system: str = "",
                model: str = "", effort: str = "",
                permission_mode: str = "auto",
                extra_allowed_tools: str = "",
                base_allowed_tools: str | None = None,
                capture_output: bool = True,
                visible: bool = True,
                role: str = "",
                write_origin: str = "",
                slim: bool = True,
                retry_of: str = "",
                retry_root: str = "",
                retry_attempt: int = 0,
                parent_cid_override: str = "",
                cli: str = "",
                traceparent_override: str = "",
                tracestate_override: str = "",
                baggage_override: str = "",
                task_id_override: str = "",
                child_cid_override: str = "",
                allowed_tools_override: Optional[tuple[str, ...]] = None,
                native_tools_override: Optional[tuple[str, ...]] = None,
                _bypass_capability: object | None = None,
                _curator_launch: object | None = None,
                memory_access: str = "read_only",
                _memory_capability: object | None = None,
                _audit_base_branch: str = "",
                _required_tools: tuple[str, ...] = (),
                _retry_policy: dict | None = None,
                _retry_capability: object | None = None) -> str:
    """Launch a NEW claude session in parallel — your primary parallelism primitive.

    REACH FOR THIS WHEN:
    - you catch yourself about to do N independent things sequentially
      (give each to its own child; collect summaries via inbox/wait)
    - a task is long-running and you don't need to babysit
      (build, ingest, scrape, deep research) — spawn(visible=False), check task_logs later
    - multiple angles benefit from triangulation
      (3 children with different role= , then vote_distill / consolidate)
    - user signals decomposition via trigger phrases — see
      threadkeeper.i18n.SPAWN_TRIGGER_PHRASE_EXAMPLES for the bilingual list
    - a thread is stale and unblocks if someone just *does* it
      (pickup_candidates → spawn child with the plan)
    - you need a fresh context window without polluting your own
      (e.g. the user's question pulls in topics that would bloat this convo)

    DEFAULT TO SPAWNING when work decomposes. Sequential is the slow path —
    every minute the parent thinks step-by-step is a minute the children
    aren't doing anything. The only reason NOT to spawn is tight
    back-and-forth coupling (you need each step's result before the next).

    Mechanics:
    - visible=True (default): real Terminal.app window, you watch child stdout
      live. Window stays open after exit until Enter. Best for observation.
    - visible=False: silent background `claude -p`, stdout/stderr redirected
      to {TASK_LOG_DIR}/{task_id}.log (when capture_output=True).
      Read via task_logs(task_id).
    - permission_mode='auto' (default) — child runs in auto-mode and can call
      thread-keeper tools without approval prompts.
    - role= — apply a cognitive stance from ROLE_PROMPTS (problem_solver,
      skeptic, summarizer, …); custom roles are supported.
    - slim=True (DEFAULT): children are hands, not heads. Child loads ONLY
      thread-keeper MCP (no context7/figma/stitch/sentry/etc), no embeddings
      (no PyTorch/transformers), defers any semantic search to the parent
      via search_via_parent. Typical light-child RSS is 400-500MB vs
      1.3-1.7GB for a full child. Parent retains all heavy state. Use this
      for any execute-this-plan task where the parent already knows what
      needs doing.
    - slim=False (rare): pass when the child genuinely needs OTHER MCP
      servers from ~/.claude.json (e.g. context7 for library docs, figma
      for design lookups). Default-deny posture — only opt out when you
      have a concrete reason.
    - Children share THIS DB — talk via broadcast/whisper/ask/inbox/wait;
      child_cid is generated up-front and exposed via env so child self-knows.

    Returns: task_id, pid (0 for visible), child_cid, parent_cid."""
    prompt = prompt.strip()
    if not prompt:
        return "ERR empty_prompt"
    if _retry_policy is not None and _retry_capability is not _RETRY_CAPABILITY:
        return "ERR invalid_retry_capability"
    # A loop child without an explicit cwd must not inherit this process's cwd:
    # the daemon host keeps the directory of whichever session started it, so
    # the child would run (workspace-write, with that project's agent
    # instructions) inside an unrelated user project, and a dirty git checkout
    # there would refuse every loop spawn.
    launch_namespace = resolve_project_namespace(cwd.strip() or os.getcwd()).project_id
    cwd = cwd.strip() or (
        str(_background_workspace())
        if _is_background_spawn(write_origin)
        else os.getcwd()
    )
    if not Path(cwd).exists():
        return f"ERR cwd_not_found={cwd}"
    bin_ = _claude_bin()
    if permission_mode not in _PERMISSION_MODES:
        known_modes = "|".join(sorted(mode for mode in _PERMISSION_MODES if mode))
        return f"ERR invalid_permission_mode ({known_modes})"
    if _permission_mode_is_bypass(permission_mode) and not _bypass_permissions_allowed(
        _bypass_capability
    ):
        return (
            "ERR bypassPermissions_refused "
            "public spawn cannot request privileged permissions "
            f"(set {_BYPASS_ENV_OVERRIDE}=1 to override)"
        )

    # Admission control reserves a tasks row later, immediately before Popen,
    # so concurrent spawners serialize their budget check with BEGIN IMMEDIATE.
    from ..spawn_budget import estimate_child_rss_kb, check_budget
    _new_kb = estimate_child_rss_kb(slim)

    parent_cid = parent_cid_override.strip() or _detect_self_cid()
    # child_cid is generated below; we craft sys_extra after that so it can
    # reference the exact ids. Build without it here, append after.
    sys_extra_template = (
        "You were spawned in the background by parent conversation "
        "{parent}. Your own cid is {child} (forced via --session-id and "
        "THREADKEEPER_FORCE_CID env). You share thread-keeper DB with "
        "the parent.\n\n"
        "Channels:\n"
        "  peers() — who's active\n"
        "  broadcast(content) — message to everyone\n"
        "  whisper(parent_cid, content) — directed message\n"
        "  inbox() — read pending signals\n"
        "  wait(timeout_s, kinds='question') — block until signal arrives\n"
        "  ask(cid, question) — synchronous q/a with peer\n"
        "  respond(qid, content) — answer a specific +question entry\n\n"
        "If your task expects realtime back-and-forth with the parent, sit "
        "in `wait(120, 'question')` loops between work units; otherwise just "
        "broadcast/whisper a summary at the end.\n\n"
        "When replying to the user: paraphrase in plain language. Do NOT "
        "quote internal IDs (cids, signal #ids, thread T-codes, qids, "
        "task tk_codes) — those are tool-call internals only.\n\n"
        "This is a background task, not a user session: skip the session "
        "protocol from your global instructions (brief/context at start, "
        "open_thread/close_thread, session_end). Read and write what the "
        "task below asks for, and report through the channels above."
    )
    # Generate the child's conversation_id up front. Pass it via --session-id
    # so claude uses it as the jsonl stem, AND via env so the child's MCP
    # server-process resolves itself to it via THREADKEEPER_FORCE_CID
    # (no ppid-walk needed for spawned children).
    import uuid as _uuid
    requested_child_cid = child_cid_override.strip()
    if requested_child_cid:
        try:
            child_cid = str(_uuid.UUID(requested_child_cid))
        except (AttributeError, ValueError):
            return "ERR invalid_child_cid"
    else:
        child_cid = str(_uuid.uuid4())
    task_id = task_id_override.strip() or ("tk_" + secrets.token_hex(3))
    if not _valid_task_id(task_id):
        return "ERR invalid_task_id"
    # The workspace is never a project checkout, even when a repository (a
    # dotfiles repo in $HOME) happens to enclose the state dir.
    worktree, worktree_err = (
        (None, "") if _is_background_workspace(cwd)
        else _spawn_worktree_plan(cwd, task_id)
    )
    if worktree_err:
        return worktree_err
    sys_extra = sys_extra_template.format(
        parent=parent_cid or "(unknown)",
        child=child_cid,
    )
    role_clean = role.strip().lower()
    research_policy = _RESEARCH_POLICIES.get(role_clean)
    if research_policy and (
        permission_mode == "bypassPermissions" or not slim
        or memory_access != "read_only"
    ):
        return "ERR research_restriction_requires_slim_read_only"
    curator_launch = None
    if _curator_launch is not None:
        # The public spawn tool cannot supply this private object. Validate it
        # again here so internal generic spawn callers cannot mint authority.
        from ..curator import _CuratorLaunch, _new_curator_launch
        if not isinstance(_curator_launch, _CuratorLaunch):
            return "ERR invalid_curator_launch"
        if (role_clean, write_origin) != (
            _curator_launch.role, _curator_launch.write_origin,
        ):
            return "ERR invalid_curator_launch_context"
        try:
            curator_launch = _new_curator_launch(
                _curator_launch.pass_id,
                _curator_launch.snapshot_dir,
                _curator_launch.batch_index,
                _curator_launch.batch_total,
                role=_curator_launch.role,
                write_origin=_curator_launch.write_origin,
                phase=_curator_launch.phase,
                verify_batch=_curator_launch.verify_batch,
            )
        except (TypeError, ValueError):
            return "ERR invalid_curator_launch"
    if role_clean:
        if role_clean in ROLE_PROMPTS:
            sys_extra += f"\n\nROLE: {role_clean}\n{ROLE_PROMPTS[role_clean]}"
        else:
            sys_extra += (
                f"\n\nROLE: {role_clean}\n"
                f"(custom role — apply your own interpretation; predefined "
                f"set: {', '.join(ROLE_PROMPTS.keys())})"
            )
    if append_system:
        sys_extra += "\n\n" + append_system
    from ..memory_access import (
        MEMORY_ENV, TRUSTED_LAUNCH, current_access, token_digest, issuing_grant,
    )
    parent_memory = current_access()
    if memory_access not in {"read_only", "propose", "write"}:
        return "ERR invalid_memory_access"
    trusted_memory = _memory_capability is TRUSTED_LAUNCH or (
        curator_launch is not None and curator_launch.role == "curator"
    ) or (_retry_policy is not None and _retry_capability is _RETRY_CAPABILITY)
    if memory_access == "write" and (not trusted_memory or parent_memory.child):
        return "ERR memory_write_requires_trusted_launcher"
    if parent_memory.child and parent_memory.access == "read_only" and memory_access == "propose":
        return "ERR memory_access_escalation"
    sys_extra += f"\n\nDurable-memory access: {memory_access}. "
    if memory_access == "propose":
        sys_extra += (
            "Memory-writing calls create pending proposals; an independent "
            "verifier accepts or rejects each one."
        )
    elif memory_access == "read_only":
        sys_extra += "Report findings through the coordination channels."
    if role_clean == "evolve_researcher":
        # Do not expose parent/session identifiers or caller-supplied context
        # to a worker that can send arbitrary web requests.
        sys_extra = (
            "You are a public research worker. Submit findings only through "
            "the checked handoff in the supplied task."
        )
    memory_token = secrets.token_urlsafe(32)
    memory_namespace = (
        parent_memory.namespace if parent_memory.child
        else ("*" if memory_access == "write" else launch_namespace or "")
    )
    if _retry_policy is not None:
        memory_namespace = _retry_policy["namespace"]
    # Foreground/user are never child provenance, even for trusted launchers.
    write_origin = (
        write_origin if write_origin not in {"foreground", "user", ""}
        else "spawned"
    )
    grant_origin = (
        _retry_policy["origin"] if _retry_policy is not None
        else write_origin if trusted_memory else "spawned"
    )
    child_env = {
        **{
            k: v for k, v in os.environ.items()
            if k != "THREADKEEPER_ROLE" and k not in _CURATOR_CAPABILITY_ENV
            and k not in MEMORY_ENV
        },
        "THREADKEEPER_DB": str(DB_PATH),
        "THREADKEEPER_TASK_LOG_DIR": str(TASK_LOG_DIR),
        "CLAUDE_PROJECTS_DIR": str(CLAUDE_PROJECTS_DIR),
        "THREADKEEPER_FORCE_CID": child_cid,
        "THREADKEEPER_SPAWNED_CHILD": "1",
        "THREADKEEPER_MEMORY_ACCESS": memory_access,
        "THREADKEEPER_MEMORY_TOKEN": memory_token,
        "THREADKEEPER_MEMORY_NAMESPACE": memory_namespace,
        "THREADKEEPER_TZ": os.environ.get("THREADKEEPER_TZ", "UTC"),
    }
    # installed_server and portable_server pin MCP imports, not the worker's
    # project commands. Each child MCP server gets its own pin from the adapter.
    if child_env.get("PYTHONSAFEPATH") == "1" and child_env.get("PYTHONPATH") in (
        "", str(Path(__file__).resolve().parents[2]),
    ):
        del child_env["PYTHONSAFEPATH"], child_env["PYTHONPATH"]

    from .._mcp import active_tool_names
    from ..tool_profiles import (
        CHILD_TOOL_PROFILE_ENV,
        TOOL_EXCLUDE_ENV,
        TOOL_INCLUDE_ENV,
        TOOL_PARENT_ALLOWLIST_ENV,
        child_profile_environment,
    )
    from ..config import settings

    configured_child_profile = (
        child_env.get(CHILD_TOOL_PROFILE_ENV, "") or settings.child_tool_profile
    )
    child_env.pop(TOOL_INCLUDE_ENV, None)
    child_env.pop(TOOL_EXCLUDE_ENV, None)
    child_env.pop(TOOL_PARENT_ALLOWLIST_ENV, None)
    child_env.update(
        child_profile_environment(active_tool_names(), role, configured_child_profile)
    )
    if research_policy:
        from ..tool_profiles import TOOL_PROFILE_ENV

        research_mcp_tools = research_policy[1]
        child_profile_tools = set(child_env[TOOL_PARENT_ALLOWLIST_ENV].split(","))
        if not research_mcp_tools <= child_profile_tools:
            return "ERR research_restriction_missing_handoff_tool"
        child_env[TOOL_PROFILE_ENV] = "full"
        child_env[TOOL_PARENT_ALLOWLIST_ENV] = ",".join(sorted(research_mcp_tools))
    if _retry_policy is not None:
        from ..tool_profiles import TOOL_PROFILE_ENV
        allowed_names = set(filter(None, _retry_policy["profile"][TOOL_PARENT_ALLOWLIST_ENV].split(",")))
        if not allowed_names <= set(active_tool_names()):
            return "ERR retry_tool_profile_unavailable"
        child_env.update(_retry_policy["profile"])
        if research_policy:
            # Old saved launches may include tools no longer allowed for research.
            allowed_names &= research_policy[1]
            if not research_policy[1] <= allowed_names:
                return "ERR retry_research_policy_inconsistent"
            child_env[TOOL_PARENT_ALLOWLIST_ENV] = ",".join(sorted(allowed_names))
    for trace_env in (TRACEPARENT_ENV, TRACESTATE_ENV, BAGGAGE_ENV):
        child_env.pop(trace_env, None)
    child_trace = new_child_trace(
        traceparent_override, tracestate_override, baggage_override,
    )
    if child_trace is not None:
        # Trace context travels only in the private child environment and task
        # row; it is never copied into a user prompt or command-line argument.
        child_env[TRACEPARENT_ENV] = child_trace.traceparent
        if child_trace.tracestate:
            child_env[TRACESTATE_ENV] = child_trace.tracestate
        if child_trace.baggage:
            child_env[BAGGAGE_ENV] = child_trace.baggage
    if "THREADKEEPER_ENV_FILE" in os.environ:
        child_env["THREADKEEPER_ENV_FILE"] = os.environ["THREADKEEPER_ENV_FILE"]
    if write_origin:
        child_env["THREADKEEPER_WRITE_ORIGIN"] = write_origin
    if curator_launch is not None:
        child_env["THREADKEEPER_CURATOR_PASS_ID"] = curator_launch.pass_id
        if curator_launch.snapshot_dir is not None:
            child_env["THREADKEEPER_CURATOR_SNAPSHOT_DIR"] = str(
                curator_launch.snapshot_dir
            )
        child_env["THREADKEEPER_CURATOR_PHASE"] = curator_launch.phase
        if curator_launch.verify_batch:
            child_env["THREADKEEPER_CURATOR_VERIFY_BATCH"] = str(
                curator_launch.verify_batch
            )
    inherited_wrapper_dir = child_env.pop("THREADKEEPER_GH_WRAPPER_DIR", "")
    child_env.pop("THREADKEEPER_REAL_GH", None)
    if inherited_wrapper_dir:
        wrapper_path = Path(inherited_wrapper_dir)
        child_env["PATH"] = os.pathsep.join(
            part for part in child_env.get("PATH", "").split(os.pathsep)
            if part and Path(part) != wrapper_path
        )
    if _permission_mode_is_bypass(permission_mode):
        wrapper_dir, real_gh = _install_gh_safety_wrapper(task_id)
        if wrapper_dir is None:
            return f"ERR {real_gh}"
        child_env["THREADKEEPER_GH_WRAPPER_DIR"] = str(wrapper_dir)
        if real_gh:
            child_env["THREADKEEPER_REAL_GH"] = real_gh
        child_env["PATH"] = (
            str(wrapper_dir) + os.pathsep + child_env.get("PATH", "")
        )
    else:
        inherited_wrapper = child_env.pop("THREADKEEPER_GH_WRAPPER_DIR", "")
        child_env.pop("THREADKEEPER_REAL_GH", None)
        if inherited_wrapper:
            child_env["PATH"] = os.pathsep.join(
                p for p in child_env.get("PATH", "").split(os.pathsep)
                if p != inherited_wrapper
            )
    # slim spawn → child loads NO embeddings (delegates semantic search to
    # the parent via search_via_parent). Override only if user didn't set
    # the env explicitly already (allow opt-out by setting =0 explicitly).
    if slim and "THREADKEEPER_NO_EMBEDDINGS" not in child_env:
        child_env["THREADKEEPER_NO_EMBEDDINGS"] = "1"
    from ..adapters.base import CHILD_MCP_ENV_KEYS
    mcp_env_overrides = {
        k: child_env[k] for k in CHILD_MCP_ENV_KEYS if k in child_env
    }
    # Resolve which CLI agent should run this child. Claude is the
    # historical default and the only path with full MCP-config
    # injection + session-id + append-system-prompt translation; for
    # codex/antigravity/copilot we take a simpler path via the adapter's
    # spawn_argv that builds basic argv only.
    from .. import spawn_config as _sc, identity as _id
    cli_clean = _sc.CLI_ALIASES.get(cli.strip().lower(), cli.strip().lower())
    if cli.strip() and cli_clean not in _sc.SUPPORTED_CLIS:
        return f"ERR spawn_unsupported cli={cli}"
    chosen_cli = cli_clean or _sc.resolve_agent(role or "", _id.active_cli())
    home_cli = _sc.model_home_cli(model) if model else ""
    if home_cli and chosen_cli in ("claude", "codex") and home_cli != chosen_cli:
        if cli_clean:
            return f"ERR model_cli_mismatch model={model} cli={chosen_cli}"
        chosen_cli = home_cli
    if research_policy:
        if chosen_cli != "claude":
            return (f"ERR research_restriction_unsupported cli={chosen_cli} "
                    "reason=native_tool_and_mcp_isolation")
        if not bin_ or not _claude_supports_restricted(bin_):
            return ("ERR research_restriction_unsupported cli=claude "
                    "reason=restricted_mode_unavailable")
        if role_clean == "evolve_researcher":
            if not _claude_supports_bare(bin_):
                return ("ERR research_restriction_unsupported cli=claude "
                        "reason=bare_mode_unavailable")
            if not child_env.get("ANTHROPIC_API_KEY", "").strip():
                return ("ERR research_restriction_unsupported cli=claude "
                        "reason=bare_mode_requires_api_key")
        permission_mode = "dontAsk"
        native_tools_override = research_policy[0]
    if _retry_policy is not None:
        saved_native = _retry_policy["native_tools"]
        if research_policy and (saved_native is None or not set(saved_native) <= set(research_policy[0])):
            return "ERR retry_research_policy_inconsistent"
        if research_policy and not set(filter(None, child_env[TOOL_PARENT_ALLOWLIST_ENV].split(","))) <= research_policy[1]:
            return "ERR retry_research_policy_inconsistent"
        native_tools_override = tuple(saved_native) if saved_native is not None else None
    chosen_model = model or _sc.resolve_model(chosen_cli, role or "")
    chosen_effort = effort or _sc.resolve_effort(chosen_cli, role or "")
    if chosen_cli == "claude" and not bin_:
        return "ERR claude_cli_not_found (set CLAUDE_CODE_EXECPATH or install claude)"
    # Cross-provider egress (issue #74): tell the child which LLM vendor will
    # consume its brief() so render_brief gates personal-class memory
    # deterministically on the spawn path — not relying on the child's own
    # ppid walk. Propagated both to the child process env (non-claude adapters
    # Popen with child_env) and the slim MCP config (claude children).
    child_env["THREADKEEPER_EGRESS_CONSUMER"] = chosen_cli
    mcp_env_overrides["THREADKEEPER_EGRESS_CONSUMER"] = chosen_cli
    stdin_text: Optional[str] = None
    stdin_path: Optional[Path] = None
    # One allowlist for every CLI: Claude receives it as --allowedTools, the
    # Codex adapter pre-approves its thread-keeper tools for this invocation.
    child_allowed_tools = (
        list(allowed_tools_override)
        if allowed_tools_override is not None
        else (
            [tool.strip() for tool in base_allowed_tools.split(",") if tool.strip()]
            if base_allowed_tools is not None
            else list(_CHILD_DEFAULT_ALLOWED_TOOLS)
        )
    ) + [tool.strip() for tool in extra_allowed_tools.split(",") if tool.strip()]
    if research_policy:
        child_allowed_tools = list(research_policy[0]) + [
            _THREAD_KEEPER_TOOL_PREFIX + name for name in sorted(research_policy[1])
        ]
    if _retry_policy is not None:
        child_allowed_tools = list(_retry_policy["allowed_tools"])
        if research_policy:
            permitted = set(research_policy[0]) | {
                _THREAD_KEEPER_TOOL_PREFIX + name for name in research_policy[1]
            }
            child_allowed_tools = [tool for tool in child_allowed_tools if tool in permitted]
            if not all(_THREAD_KEEPER_TOOL_PREFIX + name in child_allowed_tools
                       for name in research_policy[1]):
                return "ERR retry_research_policy_inconsistent"
    required_tools = _required_tools
    if _retry_policy is not None:
        saved_requirements = _retry_policy.get("required_tools")
        required_tools = (
            tuple(saved_requirements) if saved_requirements is not None
            else _legacy_retry_required_tools(role_clean, curator_launch, extra_allowed_tools)
        )
    refusal = _required_tool_refusal(
        required_tools, filter(None, child_env[TOOL_PARENT_ALLOWLIST_ENV].split(",")),
        child_allowed_tools, chosen_cli,
    )
    if refusal:
        return refusal
    if chosen_cli != "claude":
        from ..adapters import get_adapter
        _ad = get_adapter(chosen_cli)
        if _ad is None or not _ad.supports_spawn():
            return f"ERR spawn_unsupported cli={chosen_cli}"
        # Compress system-prompt extras + main prompt into one string —
        # non-Claude CLIs have no per-invocation --append-system-prompt.
        full_prompt = (sys_extra + "\n\n---\n\n" + prompt
                       if sys_extra else prompt)
        if getattr(_ad, "uses_stdin_prompt", False):
            stdin_text = full_prompt
        cmd = _ad.spawn_argv(
            full_prompt,
            model=chosen_model,
            effort=chosen_effort,
            permission_mode=permission_mode,
            extra_allowed_tools=",".join(child_allowed_tools),
        )
        if not cmd:
            return f"ERR spawn_failed cli={chosen_cli} reason=binary_not_found"
    else:
        stdin_text = None
        cmd = [bin_, "-p"]
        if research_policy:
            cmd.append("--restricted")
        if role_clean == "evolve_researcher":
            cmd.append("--bare")
        if _utf8_len(prompt) > CLAUDE_PROMPT_ARGV_MAX_BYTES:
            stdin_text = prompt
        else:
            cmd.append(prompt)
        cmd += [
            "--session-id", child_cid,
            ("--system-prompt" if role_clean == "evolve_researcher"
             else "--append-system-prompt"), sys_extra,
        ]
        if capture_output and not visible:
            from ..adapters.claude_code import STREAM_OUTPUT_ARGS

            cmd.extend(STREAM_OUTPUT_ARGS)
        if native_tools_override is not None:
            cmd += ["--tools", ",".join(native_tools_override)]
    # Everything below is Claude-flavour argv flags. Non-claude
    # adapters built their full argv via spawn_argv() above and skip
    # all of this. (When chosen_cli != "claude", `cmd` already
    # contains the full argv list ready for subprocess.Popen.)
    if chosen_cli != "claude":
        slim_cfg = None  # non-claude CLIs read MCP from their global config
    else:
        if permission_mode:
            cmd += ["--permission-mode", permission_mode]
        cmd += ["--allowedTools"] + child_allowed_tools
        if chosen_model:
            cmd += ["--model", chosen_model]
        if chosen_effort:
            cmd += ["--effort", chosen_effort]
        slim_cfg = None
        # slim=True: load ONLY thread-keeper MCP server. Skips context7,
        # figma, stitch and every other MCP from ~/.claude.json —
        # typically a 4-6× RAM reduction and a 10-30s faster cold start.
        # Use for review/curation children that only need thread-keeper
        # DB access (no Bash/Edit beyond claude built-ins, no external
        # API integrations).
        if slim:
            if research_policy:
                slim_cfg = _build_slim_mcp_config(
                    task_id, mcp_env_overrides, use_current_runtime=True,
                )
            else:
                slim_cfg = _build_slim_mcp_config(task_id, mcp_env_overrides)
            if slim_cfg is None:
                # Without the slim file the child would start every MCP server
                # the user configured; refuse instead of widening it.
                return "ERR slim_mcp_config_failed"
            cmd += ["--mcp-config", str(slim_cfg), "--strict-mcp-config"]
    from ..launch_policy import adapter_restrictions
    adapter_digest = adapter_restrictions(chosen_cli, slim_cfg, cmd)
    if _retry_policy is not None and adapter_digest != _retry_policy["adapter_digest"]:
        return "ERR retry_adapter_policy_changed"
    log_path: Optional[Path] = None
    try:
        task_log_dir = ensure_task_spool_dir(TASK_LOG_DIR)
    except OSError as e:
        return f"ERR task_spool_unavailable={e}"
    if stdin_text is not None:
        stdin_path = task_log_dir / f"{task_id}.stdin.txt"
        try:
            write_spool_text(
                stdin_path,
                stdin_text,
                exclusive=True,
                encoding="utf-8",
            )
        except OSError as e:
            return f"ERR prompt_stdin_write_failed={e}"
    if capture_output and not visible:
        log_path = task_log_dir / f"{task_id}.log"
    proc_pid = 0
    now_t = int(time.time())
    namespace = resolve_project_namespace(cwd)
    task_scope = "project" if namespace.project_id else "unresolved"
    now_ns = time.time_ns()
    trace_queue_wait_ms = (
        max(0, (now_ns - child_trace.started_ns) // 1_000_000)
        if child_trace is not None else None
    )
    ensure_session_started()

    # The budget check and the reservation commit in one short transaction,
    # so a concurrent spawner sees this child's estimate. Nothing below holds
    # the writer lock: git, spool files, and Popen run between two short
    # transactions, and a launch that never happens deletes its reservation.
    def _reserve(conn: sqlite3.Connection) -> str:
        from ..launch_policy import record_launch_policy, retry_policy
        if _retry_policy is not None and retry_policy(conn, retry_of) != _retry_policy:
            return "retry_policy_changed"
        ok, reason = check_budget(conn, _new_kb)
        if not ok:
            return reason
        conn.execute(
            "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
            "started_at, rss_kb, rss_updated_at, role, write_origin, "
            "permission_mode, extra_allowed_tools, capture_output, visible, slim, "
            "model, effort, append_system, chosen_cli, retry_of, retry_root, "
            "retry_attempt, project_id, memory_scope, traceparent, trace_tracestate, "
            "trace_baggage, trace_workflow_span_id, trace_parent_span_id, "
            "trace_started_ns, trace_queue_wait_ms) "
            "VALUES (" + ",".join("?" for _ in range(32)) + ")",
            (
                task_id, 0, parent_cid, child_cid, cwd, prompt, now_t,
                _new_kb, now_t, role_clean, write_origin, permission_mode,
                extra_allowed_tools, 1 if capture_output else 0,
                1 if visible else 0, 1 if slim else 0, chosen_model, chosen_effort,
                append_system, chosen_cli, retry_of or None,
                retry_root or None, int(retry_attempt or 0),
                namespace.project_id, task_scope,
                child_trace.traceparent if child_trace else None,
                child_trace.tracestate if child_trace else None,
                child_trace.baggage if child_trace else None,
                child_trace.workflow_span_id if child_trace else None,
                child_trace.parent_span_id if child_trace else None,
                child_trace.started_ns if child_trace else None,
                trace_queue_wait_ms,
            ),
        )
        conn.execute(
            "INSERT INTO child_memory_grants "
            "(child_cid,task_id,token_hash,access,namespace,origin,created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (child_cid, task_id, token_digest(memory_token), memory_access,
             memory_namespace, grant_origin, now_t),
        )
        if _retry_policy is not None:
            old_cid = _retry_policy["task"]["spawned_cid"]
            if _retry_policy["handoff"]:
                conn.execute(
                    "UPDATE evolve_research_handoffs SET owner_cid=? WHERE pass_id=? AND owner_cid=? AND status='pending'",
                    (child_cid, _retry_policy["handoff"], old_cid),
                )
            conn.execute("DELETE FROM child_memory_grants WHERE child_cid=?", (old_cid,))
        from ..tool_profiles import TOOL_PROFILE_ENV
        record_launch_policy(
            conn, task_id, child_cid, access=memory_access, namespace=memory_namespace,
            origin=grant_origin,
            allowed_tools=child_allowed_tools, native_tools=native_tools_override,
            profile={key: child_env[key] for key in (TOOL_PROFILE_ENV, TOOL_PARENT_ALLOWLIST_ENV)},
            assignment_prompt=_retry_policy["assignment_prompt"] if _retry_policy is not None else None,
            curator_launch=curator_launch,
            adapter_digest=adapter_digest, required_tools=required_tools,
        )
        if curator_launch is not None:
            from ..curator import _record_curator_child_launch
            _record_curator_child_launch(
                conn, curator_launch, task_id, child_cid,
            )
        return ""

    def _release(reason: str) -> str:
        def release_reservation(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM child_memory_grants WHERE task_id=?", (task_id,))
            conn.execute("DELETE FROM child_launch_policies WHERE task_id=?", (task_id,))
            if _retry_policy is not None:
                if _retry_policy["handoff"]:
                    conn.execute(
                        "UPDATE evolve_research_handoffs SET status='failed', failure='retry_launch_failed', completed_at=? "
                        "WHERE pass_id=? AND owner_cid=? AND status='pending'",
                        (int(time.time()), _retry_policy["handoff"], child_cid),
                    )
            conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))

        try:
            with issuing_grant():
                run_write("spawn_release", release_reservation)
        except sqlite3.Error:
            # The unlaunched row keeps pid=0, so the budget sweep reaps it
            # after SPAWN_VISIBLE_TTL_S instead of pinning capacity forever.
            pass
        return reason

    try:
        with issuing_grant():
            refusal = run_write("spawn_reserve", _reserve)
    except sqlite3.Error as e:
        return f"ERR spawn_reservation_failed={e}"
    if refusal:
        return f"ERR {refusal}"
    if worktree is not None:
        worktree_create_err = _create_spawn_worktree(worktree)
        if worktree_create_err:
            return _release(worktree_create_err)
        if _audit_base_branch:
            audit_err = _prepare_audit_worktree(worktree, _audit_base_branch)
            if audit_err:
                _remove_spawn_worktree(worktree)
                return _release(audit_err)
        cwd = str(worktree.child_cwd)
    elif _audit_base_branch:
        return _release("ERR audit_snapshot_worktree_required")
    try:
        if visible:
            # Build a self-contained .command shell script that Terminal.app
            # will execute in a fresh window. We export env, cd, exec claude,
            # then `read` so the window stays open for inspection.
            script_path = task_log_dir / f"{task_id}.command"
            cmd_line = " \\\n    ".join(shlex.quote(a) for a in cmd)
            if stdin_path is not None:
                cmd_line = f"{cmd_line} < {shlex.quote(str(stdin_path))}"
            # After the child exits in this shell, persist its real exit code
            # to the DB (the visible/pid=0 path is invisible to the parent
            # reaper's waitpid). Best-effort; never blocks window teardown.
            wrap_record = ""
            if _WRAP.exists():
                wrap_record = (
                    shlex.quote(sys.executable) + " "
                    + shlex.quote(str(_WRAP)) + " --record "
                    + shlex.quote(str(DB_PATH)) + " "
                    + shlex.quote(task_id) + ' "$rc" 2>/dev/null || true'
                )
            env_pairs = [
                ("THREADKEEPER_FORCE_CID", child_cid),
                ("THREADKEEPER_SPAWNED_CHILD", "1"),
                ("THREADKEEPER_MEMORY_ACCESS", memory_access),
                ("THREADKEEPER_MEMORY_TOKEN", memory_token),
                ("THREADKEEPER_MEMORY_NAMESPACE", memory_namespace),
                ("THREADKEEPER_TZ",
                 os.environ.get("THREADKEEPER_TZ", "UTC")),
            ]
            if child_trace is not None:
                env_pairs.append((TRACEPARENT_ENV, child_trace.traceparent))
                if child_trace.tracestate:
                    env_pairs.append((TRACESTATE_ENV, child_trace.tracestate))
                if child_trace.baggage:
                    env_pairs.append((BAGGAGE_ENV, child_trace.baggage))
            if write_origin:
                env_pairs.append(
                    ("THREADKEEPER_WRITE_ORIGIN", write_origin)
                )
            if "THREADKEEPER_CURATOR_PASS_ID" in child_env:
                env_pairs.append(
                    ("THREADKEEPER_CURATOR_PASS_ID",
                     child_env["THREADKEEPER_CURATOR_PASS_ID"])
                )
            if "THREADKEEPER_CURATOR_SNAPSHOT_DIR" in child_env:
                env_pairs.append(
                    ("THREADKEEPER_CURATOR_SNAPSHOT_DIR",
                     child_env["THREADKEEPER_CURATOR_SNAPSHOT_DIR"])
                )
            if "THREADKEEPER_CURATOR_PHASE" in child_env:
                env_pairs.append(
                    ("THREADKEEPER_CURATOR_PHASE",
                     child_env["THREADKEEPER_CURATOR_PHASE"])
                )
            if "THREADKEEPER_CURATOR_VERIFY_BATCH" in child_env:
                env_pairs.append(
                    ("THREADKEEPER_CURATOR_VERIFY_BATCH",
                     child_env["THREADKEEPER_CURATOR_VERIFY_BATCH"])
                )
            if _permission_mode_is_bypass(permission_mode):
                env_pairs.extend([
                    (
                        "THREADKEEPER_GH_WRAPPER_DIR",
                        child_env.get("THREADKEEPER_GH_WRAPPER_DIR", ""),
                    ),
                    (
                        "THREADKEEPER_REAL_GH",
                        child_env.get("THREADKEEPER_REAL_GH", ""),
                    ),
                    ("PATH", child_env.get("PATH", "")),
                ])
            if slim and "THREADKEEPER_NO_EMBEDDINGS" not in os.environ:
                env_pairs.append(("THREADKEEPER_NO_EMBEDDINGS", "1"))
            env_lines = "\n".join(
                f"export {k}={shlex.quote(v)}" for k, v in env_pairs
            )
            # tag the terminal window with a unique title so the closer
            # AppleScript finds exactly this tab (front-window heuristics
            # break when the user switches focus during the run).
            tag = f"thread-keeper-{task_id}"
            close_apple = (
                f'tell application "Terminal"\n'
                f'  repeat with w in windows\n'
                f'    repeat with t in tabs of w\n'
                f'      try\n'
                f'        if (name of t) contains "{tag}" then\n'
                f'          close w saving no\n'
                f'          return\n'
                f'        end if\n'
                f'      end try\n'
                f'    end repeat\n'
                f'  end repeat\n'
                f'end tell'
            )
            banner = _visible_banner(
                task_id=task_id, child_cid=child_cid,
                parent_cid=parent_cid or "", permission_mode=permission_mode,
            )
            script = f"""#!/bin/bash
set -u
{env_lines}
cd {shlex.quote(cwd)}
printf '\\033]0;{tag}\\007'
echo '── thread-keeper spawn ────────────────'
{banner}
echo '────────────────────────────────────────'
echo
{cmd_line}
rc=$?
{wrap_record}
echo
echo "── done (exit=$rc) — closing in 2s ──"
sleep 2
( osascript <<'OSA' >/dev/null 2>&1 &
{close_apple}
OSA
)
exit $rc
"""
            # The script `export`s the child's env (FORCE_CID, write-origin,
            # etc.) and is run by Terminal.app as the current user, so it
            # only needs owner rwx. Create it with no-follow/exclusive
            # semantics because the task id is externally guessable enough to
            # treat pre-planted spool entries as hostile.
            write_spool_text(
                script_path,
                script,
                file_mode=TASK_SPOOL_EXEC_MODE,
                exclusive=True,
            )
            try:
                subprocess.Popen(
                    ["open", "-a", "Terminal", str(script_path)],
                    env=child_env,
                )
            except (FileNotFoundError, OSError) as e:
                if worktree is not None:
                    _remove_spawn_worktree(worktree)
                return _release(f"ERR open_terminal_failed={e}")
            # pid for Terminal-launched claude isn't directly trackable from
            # here; tasks() relies on spawned_cid + jsonl mtime instead.
            proc_pid = 0
        else:
            # Run the child UNDER our exit-code recorder so return_code lands
            # in the DB from inside the child's own lifecycle — the parent
            # reaper's waitpid can't see cross-session children (the reason
            # return_code was always NULL). Degrade to the bare cmd if the
            # recorder file is somehow missing.
            launch_cmd = cmd
            if _WRAP.exists():
                launch_cmd = [
                    sys.executable, str(_WRAP), str(DB_PATH), task_id,
                    "--", *cmd,
                ]
            stdin_f = None
            if stdin_path is not None:
                stdin_f = stdin_path.open("rb")
            if log_path is not None:
                log_f = open_new_spool_binary(log_path)
                proc = subprocess.Popen(
                    launch_cmd,
                    cwd=cwd,
                    stdin=stdin_f or subprocess.DEVNULL,
                    stdout=log_f,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    env=child_env,
                )
                log_f.close()
            else:
                proc = subprocess.Popen(
                    launch_cmd,
                    cwd=cwd,
                    stdin=stdin_f or subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    env=child_env,
                )
            if stdin_f is not None:
                stdin_f.close()
            proc_pid = proc.pid
    except (FileNotFoundError, OSError) as e:
        if worktree is not None:
            _remove_spawn_worktree(worktree)
        return _release(f"ERR spawn_failed={e}")
    except Exception:
        if worktree is not None:
            _remove_spawn_worktree(worktree)
        _release("")
        raise

    def _record_launch(conn: sqlite3.Connection) -> None:
        from ..launch_policy import record_launch_cwd
        conn.execute(
            "UPDATE tasks SET pid=?, cwd=? WHERE id=?", (proc_pid, cwd, task_id),
        )
        record_launch_cwd(conn, task_id, cwd)
        _emit(conn, "spawn", target=task_id, summary=prompt[:140])

    pid_note = ""
    try:
        with issuing_grant():
            run_write("spawn_record", _record_launch)
    except sqlite3.Error as e:
        # The child is already running under its committed reservation, so
        # this is not a failed launch: a caller that retried would start a
        # duplicate. The budget sweep resolves the pid from spawned_cid, as it
        # does for visible children, and the wrapper still records the exit.
        logger.warning("spawn: task %s launched but pid not recorded: %s",
                       task_id, e)
        pid_note = " pid_recorded=0"
    mode = "visible" if visible else "headless"
    log_disp = log_path or ("Terminal.app" if visible else "devnull")
    return (
        f"ok task={task_id} pid={proc_pid} child_cid={child_cid[:8]} "
        f"parent_cid={(parent_cid or '-')[:8]} "
        f"perm={permission_mode or '-'} mode={mode} log={log_disp}{pid_note}"
    )


def _spawn_evolve_reviewer(prompt: str, cwd: str = "", append_system: str = "",
                           model: str = "", effort: str = "",
                           extra_allowed_tools: str = "",
                           capture_output: bool = True,
                           visible: bool = True,
                           slim: bool = True, audit_base_branch: str = "") -> str:
    """Launch the privileged reviewer through a server-owned capability."""
    from ..memory_access import TRUSTED_LAUNCH
    return _spawn_impl(
        prompt=prompt,
        cwd=cwd,
        append_system=append_system,
        model=model,
        effort=effort,
        permission_mode="bypassPermissions",
        extra_allowed_tools=extra_allowed_tools,
        capture_output=capture_output,
        visible=visible,
        role="evolve_reviewer",
        write_origin="evolve",
        slim=slim,
        memory_access="write",
        _memory_capability=TRUSTED_LAUNCH,
        _bypass_capability=_EVOLVE_BYPASS_CAPABILITY,
        _audit_base_branch=audit_base_branch,
        _required_tools=("evolve_issue_create", "evolve_decide", "broadcast"),
    )


def _spawn_evolve_applier(prompt: str, cwd: str = "", append_system: str = "",
                          model: str = "", effort: str = "",
                          extra_allowed_tools: str = "",
                          capture_output: bool = True,
                          visible: bool = True,
                          slim: bool = True,
                          required_tools: tuple[str, ...] = ("broadcast",)) -> str:
    """Launch the privileged applier through a server-owned capability."""
    from ..memory_access import TRUSTED_LAUNCH
    return _spawn_impl(
        prompt=prompt,
        cwd=cwd,
        append_system=append_system,
        model=model,
        effort=effort,
        permission_mode="bypassPermissions",
        extra_allowed_tools=extra_allowed_tools,
        capture_output=capture_output,
        visible=visible,
        role="evolve_applier",
        write_origin="evolve_apply",
        slim=slim,
        memory_access="write",
        _memory_capability=TRUSTED_LAUNCH,
        _bypass_capability=_EVOLVE_BYPASS_CAPABILITY,
        _required_tools=required_tools,
    )


def _spawn_proposal_verifier(prompt: str) -> str:
    """Launch the proposal verifier for the proposal-review loop.

    It writes no memory and its only thread-keeper tool records a verdict;
    a Claude child also gets no file, shell or web tool. The launch grant
    carries the origin that lets it record verdicts, so only this
    server-owned launcher can create a child whose verdicts the loop applies.
    """
    from ..memory_access import TRUSTED_LAUNCH, current_access
    from ..proposal_reviewer import VERDICT_TOOL, VERIFIER_ROLE
    from .memory_proposals import PROPOSAL_REVIEW_ORIGIN
    if current_access().child:
        return "ERR proposal_verifier_requires_trusted_launcher"
    return _spawn_impl(
        prompt=prompt,
        permission_mode="auto",
        capture_output=True,
        visible=False,
        role=VERIFIER_ROLE,
        write_origin=PROPOSAL_REVIEW_ORIGIN,
        slim=True,
        memory_access="read_only",
        allowed_tools_override=(VERDICT_TOOL,),
        native_tools_override=("ToolSearch",),
        _memory_capability=TRUSTED_LAUNCH,
    )


def _spawn_evolve_applier_maintenance(
    prompt: str, cwd: str = "", append_system: str = "", model: str = "",
    effort: str = "", extra_allowed_tools: str = "",
    capture_output: bool = True, visible: bool = True, slim: bool = True,
    required_tools: tuple[str, ...] = ("broadcast",),
) -> str:
    """Launch an applier maintenance child with fixed provenance, no bypass."""
    from ..memory_access import TRUSTED_LAUNCH
    return _spawn_impl(
        prompt=prompt,
        cwd=cwd,
        append_system=append_system,
        model=model,
        effort=effort,
        permission_mode="auto",
        extra_allowed_tools=extra_allowed_tools,
        capture_output=capture_output,
        visible=visible,
        role="evolve_applier",
        write_origin="evolve_apply",
        slim=slim,
        memory_access="write",
        _memory_capability=TRUSTED_LAUNCH,
        _required_tools=required_tools,
    )


@write_tool()
def spawn(prompt: str, cwd: str = "", append_system: str = "",
          model: str = "", effort: str = "",
          permission_mode: str = "auto",
          extra_allowed_tools: str = "",
          base_allowed_tools: str | None = None,
          capture_output: bool = True,
          visible: bool = True,
          role: str = "",
          write_origin: str = "",
          slim: bool = True, memory_access: str = "read_only") -> str:
    """Launch a new child session in parallel.

    This is the public MCP surface. `role` selects a cognitive stance and
    `write_origin` labels ordinary child provenance; neither grants elevated
    permissions. Privileged Evolve children use private server-owned launchers.
    Children default to `memory_access="read_only"`; `propose` queues memory
    writes for the proposal reviewer. Public callers cannot select `write`.
    Watchdog continuation retries use `_spawn_impl` so retry lineage/config
    fields do not leak into the normal tool contract.

    A client may pre-approve (`extra_allowed_tools`, `base_allowed_tools`)
    only thread-keeper tools and Read, Glob, Grep; server-owned callers of
    this function keep their own lists.
    """
    if client_tool() == "spawn":
        refusal = _preapproval_refusal(extra_allowed_tools, base_allowed_tools)
        if refusal:
            return refusal
    return _spawn_impl(
        prompt=prompt,
        cwd=cwd,
        append_system=append_system,
        model=model,
        effort=effort,
        permission_mode=permission_mode,
        extra_allowed_tools=extra_allowed_tools,
        base_allowed_tools=base_allowed_tools,
        capture_output=capture_output,
        visible=visible,
        role=role,
        write_origin=write_origin,
        slim=slim,
        memory_access=memory_access,
    )


@write_tool()
def tournament(prompt: str,
               roles: str = "skeptic,generator,critic",
               cwd: str = "",
               timeout_s: int = 240,
               visible: bool = False,
               model: str = "",
               effort: str = "") -> str:
    """Spawn N children with different roles on the same prompt, then collect
    their answers via a tagged broadcast and return a comparison.

    `roles`: comma-separated role names. Predefined: skeptic, generator,
    critic, archivist, synthesizer, explorer, executor. Custom names allowed
    (child gets generic instruction). Each role gets a distinct system
    prompt addendum encoding its mindset.

    Each child is told to broadcast its final output as exactly:
        [<tournament_id>] [<role>] <answer>
    Parent polls signals every 2s for matching prefixes until all answered
    or timeout.

    Returns: a per-role digest. Children write everything to thread-keeper
    so you can also inspect via tasks()/dialog_search() afterward.

    `visible=False` (default for tournaments — opening 5 Terminal windows is
    obnoxious). Override per-need."""
    import re
    role_list = [r.strip().lower() for r in roles.split(",") if r.strip()]
    if not role_list:
        return "ERR no_roles"
    if len(role_list) > 8:
        return f"ERR too_many_roles={len(role_list)} (max 8)"
    self_cid = _detect_self_cid()
    if not self_cid:
        return "ERR cannot_detect_self_cid"
    tid = "trn_" + secrets.token_hex(3)
    cwd = cwd.strip() or os.getcwd()

    spawned: list[dict] = []
    aug_template = (
        "Tournament {tid}, role: {role}.\n\n"
        "Task:\n{task}\n\n"
        "When you're done, broadcast EXACTLY this single line (no markdown, "
        "no quotes, replace <answer> with your final output):\n"
        "  [{tid}] [{role}] <answer>\n"
        "Keep <answer> under 600 chars. That's the only required deliverable; "
        "the tournament organizer harvests broadcasts matching that prefix."
    )
    for role in role_list:
        aug = aug_template.format(tid=tid, role=role, task=prompt)
        # call spawn() — it's a regular Python function under @mcp.tool
        result = spawn(
            prompt=aug,
            cwd=cwd,
            visible=visible,
            model=model,
            effort=effort,
            permission_mode="auto",
            role=role,
            memory_access="read_only",
        )
        spawn_result = parse_spawn_result(result)
        if spawn_result.ok:
            spawned.append({
                "role": role, "task_id": spawn_result.task_id,
                "spawn_result": spawn_result.text,
            })
        else:
            spawned.append({"role": role, "error": spawn_result.reason})

    started_at = int(time.time())
    deadline = started_at + max(15, min(int(timeout_s), 600))
    collected: dict[str, dict] = {}
    line_re = re.compile(
        rf"^\[{re.escape(tid)}\]\s*\[([^\]]+)\]\s*(.*)$", re.DOTALL
    )
    while len(collected) < len(role_list) and time.time() < deadline:
        # A short read per poll: this loop can run for up to ten minutes.
        with read_db() as conn:
            rows = conn.execute(
                "SELECT id, from_cid, content, created_at FROM signals "
                "WHERE kind='broadcast' AND created_at >= ? "
                "AND content LIKE ? ORDER BY created_at",
                (started_at - 2, f"[{tid}]%"),
            ).fetchall()
        for r in rows:
            m = line_re.match(r["content"])
            if not m:
                continue
            role_found = m.group(1).strip().lower()
            ans = m.group(2).strip()
            if role_found not in collected:
                collected[role_found] = {
                    "answer": ans,
                    "from": r["from_cid"][:8],
                    "at": r["created_at"],
                }
        if len(collected) >= len(role_list):
            break
        time.sleep(2)

    elapsed = int(time.time() - started_at)
    out = [
        f"tournament={tid} got={len(collected)}/{len(role_list)} "
        f"elapsed={elapsed}s"
    ]
    for s in spawned:
        if "error" in s:
            out.append(f"\n## {s['role']} — SPAWN_FAILED\n{s['error']}")
            continue
        role = s["role"]
        if role in collected:
            d = collected[role]
            out.append(
                f"\n## {role} (from {d['from']}, "
                f"+{fmt_age(int(time.time()) - d['at'])}_ago)"
            )
            out.append(d["answer"][:1200])
        else:
            out.append(
                f"\n## {role} — TIMEOUT (no broadcast within {elapsed}s; "
                f"task {s['task_id']} may still be running, check tasks())"
            )
    return "\n".join(out)


@read_tool()
def tasks(include_ended: bool = True, k: int = 15) -> str:
    """List spawned tasks: id, pid, status, elapsed, spawned_cid (if linked),
    prompt prefix from the last persisted reconciliation."""
    conn = get_db()
    try:
        _ensure_session(conn)
        where = "" if include_ended else "WHERE ended_at IS NULL"
        rows = conn.execute(
            f"SELECT * FROM tasks {where} ORDER BY started_at DESC LIMIT ?",
            (k,),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return "no_tasks"
    now_t = int(time.time())
    lines = []
    for t in rows:
        is_visible = not t["pid"] or t["pid"] <= 0
        if t["ended_at"]:
            rc = t["return_code"]
            rc_disp = "" if rc is None else f" rc={rc}"
            status = f"done@{fmt_age(now_t - t['ended_at'])}_ago{rc_disp}"
        elif is_visible:
            vstatus, _end = _visible_task_status(
                t["cwd"], t["spawned_cid"], t["started_at"]
            )
            status = vstatus
        elif alive(t["pid"]):
            status = "running"
        else:
            status = "dead?"
        elapsed = fmt_age(
            (t["ended_at"] or now_t) - t["started_at"]
        )
        snip = t["prompt"][:60].replace("\n", " ")
        if len(t["prompt"]) > 60:
            snip += "…"
        cid = (t["spawned_cid"] or "-")[:8]
        pid_disp = "vis" if is_visible else str(t["pid"])
        lines.append(
            f"{t['id']} pid={pid_disp} {status} elapsed={elapsed} "
            f"cid={cid} {q(snip)}"
        )
    return "\n".join(["freshness=cached"] + lines)


@write_tool(idempotent=True)
def tasks_refresh() -> str:
    """Reconcile tracked task lifecycle and spawned-session links now.

    This is the explicit write action for process reaping and lazy child CID
    linking. Read-only task/status surfaces only show the persisted cache.
    """
    conn = get_db()
    _ensure_session(conn)
    _refresh_tasks(conn)
    return "ok freshness=refreshed"


def _valid_task_id(task_id: str) -> bool:
    return task_id.startswith("tk_") and all(
        c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
        for c in task_id
    )


@read_tool()
def task_logs(task_id: str, tail_lines: int = 80) -> str:
    """Read tail of a spawned task's captured stdout/stderr log.

    Only registered tasks with captured output can be read. Returns the last
    `tail_lines` lines or 'no_log' if capture was disabled or the file is
    missing. A 256 KiB input suffix bounds even all-lines requests and long
    lines; a marker indicates when earlier bytes were omitted. Unsafe spool
    paths and files are refused without changing modes."""
    if not _valid_task_id(task_id):
        return "ERR invalid_task_id"
    with read_db() as conn:
        task = conn.execute(
            "SELECT capture_output FROM tasks WHERE id=?", (task_id,)
        ).fetchone()
    if task is None:
        return f"ERR task_not_found={task_id}"
    log_path = TASK_LOG_DIR / f"{task_id}.log"
    if task["capture_output"] == 0:
        return f"no_log path={log_path}"
    try:
        with open_task_log_read(TASK_LOG_DIR, log_path.name) as f:
            text, truncated = read_log_suffix(f, 256 * 1024)
    except FileNotFoundError:
        return f"no_log path={log_path}"
    except OSError as e:
        return f"ERR read_failed={e}"
    lines = text.splitlines()
    if tail_lines and len(lines) > tail_lines:
        lines = lines[-tail_lines:]
    result = "\n".join(lines) if lines else "(empty)"
    return f"{TASK_OUTPUT_TRUNCATED}\n{result}" if truncated else result


@read_tool()
def spawn_budget_status() -> SpawnBudgetStatus:
    """Report current spawn-budget usage: cap, used, free, plus per-running-task
    RSS. Used to decide whether another spawn() will be admitted.

    Values come from the budget daemon (refreshes every SPAWN_BUDGET_POLL_S
    seconds via `ps`). Just-spawned tasks show their initial estimate until
    the daemon catches up. Visible (pid=0, Terminal-launched) spawns are
    tracked too: the daemon resolves their live pid from the forced
    session-id and measures real RSS, and reaps a row whose cid never
    resolves past SPAWN_VISIBLE_TTL_S (#64).

    Returns structuredContent (SpawnBudgetStatus) plus the legacy text block."""
    from ..config import (
        SPAWN_BUDGET_MB,
        SPAWN_BUDGET_POLL_S,
        SPAWN_TOKEN_BUDGET,
        SPAWN_COST_BUDGET_USD,
    )
    from ..spawn_budget import _daily_spawn_usage
    from ..evolve_checks import audit_snapshot
    now_t = int(time.time())
    conn = get_db()
    try:
        _ensure_session(conn)
        rows = conn.execute(
            "SELECT id, pid, spawned_cid, prompt, rss_kb, rss_updated_at, "
            "started_at FROM tasks WHERE ended_at IS NULL "
            "ORDER BY started_at DESC LIMIT 20"
        ).fetchall()
        tokens_24h, cost_24h = _daily_spawn_usage(conn, now_t)
        checks = audit_snapshot(conn, now_t)
        caliper = checks["tokens"].get("24h", {}).get("caliper", {})
    finally:
        conn.close()
    used_kb = sum(
        (r["rss_kb"] or 0) for r in rows
    )
    enabled = SPAWN_BUDGET_MB > 0
    free_kb = max(0, SPAWN_BUDGET_MB * 1024 - used_kb) if enabled else None
    token_enabled = SPAWN_TOKEN_BUDGET > 0
    cost_enabled = SPAWN_COST_BUDGET_USD > 0
    tokens_free = (
        max(0, SPAWN_TOKEN_BUDGET - tokens_24h) if token_enabled else None
    )
    cost_free = (
        max(0.0, SPAWN_COST_BUDGET_USD - cost_24h) if cost_enabled else None
    )
    spend_suffix = (
        f" tokens_24h={tokens_24h}"
        + (f"/{SPAWN_TOKEN_BUDGET}" if token_enabled else "")
        + f" caliper_tokens_24h={caliper.get('tokens', 'unknown')}"
        + f" caliper_missing_24h={caliper.get('missing', 'unknown')}"
        + f" cost_24h=${cost_24h:.4f}"
        + (f"/${SPAWN_COST_BUDGET_USD:.4f}" if cost_enabled else "")
    )
    if not enabled:
        header = (
            f"budget=disabled used={used_kb // 1024}MB "
            f"running={len(rows)}{spend_suffix}"
        )
    else:
        header = (
            f"budget={SPAWN_BUDGET_MB}MB used={used_kb // 1024}MB "
            f"free={free_kb // 1024}MB running={len(rows)} "
            f"poll={SPAWN_BUDGET_POLL_S}s freshness=cached{spend_suffix}"
        )
    tasks: list[SpawnTaskRss] = []
    lines = [header]
    for r in rows:
        rss_mb = (r["rss_kb"] or 0) // 1024
        age_at = r["rss_updated_at"] or r["started_at"]
        age_s = now_t - age_at
        snip = r["prompt"][:50].replace("\n", " ")
        if len(r["prompt"]) > 50:
            snip += "…"
        cid = (r["spawned_cid"] or "-")[:8]
        pid = r["pid"] or 0
        pid_disp = "vis" if pid <= 0 else str(pid)
        tasks.append(SpawnTaskRss(
            id=r["id"], pid=pid, cid=cid, rss_mb=rss_mb,
            age_s=age_s, prompt=snip,
        ))
        lines.append(
            f"  {r['id']} pid={pid_disp} cid={cid} rss={rss_mb}MB "
            f"age={fmt_age(age_s)} {q(snip)}"
        )
    model = SpawnBudgetStatus(
        enabled=enabled,
        cap_mb=SPAWN_BUDGET_MB if enabled else None,
        used_mb=used_kb // 1024,
        free_mb=(free_kb // 1024) if free_kb is not None else None,
        token_budget_enabled=token_enabled,
        token_budget=SPAWN_TOKEN_BUDGET if token_enabled else None,
        tokens_24h=tokens_24h,
        caliper_tokens_24h=caliper.get("tokens"),
        audit_checks=checks,
        tokens_free=tokens_free,
        cost_budget_enabled=cost_enabled,
        cost_budget_usd=SPAWN_COST_BUDGET_USD if cost_enabled else None,
        cost_usd_24h=cost_24h,
        cost_free_usd=cost_free,
        running=len(rows),
        poll_s=SPAWN_BUDGET_POLL_S if enabled else None,
        tasks=tasks,
    )
    return structured_result(header if not rows else "\n".join(lines), model)


@write_tool(idempotent=True)
def spawn_budget_set(limit_mb: int) -> str:
    """Override the spawn-budget cap for this process (in MB). Set 0 to
    disable enforcement. Does NOT persist across restarts — set
    THREADKEEPER_SPAWN_BUDGET_MB env for persistence.

    Useful when a heavy task needs a higher temporary ceiling, or to drop
    the cap mid-session if you notice the laptop struggling."""
    if limit_mb < 0:
        return "ERR limit_mb_must_be_non_negative"
    from .. import config
    config.SPAWN_BUDGET_MB = int(limit_mb)
    if limit_mb == 0:
        return "ok: budget enforcement DISABLED (existing children unaffected)"
    return f"ok: SPAWN_BUDGET_MB now {limit_mb}MB (was via env or previous override)"


@read_tool()
def spawn_status() -> SpawnStatus:
    """Show which CLI thread-keeper detected as its host, and which CLI
    each spawn role resolves to (after env + file overrides). Use to
    sanity-check spawn config when you want loops to fire through a
    specific agent.

    Resolution priority (highest first), all in ~/.threadkeeper/.env:
      • THREADKEEPER_SPAWN__LOOP__<ROLE>=<cli>
      • THREADKEEPER_SPAWN__DEFAULT=<cli>
      • active CLI detected at startup
      • final fallback: claude

    Manual model pinning:
      • THREADKEEPER_SPAWN__MODEL__<CLI-or-ROLE>=<model>

    Manual reasoning effort:
      • THREADKEEPER_SPAWN__EFFORT__<CLI-or-ROLE>=<level>

    Returns structuredContent (SpawnStatus) plus the legacy text block.
    """
    from .. import spawn_config as _sc, identity as _id
    from ..model_catalog import settings_catalog
    active = _id.active_cli()
    role_resolution = _sc.summary_table(active)
    lines = [
        f"active_cli={active or '(none detected)'}",
        "",
        "per-role resolution:",
        role_resolution,
        "",
        "spawn capability by CLI:",
    ]
    catalog = settings_catalog(refresh=False)
    capabilities: list[CliCapability] = []
    for item in catalog["clis"]:
        capability = CliCapability(
            cli=item["id"], available=item["installed"],
            bin=(item.get("executable") or "").split("/")[-1] or None,
            **{k: v for k, v in item.items() if k not in {"id", "installed", "name"}},
        )
        capabilities.append(capability)
        state = "ok" if capability.available else "not on PATH"
        lines.append(
            f"  {capability.cli:<12} {state} version={capability.version or '-'} "
            f"models={len(capability.models)} source={capability.model_source}"
        )
    roles = [SpawnRoleResolution(**item) for item in catalog["agent_roles"]]
    model = SpawnStatus(
        active_cli=active or None,
        role_resolution=role_resolution,
        capabilities=capabilities,
        roles=roles,
        catalog_generated_at=catalog["generated_at"],
    )
    return structured_result("\n".join(lines), model)


def task_kill(task_id: str, force: bool = False) -> str:
    """Stop a spawned task. SIGTERM by default; force=True sends SIGKILL.

    Headless children launch detached (``start_new_session=True``) under the
    exit-code recorder, so the tracked pid is the session/group leader and
    the real CLI child shares its process group. We signal the whole group
    (``killpg``) rather than the bare pid: ``force`` sends SIGKILL, which the
    recorder cannot forward (SIGKILL is uncatchable), so a pid-only kill
    would drop the wrapper and orphan the live ``claude`` child. Killing the
    group reaps wrapper + child together (and any same-group MCP subprocesses
    the child started). Falls back to a single-pid ``kill`` if the group send
    is refused.
    """
    ensure_session_started()
    with read_db() as conn:
        row = conn.execute(
            "SELECT pid, ended_at FROM tasks WHERE id=?", (task_id,)
        ).fetchone()
    if not row:
        return f"ERR task_not_found={task_id}"
    if row["ended_at"]:
        return f"already_ended task={task_id}"
    pid = row["pid"]
    if not pid or pid <= 0:
        # Visible/Terminal tasks aren't tracked by pid (pid=0). Signalling
        # pid 0 would hit the server's OWN process group — refuse instead.
        return (f"ERR not_killable_by_pid task={task_id} "
                f"(visible/terminal task — close its window)")

    def _mark_dead() -> str:
        run_write(
            "task_kill_mark_dead",
            lambda c: c.execute(
                "UPDATE tasks SET ended_at=? WHERE id=?",
                (int(time.time()), task_id),
            ),
        )
        return f"already_dead task={task_id}"

    sig_to_send = _sig.SIGKILL if force else _sig.SIGTERM
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        return _mark_dead()
    try:
        os.killpg(pgid, sig_to_send)
    except ProcessLookupError:
        return _mark_dead()
    except PermissionError:
        # Group send refused (cross-owner group); fall back to the pid.
        try:
            os.kill(pid, sig_to_send)
        except ProcessLookupError:
            return _mark_dead()
        except PermissionError:
            return f"ERR permission_denied pid={pid}"
    return f"signal={sig_to_send.name} sent task={task_id} pid={pid}"
