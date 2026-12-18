"""Auto-extraction MCP tools.

Extracted from server.py. Heuristic candidates for note/concept/distill/
verbatim from recent dialog_messages. Each candidate lands status='pending';
session reviews in batch via review_candidates() then accept/reject.
"""

import sqlite3
import time
import re as _re_extract

from .._mcp import read_tool, write_tool
from ..db import get_db
from ..config import SEMANTIC_AVAILABLE
from ..helpers import fmt_age, q, gen_concept_id, gen_distill_id
from .. import identity
from ..identity import _ensure_session, _detect_self_cid, _emit
from ..embeddings import _embed, embed_tag, _dialog_embedding_parts
from ..project_scope import learning_input_where, resolve_write_scope, same_scope_where
from ..memory_compat import memory_provenance


# Locale-aware heuristic matchers — patterns live in i18n.py so this
# module stays English-only. Locale-independent patterns (header,
# bullet list) stay inline.
from ..i18n import (
    WANT_RE as _WANT_RE,
    INSIGHT_MARKERS_RE as _INSIGHT_MARKERS_RE,
    EXAMPLE_RE as _EXAMPLE_RE,
    FRAME_RE as _FRAME_RE,
)
_HEADER_RE = _re_extract.compile(r"^##+\s", _re_extract.MULTILINE)
_BULLET_RE = _re_extract.compile(
    r"^\s*(?:[-*•]|\d+[.)])\s", _re_extract.MULTILINE
)


# Message-level noise filter (complements session-level
# _INTERNAL_PROMPT_PREFIXES). These prefixes appear in INDIVIDUAL
# messages of otherwise-valid sessions — context-compaction summaries
# from Anthropic CLI, subagent task prompts, SKILL.md injections, and
# `[Request interrupted by user for tool use]` service markers. None
# of them are user-intent signals; all of them were polluting extract
# candidates in the first calibration pass (2026-05-16 audit, 13
# candidates → ~25% precision; ~half of misses were these patterns).
_NOISE_CONTENT_PREFIXES: tuple[str, ...] = (
    "This session is being continued from a previous conversation",
    "Base directory for this skill:",
    "In the repo at /",
    "[Request interrupted by user",
    # Generic subagent/spawn role prompts. Subagents and `claude -p`
    # children commonly open with one of these. They're never user-
    # intent signals — they're task framing injected by the parent.
    "You are the ",
    "You are a ",
    "You are an ",
    "Research task",
    "Design task",
    "Context:",
)


# Verbatim-specific minimum length. The global 30-char floor is too
# permissive for "I want X"-style user_want matches — short fragments
# like "[Request interrupted by user for tool use]" (39 chars) and
# CLI metadata strings sneak through. 50 chars is the empirical
# threshold below which user_want matches are almost always noise.
_VERBATIM_MIN_LEN = 50


def _is_log_content(text: str) -> bool:
    """Heuristic: high density of pass/fail/checkmark glyphs → this is
    a test runner / CI log output, not natural-language signal.

    Returns True if marker count ≥ 3 in the first 2KB of content. Logs
    from Detox / Maestro / mocha / pytest etc. trigger user_want false
    matches on lines like "✓ runFixture:registerUser → $ahmed (2.0s)"
    and entire blocks dump into a single dialog_message turn.
    """
    if len(text) < 100:
        return False
    sample = text[:2000]
    markers = ("✓", "✗", "[OK]", "[FAIL]", "PASS", "FAIL", "skipped",
               "runFixture:")
    return sum(sample.count(m) for m in markers) >= 3


def _candidate_exists(conn, source_uuid, content, project_id, memory_scope):
    """True if this source message or identical content was already
    enqueued — in ANY state, INCLUDING 'rejected'.

    Rejected MUST count. The extract daemon re-scans overlapping time
    windows, so a rejected candidate left out of the dedup gets
    re-harvested on the very next pass: the same heuristic trips the same
    noise and the reviewer re-rejects it, forever. (Confirmed in prod:
    #158 was a byte-identical re-harvest of #157 ~19m after rejection.)

    Content match uses a 500-char prefix on BOTH sides. `_enqueue` stores
    up to 2000-4000 chars, so the old `content = content[:500]` compared a
    full stored value against a 500-char key and never matched for any
    candidate longer than 500 chars — the content fallback was dead, and
    only source_uuid (which the rejected-status gap then bypassed) kept
    anything out.
    """
    if source_uuid:
        if conn.execute(
            "SELECT 1 FROM extract_candidates WHERE source_uuid=? "
            "AND project_id IS ? AND memory_scope=? LIMIT 1",
            (source_uuid, project_id, memory_scope),
        ).fetchone():
            return True
    return bool(
        conn.execute(
            "SELECT 1 FROM extract_candidates "
            "WHERE substr(content, 1, 500) = ? AND project_id IS ? "
            "AND memory_scope=? LIMIT 1",
            (content[:500], project_id, memory_scope),
        ).fetchone()
    )


