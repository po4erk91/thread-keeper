"""Live ingestion of Claude Code jsonl transcripts into dialog_messages/_fts.
Background daemon ticks every INGEST_INTERVAL_S; brief() can also call _ingest_recent_only directly."""
from __future__ import annotations

import fnmatch
import glob
import json as _json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime as _dt
from pathlib import Path
from typing import Optional

from .config import (
    BACKGROUND_DAEMONS_ALLOWED,
    CLAUDE_SKILLS_DIR,
    INGEST_CAP_PER_CALL,
    INGEST_INTERVAL_S,
    INGEST_RECENT_WINDOW_S,
    REDACT_DIALOG_SECRETS,
    SEMANTIC_AVAILABLE,
)
from .db import get_db, rollback_quietly
from .embeddings import _embed, embed_tag
from .skill_outcomes import classify_pending_outcomes

_ingest_thread: Optional[threading.Thread] = None
_initial_ingest_thread: Optional[threading.Thread] = None
_ingest_lock = threading.Lock()
# Set when the startup catch-up could not run because the local-ingest journal
# was not installed yet. The live loop repeats the full pass once it is: files
# older than the live window would otherwise stay out of the journal until the
# next restart.
_full_ingest_deferred = False
_full_ingest_deferred_since = 0.0
# Bounded wait for a postponed journal install before an ingest pass.
_JOURNAL_WAIT_S = 5.0
_ingest_recent_window_s = INGEST_RECENT_WINDOW_S
_last_ingest_event_at = 0
_INGEST_EVENT_IDLE_THROTTLE_S = 60

_AUTH_HEADER_RE = re.compile(
    r"(?i)(\b(?:Authorization|Proxy-Authorization)\s*:\s*"
    r"(?:Bearer|Token|Basic|OAuth)\s+)"
    r"([A-Za-z0-9._~+/=-]{8,})"
)
_BEARER_RE = re.compile(
    r"(?i)\b((?:Bearer|OAuth)\s+)([A-Za-z0-9._~+/=-]{16,})"
)
_AWS_ACCESS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
# The key body is base64 lines split by real or JSON-escaped line breaks. A
# block cut short by the transcript has no END line, so the tail is optional;
# body lines must be long, or ordinary words after a cut block would go too.
_KEY_LINE_BREAK = r"(?:\s|\\[nr])"
_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rf"(?:{_KEY_LINE_BREAK}+[A-Za-z0-9+/=]{{16,}})*"
    rf"(?:(?:{_KEY_LINE_BREAK}+[A-Za-z0-9+/=]{{1,15}})?{_KEY_LINE_BREAK}*"
    r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----)?"
)
# Header and payload are base64url JSON objects, so both start with "eyJ".
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
)
_URL_PASSWORD_RE = re.compile(
    r"(\b[a-z][a-z0-9+.-]*://[^\s/:@]+:)([^\s/@]+)(@)"
)
_GITHUB_TOKEN_RE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"
)
_OPENAI_KEY_RE = re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9][A-Za-z0-9_-]{18,}\b")
_ANTHROPIC_KEY_RE = re.compile(r"\bsk-ant-[A-Za-z0-9_-]{18,}\b")
_SLACK_TOKEN_RE = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{18,}\b")
_NPM_TOKEN_RE = re.compile(r"\bnpm_[A-Za-z0-9]{20,}\b")
_SENSITIVE_KEY = (
    r"[A-Za-z0-9_.-]*(?:TOKEN|SECRET|API[_-]?KEY|ACCESS[_-]?KEY|"
    r"PRIVATE[_-]?KEY|CLIENT[_-]?SECRET|PASSWORD|PASSWD|PWD|CREDENTIAL)"
    r"[A-Za-z0-9_.-]*"
)
_SECRET_ASSIGN_QUOTED_RE = re.compile(
    rf"(?i)(\b{_SENSITIVE_KEY}\s*[:=]\s*)(?P<quote>[\"'])"
    rf"(?P<value>[^\"'\n]{{4,}})(?P=quote)"
)
_SECRET_ASSIGN_RE = re.compile(
    rf"(?i)(\b{_SENSITIVE_KEY}\s*[:=]\s*)([^\s`'\"<>\[]{{4,}})"
)
_NPMRC_CREDENTIAL_RE = re.compile(
    r"(?im)(^|[\s])"
    r"((?://[^\s:=]+(?::\d+)?/?:)?"
    r"(?:_authToken|_auth|password|username)\s*=\s*)"
    r"([^\s`'\"<>]{4,})"
)
_NETRC_LOGIN_PASSWORD_RE = re.compile(
    r"(?i)(\bmachine\s+\S+\s+login\s+)(\S+)(\s+password\s+)(\S+)"
)


def _scrub_dialog_secrets(text: str) -> str:
    """Mask credential-shaped values before dialog text reaches durable stores."""
    if not REDACT_DIALOG_SECRETS:
        return text
    scrubbed = str(text or "")
    # Whole key blocks go first: a later pattern would mask only their first
    # word and leave the key body behind.
    scrubbed = _PRIVATE_KEY_BLOCK_RE.sub("[REDACTED:PRIVATE_KEY]", scrubbed)
    scrubbed = _URL_PASSWORD_RE.sub(r"\1[REDACTED:URL_PASSWORD]\3", scrubbed)
    scrubbed = _AUTH_HEADER_RE.sub(
        r"\1[REDACTED:AUTHORIZATION]", scrubbed
    )
    scrubbed = _BEARER_RE.sub(r"\1[REDACTED:BEARER_TOKEN]", scrubbed)
    scrubbed = _NETRC_LOGIN_PASSWORD_RE.sub(
        r"\1[REDACTED:NETRC_LOGIN]\3[REDACTED:NETRC_PASSWORD]",
        scrubbed,
    )
    scrubbed = _NPMRC_CREDENTIAL_RE.sub(
        r"\1\2[REDACTED:NPMRC_CREDENTIAL]", scrubbed
    )
    scrubbed = _SECRET_ASSIGN_QUOTED_RE.sub(
        r"\1\g<quote>[REDACTED:SECRET]\g<quote>", scrubbed
    )
    scrubbed = _SECRET_ASSIGN_RE.sub(
        r"\1[REDACTED:SECRET]", scrubbed
    )
    scrubbed = _ANTHROPIC_KEY_RE.sub("[REDACTED:ANTHROPIC_API_KEY]", scrubbed)
    scrubbed = _OPENAI_KEY_RE.sub("[REDACTED:OPENAI_API_KEY]", scrubbed)
    scrubbed = _GITHUB_TOKEN_RE.sub("[REDACTED:GITHUB_TOKEN]", scrubbed)
    scrubbed = _SLACK_TOKEN_RE.sub("[REDACTED:SLACK_TOKEN]", scrubbed)
    scrubbed = _NPM_TOKEN_RE.sub("[REDACTED:NPM_TOKEN]", scrubbed)
    scrubbed = _AWS_ACCESS_KEY_RE.sub(
        "[REDACTED:AWS_ACCESS_KEY_ID]", scrubbed
    )
    scrubbed = _JWT_RE.sub("[REDACTED:JWT]", scrubbed)
    return scrubbed