def _enqueue(conn, kind, source_uuid, source_cid, content, rationale,
             project_id=None, memory_scope=""):
    if not memory_scope:
        memory_scope, project_id = resolve_write_scope()
    if _candidate_exists(conn, source_uuid, content, project_id, memory_scope):
        return None
    cur = conn.execute(
        "INSERT INTO extract_candidates (kind, source_uuid, source_cid, "
        "content, rationale, status, created_at, project_id, memory_scope) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (kind, source_uuid, source_cid, content, rationale,
         "pending", int(time.time()), project_id, memory_scope),
    )
    return cur.lastrowid


def _fetch_extract_rows(
    conn,
    where_sql: str,
    where_params: tuple,
    order_sql: str,
    max_messages: int,
    *,
    local_only: bool = False,
):
    """Fetch heuristic-eligible dialog rows for one extract scan.

    Shared by the wall-clock (created_at) MCP path and the daemon path — only
    the source, predicate and ordering differ. `local_only` walks the
    local-ingest journal (`li.seq` is selectable and orderable), so rows a
    peer replicated here are never read; the manual path reads every row."""
    # Exclude autonomous review/audit lineage before applying heuristics.
    from ..harvest import harvest_exclusion_cte
    from .. import local_ingest

    exclusion_cte, exclusion_params = harvest_exclusion_cte(local_only=local_only)
    source = "dialog_messages d"
    seq_sql = "0"
    if local_only:
        source = f"{local_ingest.JOURNAL} li CROSS JOIN dialog_messages d ON d.uuid = li.uuid"
        seq_sql = "li.seq"
    # Message-level filter — drop individual noise messages (compaction
    # summaries, SKILL injections, subagent prompts) inside otherwise
    # valid sessions. SQL LIKE with '%' suffix on user-controlled prefix
    # is safe: each pattern is a literal in source code, not user input.
    msg_noise_clauses = " AND ".join(
        ["d.content NOT LIKE ?"] * len(_NOISE_CONTENT_PREFIXES)
    )
    msg_noise_params = [p + "%" for p in _NOISE_CONTENT_PREFIXES]
    dialog_join, dialog_embedding = _dialog_embedding_parts(conn, "d")
    dialog_scope, dialog_scope_params = learning_input_where("d")
    return conn.execute(
        exclusion_cte +
        f"SELECT d.rowid AS rowid, {seq_sql} AS seq, d.uuid, d.role, d.content, "
        "       d.session_id, d.created_at, d.project_id, d.memory_scope, "
        f"       {dialog_embedding} AS embedding "
        f"FROM {source} {dialog_join} WHERE {where_sql} "
        "AND coalesce(d.project, '') != 'subagents' "
        "AND d.role IN ('user','assistant') "
        "AND d.content NOT LIKE '[tool_result]%' AND d.content NOT LIKE '[Image%' "
        f"AND {dialog_scope} "
        f"AND {msg_noise_clauses} "
        "AND length(d.content) >= 30 "
        "AND d.session_id NOT IN ("
        "  SELECT session_id FROM harvest_excluded_sessions"
        ") "
        f"ORDER BY {order_sql} LIMIT ?",
        (*exclusion_params, *where_params, *dialog_scope_params, *msg_noise_params,
         max(10, int(max_messages))),
    ).fetchall()


def _extract_recent_from_cutoff(
    cutoff: int,
    *,
    window_min: int = 60,
    max_messages: int = 500,
) -> str:
    """Wall-clock extract scan (manual MCP path).

    H1 user_want         → verbatim (normative phrasing)
    H2 long_insight      → distill (assistant ≥500ch + ## headers + conclusion marker)
    H3 example_regularity→ concept (bullets≥3 OR example-marker≥2 + abstract frame)
    H4 paraphrase_repeat → note (≥3 msgs cosine ≥0.80 within same session)"""
    conn = get_db()
    _ensure_session(conn)
    window_min = max(1, int(window_min))
    rows = _fetch_extract_rows(
        conn, "d.created_at >= ?", (int(cutoff),), "d.created_at ASC",
        max_messages,
    )
    if not rows:
        return f"no_dialog window={window_min}m"
    return _apply_extract_heuristics(conn, rows, window_min)


def _extract_from_seq(
    conn,
    floor_seq: int,
    *,
    window_min: int = 60,
    max_messages: int = 500,
) -> tuple[str, int]:
    """Journal-order extract scan for the daemon position.

    Scans locally ingested dialog journaled after `floor_seq`, so a
    late-ingested old message is harvested exactly once and a peer's
    replicated rows are never read. Returns (status, high_water_seq); a
    capped batch drains on the next pass — unfetched rows all sit above the
    returned mark.

    Runs on the caller's connection inside the caller's transaction and never
    commits: the daemon pass commits the candidates and the position together.
    The session must be initialised before that transaction starts."""
    window_min = max(1, int(window_min))
    rows = _fetch_extract_rows(
        conn, "li.seq > ?", (int(floor_seq),), "li.seq ASC", max_messages,
        local_only=True,
    )
    if not rows:
        return (f"no_dialog window={window_min}m", int(floor_seq))
    high_water = max(int(r["seq"]) for r in rows)
    return (
        _apply_extract_heuristics(conn, rows, window_min, commit=False),
        high_water,
    )


def _apply_extract_heuristics(
    conn, rows, window_min: int, *, commit: bool = True,
) -> str:
    """Run H1-H4 over fetched rows, enqueue candidates, emit telemetry.

    `commit=False` leaves the transaction to the caller (the daemon pass)."""
    counts = {"verbatim": 0, "distill": 0, "concept": 0, "note": 0}
    skipped = 0
    for r in rows:
        uuid, cid, content, role = (
            r["uuid"], r["session_id"], r["content"], r["role"]
        )
        # Test-runner / CI log dumps trigger user_want false matches on
        # log labels like "Earnings Withdrawal → ✓ runFixture:…"
        if _is_log_content(content):
            skipped += 1
            continue
        if (role == "user" and _WANT_RE.search(content)
                and len(content) >= _VERBATIM_MIN_LEN):
            res = _enqueue(conn, "verbatim", uuid, cid, content[:2000],
                           "H1 user_want pattern", r["project_id"], r["memory_scope"])
            if res:
                counts["verbatim"] += 1
            else:
                skipped += 1
        if role == "assistant":
            if (len(content) >= 500 and _HEADER_RE.search(content)
                    and _INSIGHT_MARKERS_RE.search(content)):
                res = _enqueue(conn, "distill", uuid, cid, content[:4000],
                               "H2 long_insight (headers + conclusion marker)",
                               r["project_id"], r["memory_scope"])
                if res:
                    counts["distill"] += 1
                else:
                    skipped += 1
            bullets = len(_BULLET_RE.findall(content))
            examples = len(_EXAMPLE_RE.findall(content))
            if (bullets >= 3 or examples >= 2) and _FRAME_RE.search(content):
                res = _enqueue(
                    conn, "concept", uuid, cid, content[:3000],
                    f"H3 example_regularity (bullets={bullets}, examples={examples})",
                    r["project_id"], r["memory_scope"],
                )
                if res:
                    counts["concept"] += 1
                else:
                    skipped += 1
    if SEMANTIC_AVAILABLE:
        try:
            import numpy as _np  # type: ignore
        except ImportError:
            _np = None
        if _np is not None:
            with_emb = [r for r in rows if r["embedding"]]
            by_sess: dict = {}
            for r in with_emb:
                by_sess.setdefault(r["session_id"] or "", []).append(r)
            for sid, msgs in by_sess.items():
                if len(msgs) < 3:
                    continue
                embs = _np.stack([
                    _np.frombuffer(m["embedding"], dtype="float32") for m in msgs
                ])
                sim = embs @ embs.T
                clustered = [False] * len(msgs)
                for i in range(len(msgs)):
                    if clustered[i]:
                        continue
                    members = [i]
                    for j in range(i + 1, len(msgs)):
                        if not clustered[j] and sim[i, j] >= 0.80:
                            members.append(j)
                    if len(members) >= 3:
                        for k in members:
                            clustered[k] = True
                        sub = sim[_np.ix_(members, members)]
                        rep_idx = members[int(_np.argmax(sub.mean(axis=1)))]
                        rep = msgs[rep_idx]
                        member_uuids = sorted(msgs[k]["uuid"] for k in members)
                        cluster_key = "cluster:" + ",".join(
                            u[:8] for u in member_uuids[:6]
                        )
                        # Route through _enqueue (single source of truth) so
                        # the H4 dedup counts 'rejected' too. The inline query
                        # this replaced checked only ('pending','accepted'),
                        # so a rejected cluster — keyed by a deterministic
                        # cluster_key the daemon re-derives every overlapping
                        # window — was re-harvested forever, the exact #157/#158
                        # prod loop on the one path that never got the fix.
                        res = _enqueue(
                            conn, "note", cluster_key, sid,
                            rep["content"][:2000],
                            f"H4 paraphrase_repeat n={len(members)} "
                            f"sess={sid[:8]} centroid={rep['uuid'][:8]}",
                            rep["project_id"], rep["memory_scope"],
                        )
                        if res:
                            counts["note"] += 1
                        else:
                            skipped += 1
    _emit(conn, "extract_recent",
          summary=" ".join(f"{k}={v}" for k, v in counts.items()))
    if commit:
        conn.commit()
    return (
        f"ok window={window_min}m scanned={len(rows)} "
        f"verbatim={counts['verbatim']} distill={counts['distill']} "
        f"concept={counts['concept']} note={counts['note']} "
        f"skipped_existing={skipped}"
    )