def ingest_deny_globs() -> tuple[str, ...]:
    """Return the active pre-ingest CWD/project exclusion patterns.

    The environment value is deliberately read from ``config`` on each pass so
    hot-config reloads take effect without restarting the ingester. The file is
    also read per pass: it is a small, local policy file and immediate pickup is
    more important than caching it in a process that may run for days.
    """
    from . import config

    entries: list[str] = []
    for part in str(config.INGEST_DENY_GLOBS or "").replace("\n", ",").split(","):
        item = part.strip()
        if item:
            entries.append(item)
    try:
        lines = Path(config.INGEST_DENYLIST_FILE).expanduser().read_text(
            encoding="utf-8"
        ).splitlines()
    except OSError:
        lines = []
    for line in lines:
        item = line.strip()
        if item and not item.startswith("#"):
            entries.append(item)
    # Preserve order for status output while making duplicated config harmless.
    return tuple(dict.fromkeys(entries))


def _normalized_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(
        os.path.abspath(os.path.expanduser(str(value)))
    ))


def _origin_is_denied(origin_path: str, patterns: tuple[str, ...]) -> bool:
    """Whether an adapter-reported project/CWD is excluded by policy.

    A literal entry covers the project directory and descendants; wildcard
    entries use shell-style glob matching against the normalized absolute CWD.
    """
    if not origin_path:
        return False
    origin = _normalized_path(origin_path)
    for raw_pattern in patterns:
        pattern = _normalized_path(raw_pattern)
        if fnmatch.fnmatchcase(origin, pattern):
            return True
        if not glob.has_magic(pattern) and origin.startswith(pattern + os.sep):
            return True
    return False


def ingest_denylist_status(conn: sqlite3.Connection) -> tuple[tuple[str, ...], int]:
    """Return active patterns and the durable total of skipped messages."""
    try:
        skipped = conn.execute(
            "SELECT COALESCE(SUM(CAST(target AS INTEGER)), 0) "
            "FROM events WHERE kind='ingest_deny_skipped'"
        ).fetchone()[0]
    except sqlite3.OperationalError:
        skipped = 0
    return (ingest_deny_globs(), int(skipped or 0))


def _record_ingest_pass(
    conn: sqlite3.Connection,
    *,
    mode: str,
    new_msgs: int,
    files_seen: int,
    skipped_msgs: int = 0,
) -> None:
    """Emit a lightweight telemetry event for status/UI clients.

    The live ingester can tick every few seconds, so empty passes are throttled
    while non-empty passes are always recorded.
    """
    global _last_ingest_event_at
    now = int(time.time())
    if (new_msgs <= 0 and skipped_msgs <= 0
            and now < _last_ingest_event_at + _INGEST_EVENT_IDLE_THROTTLE_S):
        return
    try:
        from . import identity

        session_id = identity._session_id or ""
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?, 'ingest_pass', ?, ?, ?)",
            (
                session_id,
                str(now),
                f"ok mode={mode} new={int(new_msgs)} files={int(files_seen)} "
                f"skipped={int(skipped_msgs)}",
                now,
            ),
        )
        if skipped_msgs:
            # Store only a count, never the excluded path or transcript text.
            conn.execute(
                "INSERT INTO events (session_id, kind, target, summary, created_at) "
                "VALUES (?, 'ingest_deny_skipped', ?, ?, ?)",
                (
                    session_id,
                    str(int(skipped_msgs)),
                    f"mode={mode} skipped={int(skipped_msgs)}",
                    now,
                ),
            )
        conn.commit()
        _last_ingest_event_at = now
    except sqlite3.OperationalError:
        rollback_quietly(conn)


def _backfill_dialog_fts_if_empty(conn: sqlite3.Connection) -> None:
    """Safety net: repopulate the external-content dialog_fts index when it
    is meaningfully behind dialog_messages (a restored DB, a wiped index).
    Day-to-day sync is owned by the dialog_fts_* triggers; the v1→v2
    migration does the initial rebuild. FTS5 'rebuild' re-reads every
    dialog_messages.content row. Always refreshes the fts_backfilled style
    key that brief() surfaces.

    Counts against dialog_fts_docsize, not dialog_fts itself: an
    unconstrained `SELECT COUNT(*) FROM dialog_fts` on an external-content
    table is satisfied by scanning dialog_messages' rowids directly, so it
    reads as "populated" even when the search index is empty. docsize has
    exactly one row per rowid actually indexed, so it's the real signal."""
    try:
        msg_cnt = conn.execute(
            "SELECT COUNT(*) c FROM dialog_messages"
        ).fetchone()["c"]
        fts_cnt = conn.execute(
            "SELECT COUNT(*) c FROM dialog_fts_docsize"
        ).fetchone()["c"]
    except sqlite3.OperationalError:
        return
    if fts_cnt < msg_cnt - 5:
        try:
            conn.execute("INSERT INTO dialog_fts(dialog_fts) VALUES('rebuild')")
        except sqlite3.OperationalError:
            return
        fts_cnt = conn.execute(
            "SELECT COUNT(*) c FROM dialog_fts_docsize"
        ).fetchone()["c"]
    conn.execute(
        "INSERT INTO style (key, value, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at",
        ("fts_backfilled", str(fts_cnt), int(time.time())),
    )
    conn.commit()


def _parse_ts(ts: str) -> int:
    try:
        return int(_dt.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
    except Exception:
        return int(time.time())


def _scan_message_for_skill_use(msg: dict) -> list[str]:
    """Return Skill tool_use invocations found in a single message dict.
    Handles both flat and nested content arrays; accepts either 'skill' or
    'name' key inside the tool_use input payload. Returns [] for non-
    matching messages.
    """
    found: list[str] = []

    def _walk(node) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
            return
        if not isinstance(node, dict):
            return
        if node.get("type") == "tool_use" and node.get("name") == "Skill":
            inp = node.get("input") or {}
            if isinstance(inp, dict):
                val = inp.get("skill") or inp.get("name")
                if isinstance(val, str) and val:
                    found.append(val)
        # Recurse into anything that might wrap further content blocks.
        for v in node.values():
            if isinstance(v, (list, dict)):
                _walk(v)

    _walk(msg)
    return found


_SLASH_COMMAND_RE = re.compile(r"<command-name>/([A-Za-z0-9][A-Za-z0-9:_.-]*)</command-name>")


def _slash_skill_invocations(conn: sqlite3.Connection, text: str) -> list[str]:
    """Skills a user ran as /name in this message.

    Only names that already exist as skills count, so built-in commands such
    as /clear never become fake skill rows.
    """
    found: list[str] = []
    for name in _SLASH_COMMAND_RE.findall(text or ""):
        known = conn.execute(
            "SELECT 1 FROM skill_usage WHERE name=?", (name,),
        ).fetchone() or (CLAUDE_SKILLS_DIR / name / "SKILL.md").is_file()
        if known:
            found.append(name)
    return found


def _is_spawned_child_session(conn: sqlite3.Connection,
                             session_id: Optional[str]) -> bool:
    """True when `session_id` belongs to autonomous child lineage.

    Skill use inside review-fork/native child descendants must NOT count toward
    tier promotion — the system observing its own behavior can't promote a
    skill, mirroring the dialectic evidence discount.

    Best-effort: task lineage is linked lazily, so a just-started child may
    briefly read as foreground. Acceptable — the backfill pass corrects it
    once the link resolves."""
    from .harvest import is_harvest_excluded_session

    return is_harvest_excluded_session(conn, session_id)


def _spawned_child_sessions(conn: sqlite3.Connection,
                            prepared: list[dict]) -> dict[str, bool]:
    """Child-lineage verdict for each session whose prepared messages use a skill.

    The lookup scans whole transcripts, so `_ingest_file` resolves it before
    its write transaction opens. A marker carried by this batch counts as
    well: its row is not stored yet.
    """
    from .harvest import carries_session_marker

    marked_sessions = {
        item["message"].session_id
        for item in prepared
        if item["message"].session_id
        and item["message"].role == "user"
        and carries_session_marker(item["text"])
    }
    skill_sessions = {
        item["message"].session_id or "" for item in prepared if item["skills"]
    }
    return {
        session_id: session_id in marked_sessions
        or _is_spawned_child_session(conn, session_id)
        for session_id in skill_sessions
    }


def _normalize_codex_spawned_session_ids(conn: sqlite3.Connection) -> int:
    """Backfill Codex spawned transcripts from rollout UUID to forced cid.

    New ingest gets this directly from CodexAdapter.iter_messages(). This keeps
    older rows consistent so tasks.spawned_cid joins work without depending on
    the preamble-content fallback forever.
    """
    try:
        rows = conn.execute(
            "SELECT DISTINCT session_id, content FROM dialog_messages "
            "WHERE source='codex' AND role='user' "
            "AND instr(content, 'You were spawned in the background') > 0"
        ).fetchall()
    except sqlite3.OperationalError:
        return 0
    if not rows:
        return 0

    from .adapters.codex import _forced_cid_from_text

    mappings: dict[str, str] = {}
    for row in rows:
        old = row["session_id"] or ""
        forced = _forced_cid_from_text(row["content"] or "")
        if old and forced and old != forced:
            mappings[old] = forced
    if not mappings:
        return 0

    changed = 0
    for old, forced in mappings.items():
        cur = conn.execute(
            "UPDATE dialog_messages SET session_id=? "
            "WHERE source='codex' AND session_id=?",
            (forced, old),
        )
        changed += cur.rowcount if cur.rowcount else 0
        try:
            conn.execute(
                "UPDATE dialectic_observations SET source_cid=? "
                "WHERE source_cid=?",
                (forced, old),
            )
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute(
                "UPDATE extract_candidates SET source_cid=? "
                "WHERE source_cid=?",
                (forced, old),
            )
        except sqlite3.OperationalError:
            pass
    return changed


def _record_skill_use(conn: sqlite3.Connection, skill_name: str,
                     created_at: int,
                     session_id: Optional[str] = None,
                     source: str = "claude_code",
                     spawned_child: Optional[bool] = None) -> None:
    """Record one observed Skill invocation against skill_usage.

    `spawned_child` is the session's child-lineage verdict when the caller
    already resolved it; a caller inside a write transaction must, because
    the lookup is slow.

    `use_count` (raw) always increments. `foreground_use_count` — the
    counter that GATES tier promotion — increments only for genuine
    foreground sessions, not spawned review-fork children. On a real
    foreground bump, recompute the skill's tier so the hypothesis →
    observed → validated ladder actually advances from passive usage.

    Idempotent via the last_used_at guard (re-ingesting the same message
    won't double-count). Single combined UPDATE so the guard sees the
    pre-update last_used_at for both counters."""
    if spawned_child is None:
        spawned_child = _is_spawned_child_session(conn, session_id)
    fg = 0 if spawned_child else 1
    from .skill_usage_ledger import insert_use_event
    insert_use_event(
        conn, skill_name, source, session_id or "", "skill_tool",
        created_at, foreground=bool(fg),
    )
    try:
        conn.execute(
            "INSERT INTO skill_usage "
            "(name, created_at, created_by_origin) "
            "VALUES (?, ?, 'foreground') "
            "ON CONFLICT(name) DO NOTHING",
            (skill_name, created_at),
        )
        cur = conn.execute(
            "UPDATE skill_usage "
            "SET last_used_at=?, use_count=use_count+1, "
            "    foreground_use_count=foreground_use_count+? "
            "WHERE name=? AND classification='production' AND (last_used_at IS NULL "
            "OR last_used_at < ?)",
            (created_at, fg, skill_name, created_at),
        )
    except sqlite3.OperationalError:
        return  # skill_usage missing on this conn
    if fg and cur.rowcount:
        try:
            from .tools.skills import _recompute_skill_tier
            _recompute_skill_tier(conn, skill_name, created_at)
        except (ImportError, sqlite3.OperationalError):
            pass


def _skill_roots() -> list[Path]:
    """Every skills root a CLI on this machine reads."""
    from .adapters import installed_adapters

    roots = [CLAUDE_SKILLS_DIR]
    for adapter in installed_adapters():
        root = adapter.skills_dir()
        if root is not None and root not in roots:
            roots.append(root)
    return roots


def _record_cli_skill_signals(conn: sqlite3.Connection, adapter, fp: Path) -> int:
    """Count skill opens and ``$name`` invocations for CLIs without a Skill
    tool call (Codex, Antigravity, Copilot). Idempotent per transcript."""
    scan = getattr(adapter, "iter_skill_signals", None)
    if scan is None:
        return 0
    try:
        signals = scan(fp)
    except OSError:
        return 0
    if not signals:
        return 0
    from .skill_usage_ledger import record_signals

    return record_signals(
        conn, adapter.name, signals,
        roots=_skill_roots(), is_excluded_session=_is_spawned_child_session,
    )


SKILL_SIGNAL_BACKFILL_KEY = "skill_signal_backfill_v1"


def backfill_cli_skill_signals(conn: sqlite3.Connection, *, force: bool = False) -> int:
    """One-time count of historical non-Claude skill uses.

    Ingest only rereads a transcript when it grows, so history that was
    ingested before the signal scan existed needs one full pass. A style key
    records completion; ``force`` reruns it (the ledger keeps it idempotent).
    """
    try:
        done = conn.execute(
            "SELECT value FROM style WHERE key=?", (SKILL_SIGNAL_BACKFILL_KEY,),
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    if done and not force:
        return 0
    from .adapters import installed_adapters

    counted = 0
    for adapter in installed_adapters():
        for fp in adapter.transcript_files():
            counted += _record_cli_skill_signals(conn, adapter, fp)
            conn.commit()
    conn.execute(
        "INSERT INTO style (key, value, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at",
        (SKILL_SIGNAL_BACKFILL_KEY, str(counted), int(time.time())),
    )
    conn.commit()
    return counted


def _extract_text(msg: dict) -> str:
    """Pull searchable text from a message; skip tool_use args, cap tool_results."""
    content = msg.get("content", "")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        t = block.get("type")
        if t == "text":
            parts.append(block.get("text", ""))
        elif t == "thinking":
            parts.append(f"[thinking] {block.get('thinking', '')}")
        elif t == "tool_result":
            tr = block.get("content", "")
            if isinstance(tr, list):
                tr = " ".join(b.get("text", "") for b in tr if isinstance(b, dict))
            if isinstance(tr, str) and tr:
                parts.append(f"[tool_result] {tr[:800]}")
        # tool_use blocks deliberately skipped (noisy for semantic search)
    return "\n".join(p for p in parts if p)


def _transcript_stat(adapter, fp: Path) -> tuple[float, int]:
    """Change signature of one transcript file, via the adapter when it has
    its own (test doubles and legacy adapters fall back to fp.stat())."""
    probe = getattr(adapter, "transcript_stat", None)
    if probe is not None:
        return probe(fp)
    st = fp.stat()
    return st.st_mtime, st.st_size


def _ingest_state_key(adapter, fp: Path) -> str:
    probe = getattr(adapter, "ingest_state_key", None)
    return probe(fp) if probe is not None else str(fp)


def _awaits_first_read(conn: sqlite3.Connection, adapter, fp: Path) -> bool:
    """True while a setting-dependent cursor has not completed a pass. The
    live loop then reads the file even if it was not modified recently, so a
    changed setting does not wait for the next restart."""
    key = _ingest_state_key(adapter, fp)
    if key == str(fp):
        return False
    row = conn.execute(
        "SELECT last_mtime FROM ingest_state WHERE file_path=?", (key,)
    ).fetchone()
    return row is None or not row["last_mtime"]


def _transcript_mtime(adapter, fp: Path) -> float:
    try:
        return _transcript_stat(adapter, fp)[0]
    except OSError:
        return 0


def _ingest_file(conn: sqlite3.Connection, fp: Path, max_msgs: int,
                 adapter=None, skipped_counter: Optional[list[int]] = None) -> int:
    """Incrementally ingest one transcript file from the given adapter.
    Returns number of new messages added.

    When `adapter` is None (legacy callers), the Claude Code adapter is
    used so the function's old contract still holds.

    Strategy: skip the file entirely if neither its mtime nor size has
    advanced past ingest_state. Otherwise use `adapter.iter_messages(fp)`
    to enumerate normalized messages and dedup via dialog_messages.uuid.
    If max_msgs is hit, preserve the prior cursor so the next pass rereads
    the file and drains more messages instead of losing the tail.
    """
    if adapter is None:
        from .adapters import _CLAUDE_CODE as _claude_default  # type: ignore
        adapter = _claude_default
    # Adapter labels are often lossy. Only an exact match with the active
    # repository is safe enough to classify; all other transcript memory is
    # stored unresolved and cannot be recalled automatically, unless the
    # adapter declares its chats global.
    from .project_scope import namespace_for_transcript_label
    legacy_project = adapter.project_label(fp)
    namespace = namespace_for_transcript_label(legacy_project)
    memory_scope = "project" if namespace.project_id else getattr(
        adapter, "unscoped_dialog_scope", "unresolved")
    # Preserve adapter sentinels used by loop filters and old readers, but
    # never persist a path-derived label for an ordinary repository.
    stored_project = (
        legacy_project
        if legacy_project in {"subagents", "antigravity"}
        else namespace.project_id
    )
    try:
        mtime_f, size = _transcript_stat(adapter, fp)
    except OSError:
        return 0
    mtime = int(mtime_f)
    state_key = _ingest_state_key(adapter, fp)
    state = conn.execute(
        "SELECT last_size, last_mtime FROM ingest_state WHERE file_path=?",
        (state_key,)
    ).fetchone()
    last_mtime = state["last_mtime"] if state else 0
    last_size = state["last_size"] if state else 0
    if mtime <= last_mtime and size <= last_size:
        return 0
    # Phase 1/2: collect, scrub, and embed before the first DML statement. A
    # SELECT does not start Python sqlite3's implicit write transaction; this
    # keeps model inference entirely outside the single-writer critical path.
    prepared: list[dict] = []
    deny_patterns = ingest_deny_globs()
    skipped = 0
    text_candidates = 0
    hit_cap = False
    try:
        for nm in adapter.iter_messages(fp):
            if text_candidates >= max_msgs:
                hit_cap = True
                break
            if not nm.uuid:
                continue
            # This must precede every database lookup, scrub, embedding, and
            # skill scan: excluded transcript content never enters a durable
            # store or any downstream learning-loop input.
            if _origin_is_denied(nm.origin_path, deny_patterns):
                skipped += 1
                continue
            if conn.execute(
                "SELECT 1 FROM dialog_messages WHERE uuid=?", (nm.uuid,)
            ).fetchone():
                continue
            # Skill scan still includes tool-only assistant turns, but the
            # resulting counter writes happen in phase 3 below.
            skills = (
                _scan_message_for_skill_use(nm.raw)
                if nm.role == "assistant"
                else _slash_skill_invocations(conn, nm.content)
            )
            text = _scrub_dialog_secrets(nm.content)
            if not text or len(text) < 10:
                if skills:
                    prepared.append({
                        "message": nm,
                        "skills": skills,
                        "text": "",
                        "embedding": None,
                    })
                continue
            emb = _embed(text[:2000]) if SEMANTIC_AVAILABLE else None
            prepared.append({
                "message": nm,
                "skills": skills,
                "text": text,
                "embedding": emb,
            })
            text_candidates += 1
    except OSError:
        # Preserve the cursor so the next pass rereads the file, while still
        # committing any complete messages prepared before the read failed.
        hit_cap = True
    spawned_sessions = _spawned_child_sessions(conn, prepared)

    # Phase 3: only short SQLite mutations remain.
    added = 0
    for item in prepared:
        nm = item["message"]
        text = item["text"]
        emb = item["embedding"]
        inserted = False
        if text:
            cur = conn.execute(
                "INSERT INTO dialog_messages (uuid, source, project, session_id, "
                "role, content, model, created_at, embedding, embed_backend, "
                "project_id, memory_scope) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(uuid) DO NOTHING",
                (nm.uuid, adapter.name, stored_project,
                 nm.session_id, nm.role, text,
                 nm.model, nm.created_at, emb, embed_tag(emb),
                 namespace.project_id, memory_scope)
            )
            inserted = cur.rowcount > 0
            if inserted and emb is not None:
                try:
                    from .embeddings import _vec_upsert_dialog
                    _vec_upsert_dialog(conn, nm.uuid, emb)
                except Exception:
                    pass
            if inserted:
                # Transcript content is observed input, never a trusted policy
                # assertion.  Stamp its adapter/session identity at ingest so
                # later summaries must carry this original low authority.
                from .authority import record_root
                record_root(
                    conn, "dialog", nm.uuid, authority="observed",
                    principal=nm.session_id or nm.uuid,
                    channel=f"adapter:{adapter.name}:{nm.role}",
                )
                added += 1
        # For text messages, only the process that won INSERT owns passive
        # skill accounting. Tool-only turns have no dialog row, so their
        # timestamp guard inside _record_skill_use provides idempotency.
        if inserted or not text:
            for skill_name in item["skills"]:
                _record_skill_use(
                    conn, skill_name, nm.created_at, nm.session_id, adapter.name,
                    spawned_child=spawned_sessions[nm.session_id or ""],
                )
    _record_cli_skill_signals(conn, adapter, fp)
    next_size = last_size if hit_cap else size
    next_mtime = last_mtime if hit_cap else mtime
    conn.execute(
        "INSERT INTO ingest_state (file_path, last_size, last_mtime, ingested_at, msg_count) "
        "VALUES (?,?,?,?,?) "
        "ON CONFLICT(file_path) DO UPDATE SET "
        "  last_size=excluded.last_size, last_mtime=excluded.last_mtime, "
        "  ingested_at=excluded.ingested_at, msg_count=ingest_state.msg_count+excluded.msg_count",
        (state_key, next_size, next_mtime, int(time.time()), added)
    )
    if skipped_counter is not None:
        skipped_counter[0] += skipped
    return added


def _ingest_all(conn: sqlite3.Connection, max_msgs: int = 1_000_000) -> tuple[int, int]:
    """Iterate every installed CLI adapter, incrementally ingest each
    transcript file. Returns (new_msgs, files_seen) across ALL adapters.

    `max_msgs` bounds each adapter separately. A shared budget went to the
    first adapter with a backlog (Claude Code always has one), so the history
    of a CLI that gained a parser later was never reached by the startup
    catch-up, and live ingest only looks at recently modified files.

    Writes nothing and returns (0, 0) until the local-ingest journal is
    installed: a dialog row stored without a journal entry would never be
    seen by the learning loops. `ingest_state` stays untouched, so the same
    files are read again by the next pass."""
    from . import local_ingest
    from .adapters import installed_adapters
    if not local_ingest.ensure(conn, wait_s=_JOURNAL_WAIT_S):
        return (0, 0)
    total = 0
    skipped = [0]
    files_seen = 0
    for adapter in installed_adapters():
        files = adapter.transcript_files()
        files_seen += len(files)
        files = sorted(
            files,
            key=lambda p: _transcript_mtime(adapter, p),
            reverse=True,
        )
        adapter_added = 0
        for fp in files:
            if adapter_added >= max_msgs:
                break
            added = _ingest_file(
                conn, fp, max_msgs - adapter_added, adapter=adapter,
                skipped_counter=skipped,
            )
            adapter_added += added
            total += added
            # Bound lock duration to one transcript file. Embedding for that
            # file already completed before its first DML statement.
            if conn.in_transaction:
                conn.commit()
    _normalize_codex_spawned_session_ids(conn)
    conn.commit()
    _record_ingest_pass(
        conn, mode="all", new_msgs=total, files_seen=files_seen,
        skipped_msgs=skipped[0],
    )
    return (total, files_seen)


def _ingest_recent_only(conn: sqlite3.Connection,
                        max_msgs: int = 200,
                        max_age_s: int = 600) -> tuple[int, int]:
    """Live-mode ingest: only transcript files modified within `max_age_s`,
    across ALL installed CLI adapters.

    Commits after EACH file so the background tick doesn't hold a long
    write lock — multi-writer contention (parent + children + ingester)
    deadlocks fast otherwise.

    Writes nothing and returns (0, 0) until the local-ingest journal is
    installed (see `_ingest_all`)."""
    from . import local_ingest
    from .adapters import installed_adapters
    if not local_ingest.ensure(conn):
        return (0, 0)
    cutoff = time.time() - max_age_s
    fresh: list[tuple[float, Path, object]] = []
    for adapter in installed_adapters():
        for p in adapter.transcript_files():
            try:
                m = _transcript_stat(adapter, p)[0]
            except OSError:
                continue
            if m > cutoff or _awaits_first_read(conn, adapter, p):
                fresh.append((m, p, adapter))
    fresh.sort(key=lambda x: x[0], reverse=True)
    total = 0
    skipped = [0]
    for _, fp, adapter in fresh:
        if total >= max_msgs:
            break
        added = _ingest_file(
            conn, fp, max_msgs - total, adapter=adapter,
            skipped_counter=skipped,
        )
        total += added
        if conn.in_transaction:
            try:
                conn.commit()
            except sqlite3.OperationalError:
                conn.rollback()
                raise
    normalized = _normalize_codex_spawned_session_ids(conn)
    if normalized:
        try:
            conn.commit()
        except sqlite3.OperationalError:
            conn.rollback()
            raise
    _record_ingest_pass(
        conn, mode="recent", new_msgs=total, files_seen=len(fresh),
        skipped_msgs=skipped[0],
    )
    return (total, len(fresh))


def _backfill_skill_usage_from_jsonls(conn: sqlite3.Connection) -> int:
    """One-shot historical scan across every installed adapter. Finds
    assistant messages with tool_use(name='Skill') blocks and bumps
    skill_usage counters. Idempotent — the UPDATE guard on last_used_at
    prevents double-counting.

    Skill-tool semantics are Claude-specific in practice (other CLIs
    don't emit `tool_use name='Skill'` blocks), but the scanner is
    defensive and silently returns [] on unmatched payload shapes —
    so iterating all adapters is safe.

    Returns the number of (skill_name, message) pairs processed.
    """
    from .adapters import installed_adapters
    processed = 0
    for adapter in installed_adapters():
        for fp in adapter.transcript_files():
            try:
                for nm in adapter.iter_messages(fp):
                    if nm.role != "assistant":
                        continue
                    skills = _scan_message_for_skill_use(nm.raw)
                    if not skills:
                        continue
                    for skill_name in skills:
                        _record_skill_use(
                            conn, skill_name, nm.created_at, nm.session_id
                        )
                        processed += 1
            except OSError:
                continue
    try:
        conn.commit()
    except sqlite3.OperationalError:
        pass
    return processed


def _backfill_note_embeddings(conn: sqlite3.Connection, max_n: int = 20) -> int:
    """Embed up to `max_n` notes with no effective stored vector.

    Light spawned children (NO_EMBEDDINGS=1) write notes with embedding=NULL
    because they don't carry the model. A parent process with embeddings
    available catches them up here so semantic search isn't permanently
    blind to those notes. No-op when this process doesn't have embeddings.
    Returns the number of rows updated.
    """
    from .config import SEMANTIC_AVAILABLE
    if not SEMANTIC_AVAILABLE:
        return 0
    from .embeddings import _note_embedding_parts
    join, effective_embedding = _note_embedding_parts(conn, "n")
    try:
        rows = conn.execute(
            f"SELECT n.id, n.content FROM notes n {join} "
            f"WHERE {effective_embedding} IS NULL "
            "ORDER BY n.id DESC LIMIT ?",
            (max_n,),
        ).fetchall()
    except sqlite3.OperationalError:
        return 0
    if not rows:
        return 0
    from .embeddings import encode_many, _vec_upsert_note, embed_tag
    try:
        vectors = encode_many([r["content"] for r in rows])
    except Exception:
        return 0
    if vectors is None:
        return 0
    updated = 0
    # All inference above completed before the first UPDATE below.
    for idx, r in enumerate(rows):
        emb = vectors[idx].astype("float32").tobytes()
        try:
            conn.execute(
                "UPDATE notes SET embedding=?, embed_backend=? WHERE id=?",
                (emb, embed_tag(emb), r["id"]),
            )
            _vec_upsert_note(conn, r["id"], emb)
            updated += 1
        except sqlite3.OperationalError:
            continue
    if updated:
        try:
            conn.commit()
        except sqlite3.OperationalError:
            pass
    return updated


# Replicated embedding-bearing tables: (table, text col, pk col, vec kind,
# truncate). Embeddings/embed_backend are never shipped over sync, so rows that
# arrive from a peer have no effective local vector and must be re-embedded.
_SYNC_EMBED_TABLES = (
    ("notes", "content", "id", "note", None),
    ("dialog_messages", "content", "uuid", "dialog", 2000),
    ("concepts", "description", "id", None, None),
)


def _source_text_current(conn: sqlite3.Connection, kind: str,
                         memory_id, text: str) -> bool:
    """True while the contextual source of a memory still equals ``text``."""
    expr = "substr(content,1,2000)" if kind == "dialog" else "content"
    return conn.execute(
        f"SELECT 1 FROM {kind}_retrieval_sources WHERE memory_id=? AND {expr}=?",
        (str(memory_id), text),
    ).fetchone() is not None


def _backfill_sync_embeddings(
    conn: sqlite3.Connection,
    batch: int = 100,
    max_rows: int | None = None,
    tables: tuple[str, ...] | None = None,
) -> int:
    """Embed replicated rows queued for a local vector.

    The wire payload omits `embedding`/`embed_backend` (they are local derived
    state), so new synced notes/dialog_messages/concepts are invisible to
    semantic search until embedded here. The queue is exactly the rows whose
    `embed_backend` is NULL: that predicate is served by a partial index, so an
    empty queue costs nothing however large the table is. A tagged row that
    lost its vector is put back on the queue by the bounded recovery scan in
    `vector_maintenance`, not searched for here. MUST run under
    `applying_guard` (rebuild_derived does) so the embedding UPDATEs are not
    captured as fresh sync writes. Returns the total embedded. No-op without
    embeddings.

    Inference runs with no write transaction open, and each batch is committed
    before the next one is encoded. A vector is stored only while the row still
    holds the text it was computed from; otherwise the row stays queued.

    `max_rows` caps the work per call so a request-path caller (e.g. /sync/push)
    stays bounded and can't time out on a large initial corpus; missing vectors
    are valid eventual state, so the centralized daemon finishes the remainder
    in later bounded ticks. `None` = process everything (background use).
    `tables` restricts the pass to some of the replicated tables.
    """
    from .config import SEMANTIC_AVAILABLE
    if not SEMANTIC_AVAILABLE:
        return 0
    from .embeddings import (
        encode_many, embedding_fingerprint,
        _vec_upsert_note, _vec_upsert_dialog,
    )
    active = embedding_fingerprint(contextual=False)
    total = 0
    for table, text_col, pk_col, vec_kind, trunc in _SYNC_EMBED_TABLES:
        if tables is not None and table not in tables:
            continue
        while max_rows is None or total < max_rows:
            lim = batch if max_rows is None else min(batch, max_rows - total)
            alias = "e"
            try:
                rows = conn.execute(
                    f"SELECT {alias}.{pk_col} AS k, {alias}.{text_col} AS t "
                    f"FROM {table} {alias} "
                    f"WHERE {alias}.embed_backend IS NULL "
                    f"AND {alias}.{text_col} IS NOT NULL "
                    f"LIMIT ?",
                    (lim,),
                ).fetchall()
            except sqlite3.OperationalError:
                break
            if not rows:
                break
            texts = [(r["t"][:trunc] if trunc else r["t"]) for r in rows]
            raw_texts = texts
            if vec_kind:
                from .memory_compat import source_text
                texts = [
                    source_text(vec_kind, conn.execute(
                        f"SELECT content FROM {vec_kind}_retrieval_sources WHERE memory_id=?",
                        (str(r["k"]),),
                    ).fetchone()[0]) for r in rows
                ]
            try:
                vectors = encode_many(raw_texts + texts if vec_kind else texts)
            except Exception:
                break
            if vectors is None:
                break
            n = 0
            for i, r in enumerate(rows):
                emb = vectors[i].astype("float32").tobytes()
                try:
                    cur = conn.execute(
                        f"UPDATE {table} SET embedding=?, embed_backend=? "
                        f"WHERE {pk_col}=? AND embed_backend IS NULL "
                        f"AND {text_col}=?",
                        (emb, active, r["k"], r["t"]),
                    )
                    if cur.rowcount != 1:
                        # The text changed (or the row was embedded/deleted)
                        # while it was being encoded: keep it queued.
                        continue
                    if vec_kind == "note":
                        _vec_upsert_note(conn, r["k"], emb)
                    elif vec_kind == "dialog":
                        _vec_upsert_dialog(conn, r["k"], emb)
                    if vec_kind and _source_text_current(
                        conn, vec_kind, r["k"], texts[i]
                    ):
                        from .memory_compat import stage_vectors
                        contextual_blob = vectors[len(rows) + i].astype("float32").tobytes()
                        stage_vectors(conn, embedding_fingerprint(), vec_kind, [(r["k"], texts[i])], [contextual_blob])
                    n += 1
                except sqlite3.OperationalError:
                    continue
            total += n
            # Release the writer before the next batch is encoded.
            try:
                conn.commit()
            except sqlite3.OperationalError:
                pass
            if n == 0 or len(rows) < lim:
                break  # no progress (avoid a hot loop) or last partial batch
        if max_rows is not None and total >= max_rows:
            break
    return total


def _backfill_background_embeddings(
    conn: sqlite3.Connection,
    max_rows: int = 200,
) -> int:
    """Run one bounded background embedding pass without creating sync writes.

    On a migrated DB every embedding-bearing table is replicated, and an
    ordinary ``UPDATE notes SET embedding=...`` fires the sync capture trigger.
    Treating that derived-only update as a new LWW write can overwrite a
    concurrent content edit from another replica.  Use the connection-local
    applying guard for the whole migrated backfill so origin/HLC/oplog stay
    unchanged.  Before migration, keep the legacy light-child note backfill.
    """
    from .sync.capture import applying_guard, is_migrated
    from .retrieval_text import contextual
    from .embeddings import embedding_fingerprint
    from .memory_compat import active_generation

    active = active_generation(conn, embedding_fingerprint(), ensure=False)
    if contextual(active):
        total = _backfill_contextual_embeddings(conn, active, max_rows)
        # Concepts keep their vector in the base row and have no retrieval
        # document, so the contextual pass above never reaches them.
        if total < max_rows and is_migrated(conn):
            with applying_guard(conn):
                total += _backfill_sync_embeddings(
                    conn, max_rows=max_rows - total, tables=("concepts",)
                )
        return total

    if is_migrated(conn):
        with applying_guard(conn):
            return _backfill_sync_embeddings(conn, max_rows=max_rows)
    return _backfill_note_embeddings(conn, max_n=min(20, max(0, max_rows)))


def _backfill_contextual_embeddings(conn, generation: str, max_rows: int) -> int:
    from .embeddings import encode_many
    from .memory_compat import source_text, stage_vectors
    from .config import SEMANTIC_AVAILABLE
    if not SEMANTIC_AVAILABLE or max_rows <= 0:
        return 0
    total = 0
    for kind in ("note", "dialog"):
        rows = conn.execute(
            "SELECT memory_id,embedding_text FROM retrieval_documents "
            "WHERE dirty=1 AND memory_kind=? ORDER BY rowid LIMIT ?",
            (kind, max_rows - total),
        ).fetchall()
        if not rows:
            continue
        batch = [(r[0], source_text(kind, r[1])) for r in rows]
        vectors = encode_many([text for _, text in batch])
        if vectors is None:
            return total
        blobs = [vector.astype("float32").tobytes() for vector in vectors]
        # Inference ran with no write transaction open. Take the writer, then
        # keep only documents that still hold the text that was encoded; the
        # rest stay dirty for a later pass.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        expr = "substr(embedding_text,1,2000)" if kind == "dialog" else "embedding_text"
        current = [
            (pair, blob) for pair, blob in zip(batch, blobs)
            if conn.execute(
                "SELECT 1 FROM retrieval_documents WHERE memory_kind=? "
                f"AND memory_id=? AND {expr}=?", (kind, pair[0], pair[1]),
            ).fetchone() is not None
        ]
        total += stage_vectors(
            conn, generation, kind,
            [pair for pair, _ in current], [blob for _, blob in current],
        )
        conn.commit()
        if total >= max_rows:
            return total
    return total


# Base tables whose BLOB vectors are mirrored into vec0: (table, key column).
_VEC_MOVE_TABLES = (("notes", "id"), ("dialog_messages", "uuid"))


def _vec_move_pass(
    conn: sqlite3.Connection,
    batch: int,
    after: dict[str, object],
    tables: set[str] | None = None,
) -> tuple[dict[str, int], dict[str, int], dict[str, object]]:
    """Mirror one bounded slice of base-table BLOBs into vec0.

    Walks the rows that still hold a BLOB in key order, starting after
    ``after[table]``, and examines at most ``batch`` of them per table. Returns
    ``(written, scanned, next_after)``. ``written`` counts only vectors vec0
    accepted; a BLOB it rejects (wrong dimension) is stepped over instead of
    being selected again, so it cannot hide the valid rows behind it. A table
    absent from ``next_after`` was walked to its end. ``tables`` restricts the
    pass to some of the mirrored tables.
    """
    from .embeddings import _vec_upsert_note, _vec_upsert_dialog, _notes_mapped
    written = {table: 0 for table, _ in _VEC_MOVE_TABLES}
    scanned = {table: 0 for table, _ in _VEC_MOVE_TABLES}
    next_after: dict[str, object] = {}
    for table, key in _VEC_MOVE_TABLES:
        if tables is not None and table not in tables:
            continue
        if table == "notes":
            # Post-migration the presence check goes through notes_vec_map
            # (notes_vec is keyed by rowid, not the note's TEXT id);
            # pre-migration it is direct.
            if _notes_mapped(conn):
                present = (
                    "SELECT 1 FROM notes_vec_map m JOIN notes_vec v "
                    "ON v.rowid=m.rowid WHERE m.gid=e.id"
                )
            else:
                present = "SELECT 1 FROM notes_vec v WHERE v.id=e.id"
            upsert = _vec_upsert_note
        else:
            # dialog_vec is keyed by rowid, not uuid, hence the map.
            present = (
                "SELECT 1 FROM dialog_vec_map m JOIN dialog_vec v "
                "ON v.rowid=m.rowid WHERE m.uuid=e.uuid"
            )
            upsert = _vec_upsert_dialog
        start = after.get(table)
        try:
            rows = conn.execute(
                f"SELECT e.{key} AS k, e.embedding AS emb, "
                f"EXISTS({present}) AS has_vec FROM {table} e "
                f"WHERE e.embedding IS NOT NULL "
                + (f"AND e.{key} > ? " if start is not None else "")
                + f"ORDER BY e.{key} LIMIT ?",
                ((start, batch) if start is not None else (batch,)),
            ).fetchall()
        except sqlite3.OperationalError:
            continue
        for r in rows:
            if not r["has_vec"] and upsert(conn, r["k"], r["emb"]):
                written[table] += 1
        scanned[table] = len(rows)
        if len(rows) >= batch:
            next_after[table] = rows[-1]["k"]
    if any(written.values()):
        try:
            conn.commit()
        except sqlite3.OperationalError:
            pass
    return written, scanned, next_after


def _backfill_vec_tables(conn: sqlite3.Connection, batch: int = 500) -> tuple[int, int]:
    """Move legacy base-table embedding BLOBs into notes_vec / dialog_vec.

    A successful vec0 write clears the redundant BLOB. Idempotent —
    `INSERT OR REPLACE` won't duplicate. Examines the first ``batch`` BLOB rows
    of each table and returns (notes_written, dialog_written), counting only
    vectors vec0 accepted. A zero therefore means "nothing written in this
    slice", not "nothing left": callers that must reach every row walk the
    tables with `_vec_move_all` (unbounded) or `vector_maintenance.run_tick`
    (bounded, resumable).
    """
    from .config import SEMANTIC_AVAILABLE
    from .db import vec_available
    if not SEMANTIC_AVAILABLE or not vec_available():
        return (0, 0)
    written, _scanned, _next = _vec_move_pass(conn, batch, {})
    return (written["notes"], written["dialog_messages"])


def _vec_move_all(conn: sqlite3.Connection, batch: int = 500) -> tuple[int, int]:
    """Walk every BLOB row once, mirroring what vec0 accepts.

    Ends when both tables were walked to their end, never because one slice
    happened to write nothing. Returns (written, rejected): ``rejected`` is the
    number of BLOB rows vec0 does not hold after the walk.
    """
    from .config import SEMANTIC_AVAILABLE
    from .db import vec_available
    if not SEMANTIC_AVAILABLE or not vec_available():
        return (0, 0)
    after: dict[str, object] = {}
    pending = {table for table, _ in _VEC_MOVE_TABLES}
    total_written = 0
    while pending:
        written, _scanned, next_after = _vec_move_pass(
            conn, batch, after, tables=pending
        )
        for table in list(pending):
            total_written += written[table]
            if table in next_after:
                after[table] = next_after[table]
            else:
                pending.discard(table)
    return total_written, _count_unmirrored_blobs(conn)


def _count_unmirrored_blobs(conn: sqlite3.Connection) -> int:
    """BLOB rows that vec0 does not hold (it rejected them)."""
    from .embeddings import _notes_mapped
    total = 0
    queries = (
        (
            "SELECT COUNT(*) FROM notes e WHERE e.embedding IS NOT NULL AND NOT EXISTS("
            + (
                "SELECT 1 FROM notes_vec_map m JOIN notes_vec v ON v.rowid=m.rowid "
                "WHERE m.gid=e.id" if _notes_mapped(conn)
                else "SELECT 1 FROM notes_vec v WHERE v.id=e.id"
            ) + ")"
        ),
        "SELECT COUNT(*) FROM dialog_messages e WHERE e.embedding IS NOT NULL "
        "AND NOT EXISTS(SELECT 1 FROM dialog_vec_map m JOIN dialog_vec v "
        "ON v.rowid=m.rowid WHERE m.uuid=e.uuid)",
    )
    for sql in queries:
        try:
            total += int(conn.execute(sql).fetchone()[0])
        except sqlite3.OperationalError:
            pass
    return total


def _start_background_ingester() -> None:
    """Start a daemon thread that incrementally ingests recently-modified jsonl
    files. Idempotent: subsequent calls are no-ops. Daemon=True so it dies with
    the process; no shutdown handshake needed."""
    global _ingest_thread
    if _ingest_thread is not None and _ingest_thread.is_alive():
        return
    if INGEST_INTERVAL_S <= 0:
        return  # disabled via env
    if not BACKGROUND_DAEMONS_ALLOWED:
        return

    def _loop() -> None:
        while INGEST_INTERVAL_S > 0:
            time.sleep(INGEST_INTERVAL_S)
            if INGEST_INTERVAL_S <= 0:
                return
            try:
                if not _ingest_lock.acquire(blocking=False):
                    continue  # another tick still running, skip
                try:
                    bg_conn = get_db()
                    try:
                        _ingest_recent_only(
                            bg_conn,
                            max_msgs=200,
                            max_age_s=_ingest_recent_window_s,
                        )
                        _retry_deferred_full_ingest(bg_conn)
                        # Mark settled skill uses helped or corrected from
                        # the user turns that followed them.
                        classify_pending_outcomes(bg_conn)
                        # One bounded vector-maintenance pass: embed a slice
                        # of queued rows (under applying_guard on migrated DBs,
                        # so derived embedding UPDATEs never become LWW sync
                        # writes), advance the recovery scan for lost vectors,
                        # and mirror a slice of BLOB embeddings into vec0. Each
                        # part is budgeted, so the cost of a tick does not grow
                        # with the size of the store.
                        from .vector_maintenance import run_tick
                        run_tick(bg_conn)
                    finally:
                        bg_conn.close()
                finally:
                    _ingest_lock.release()
            except Exception:
                pass  # never crash the daemon

    from .daemon_liveness import start_daemon_thread
    _ingest_thread = start_daemon_thread("thread-keeper-live-ingest", _loop)


def _run_full_ingest(conn: sqlite3.Connection) -> bool:
    """The startup catch-up body. False when the journal is not ready and
    nothing was ingested."""
    from . import local_ingest
    if not local_ingest.ensure(conn, wait_s=_JOURNAL_WAIT_S):
        return False
    _ingest_all(conn, max_msgs=INGEST_CAP_PER_CALL)
    _backfill_dialog_fts_if_empty(conn)
    backfill_cli_skill_signals(conn)
    classify_pending_outcomes(conn)
    return True


def _retry_deferred_full_ingest(conn: sqlite3.Connection) -> bool:
    """Repeat a deferred startup catch-up from the live loop. True when it ran."""
    global _full_ingest_deferred
    if not _full_ingest_deferred:
        return False
    from . import local_ingest
    from .helpers import single_flight_lock
    if not local_ingest.ensure(conn):
        import logging
        logging.getLogger(__name__).warning(
            "startup ingest still deferred after %.0fs: the local-ingest "
            "journal is not installed (database busy)",
            time.time() - _full_ingest_deferred_since,
        )
        return False
    with single_flight_lock("initial-ingest") as locked:
        if not locked:
            return False
        if not _run_full_ingest(conn):
            return False
    _full_ingest_deferred = False
    return True


def _start_initial_ingest() -> None:
    """Run the bounded startup catch-up asynchronously and single-flight.

    Under daemon-host mode only the host calls this function. In legacy mode
    each server may attempt it, but the machine-wide flock lets exactly one
    process scan/write while the rest continue serving MCP requests.
    """
    global _initial_ingest_thread
    if INGEST_CAP_PER_CALL <= 0 or not BACKGROUND_DAEMONS_ALLOWED:
        return
    if _initial_ingest_thread is not None and _initial_ingest_thread.is_alive():
        return

    def _run() -> None:
        from .helpers import single_flight_lock
        with single_flight_lock("initial-ingest") as locked:
            if not locked:
                return
            conn = get_db()
            try:
                if not _run_full_ingest(conn):
                    global _full_ingest_deferred, _full_ingest_deferred_since
                    _full_ingest_deferred = True
                    _full_ingest_deferred_since = time.time()
                    import logging
                    logging.getLogger(__name__).warning(
                        "startup ingest deferred: the local-ingest journal "
                        "is not installed yet (database busy); the live "
                        "ingest loop will repeat it"
                    )
            finally:
                conn.close()

    _initial_ingest_thread = threading.Thread(
        target=_run,
        name="thread-keeper-initial-ingest",
        daemon=True,
    )
    _initial_ingest_thread.start()