@write_tool()
def extract_recent(window_min: int = 60, max_messages: int = 500) -> str:
    """Scan recent dialog_messages and enqueue heuristic candidates."""
    window_min = max(1, int(window_min))
    cutoff = int(time.time()) - window_min * 60
    return _extract_recent_from_cutoff(
        cutoff, window_min=window_min, max_messages=max_messages,
    )


@read_tool()
def review_candidates(status: str = "pending", k: int = 20) -> str:
    """status ∈ {pending, accepted, rejected, all}. Newest first."""
    valid = ("pending", "accepted", "rejected", "all")
    if status not in valid:
        return f"ERR bad_status={status}"
    conn = get_db()
    sql = (
        "SELECT id, kind, source_uuid, source_cid, content, rationale, "
        "status, created_at FROM extract_candidates "
    )
    if status == "all":
        rows = conn.execute(
            sql + "ORDER BY created_at DESC LIMIT ?", (max(1, int(k)),)
        ).fetchall()
    else:
        rows = conn.execute(
            sql + "WHERE status=? ORDER BY created_at DESC LIMIT ?",
            (status, max(1, int(k))),
        ).fetchall()
    if not rows:
        return f"no_candidates status={status}"
    now = int(time.time())
    out = [f"candidates n={len(rows)} status={status}"]
    for r in rows:
        snip = r["content"][:240].replace("\n", " ")
        if len(r["content"]) > 240:
            snip += "…"
        out.append(
            f"  #{r['id']} {r['kind']} cid={(r['source_cid'] or '-')[:8]} "
            f"age={fmt_age(now - r['created_at'])}_ago"
        )
        out.append(f"    why={r['rationale'] or '?'}")
        out.append(f"    {q(snip)}")
    return "\n".join(out)


_VALID_TARGET_KINDS = ("note", "concept", "distill", "verbatim")


@write_tool()
def accept_candidate(id: int, target_kind: str = "",
                     thread_id: str = "") -> str:
    """Materialize candidate into its target table.
    target_kind overrides candidate's kind. thread_id optional."""
    conn = get_db()
    _ensure_session(conn)
    candidate_scope, candidate_params = learning_input_where("extract_candidates")
    r = conn.execute(
        f"SELECT * FROM extract_candidates WHERE id=? AND {candidate_scope}",
        (int(id), *candidate_params),
    ).fetchone()
    if not r:
        return f"ERR candidate_not_found={id}"
    if r["status"] != "pending":
        return f"ERR not_pending status={r['status']}"
    kind = (target_kind or r["kind"]).strip()
    if kind not in _VALID_TARGET_KINDS:
        return f"ERR bad_target_kind={kind}"
    tid = thread_id.strip() or None
    if tid and not conn.execute(
        "SELECT 1 FROM threads WHERE id=? AND project_id IS ? AND memory_scope=?",
        (tid, r["project_id"], r["memory_scope"]),
    ).fetchone():
        return f"ERR thread_not_found={tid}"
    now = int(time.time())
    content = r["content"]
    placed = ""
    if kind == "verbatim":
        cur = conn.execute(
            "INSERT INTO verbatim (speaker, content, thread_id, created_at, "
            "session_id, project_id, memory_scope) VALUES (?,?,?,?,?,?,?)",
            ("user", content, tid, now, identity._session_id,
             r["project_id"], r["memory_scope"]),
        )
        placed = f"verbatim id={cur.lastrowid}"
    elif kind == "note":
        emb = _embed(content)
        cur = conn.execute(
            "INSERT INTO notes (thread_id, content, kind, created_at, "
            "session_id, embedding, embed_backend, project_id, memory_scope) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (tid, content, "insight", now, identity._session_id, emb, embed_tag(emb),
             r["project_id"], r["memory_scope"]),
        )
        memory_provenance(
            conn, "note", cur.lastrowid, source_event_kind="extract_accept",
            source_event_id=str(id), source_thread_id=tid or "",
        )
        placed = f"note id={cur.lastrowid} thread={tid or '-'}"
    elif kind == "concept":
        # Dedup-on-write: a re-surfaced equivalent invariant corroborates the
        # existing concept (bumps last_evidence_at) rather than inserting a
        # near-duplicate row — same gate as register_concept.
        from .concepts import _find_duplicate_concept, _bump_concept_evidence
        dup = _find_duplicate_concept(
            conn, content,
            scope=same_scope_where("concepts", r["memory_scope"], r["project_id"]),
        )
        if dup:
            _bump_concept_evidence(conn, dup, "low", r["rationale"])
            placed = f"concept id={dup} bumped=1"
        else:
            pid = gen_concept_id(conn)
            cid = _detect_self_cid()
            emb = _embed(content)
            conn.execute(
                "INSERT INTO concepts (id, description, triangulation_notes, "
                "confidence, source_thread, registered_by_cid, registered_at, "
                "last_evidence_at, embedding, embed_backend, project_id, memory_scope) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, content, r["rationale"], "low", tid, cid, now, now,
                 emb, embed_tag(emb), r["project_id"], r["memory_scope"]),
            )
            placed = f"concept id={pid}"
    elif kind == "distill":
        pid = gen_distill_id(conn)
        cid = _detect_self_cid()
        conn.execute(
            "INSERT INTO distill (id, content, kind, confidence, "
            "source_thread, source_cid, created_at, project_id, memory_scope) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (pid, content, "insight", "medium", tid, cid, now,
             r["project_id"], r["memory_scope"]),
        )
        if cid:
            conn.execute(
                "INSERT INTO distill_votes (distill_id, voter_cid, weight, "
                "voted_at) VALUES (?,?,?,?)",
                (pid, cid, 1.0, now),
            )
            conn.execute(
                "UPDATE distill SET vote_sum=1.0, vote_count=1 WHERE id=?",
                (pid,),
            )
        placed = f"distill id={pid}"
    conn.execute(
        "UPDATE extract_candidates SET status='accepted', decided_at=? "
        "WHERE id=?",
        (now, int(id)),
    )
    _emit(conn, f"accept_candidate:{kind}", target=str(id), summary=placed)
    conn.commit()
    return f"ok accepted #{id} → {placed}"


@write_tool(idempotent=True)
def reject_candidate(id: int, reason: str = "") -> str:
    """Mark rejected. Reason appended to rationale for heuristic tuning."""
    return reject_pending_candidate(get_db(), int(id), reason)


def reject_pending_candidate(conn, candidate_id: int, reason: str = "") -> str:
    """Reject one pending candidate on ``conn`` and commit."""
    _ensure_session(conn)
    r = conn.execute(
        "SELECT id, rationale, status FROM extract_candidates WHERE id=?",
        (candidate_id,),
    ).fetchone()
    if not r:
        return f"ERR candidate_not_found={candidate_id}"
    if r["status"] != "pending":
        return f"ERR not_pending status={r['status']}"
    new_r = r["rationale"] or ""
    if reason:
        new_r = (new_r + f" | rejected: {reason}").lstrip(" |")[:500]
    conn.execute(
        "UPDATE extract_candidates SET status='rejected', decided_at=?, "
        "rationale=? WHERE id=?",
        (int(time.time()), new_r, candidate_id),
    )
    _emit(conn, "reject_candidate", target=str(candidate_id), summary=reason)
    conn.commit()
    return f"ok rejected #{candidate_id}"
