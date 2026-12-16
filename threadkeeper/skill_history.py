"""Select real, scoped user turns for pre-publication skill evaluation."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import sqlite3

from . import egress
from .harvest import is_harvest_excluded_session
from .ingest import _scrub_dialog_secrets
from .retrieval import retrieve_dialogs
from .retrieval_text import candidate_where, dialogs_allowed

MAX_TURNS = 10
EXCLUDED = re.compile(
    r"^(?:\[|<|# AGENTS\.md|Base directory for this skill|You were spawned|"
    r"You are (?:a |an |the )?(?:background|subagent|reviewer|autonomous)|"
    r"Automation:|This session is being continued|The context window filled up|"
    r"Another Claude session|You are reviewing|# Automation:)|"
    r"<observed_dialog>|<subagent_notification>|<system-reminder>|SKILL\.md|"
    r"\$[a-z]+-[a-z-]+|(?:^|\s)(?:caliper|skill_manage)\b", re.I,
)
PRIVATE = re.compile(
    r"(?i)https?://\S+|(?:/Users/|/home/)[^/\s]+|[\w.+-]+@[\w.-]+\.\w+|"
    r"(?<!\w)\+?\d[\d ()-]{9,}\d\b|[a-z0-9_=-]{28,}|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b"
)


@dataclass(frozen=True)
class Turn:
    digest: str
    session: str
    text: str


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def clean_request(raw: str) -> str:
    text = raw.strip()
    if text.startswith("# Files mentioned") and "My request for Codex:" in text:
        text = text.split("My request for Codex:", 1)[1].strip()
    if not 18 <= len(text) <= 1800 or EXCLUDED.search(text):
        return ""
    if _scrub_dialog_secrets(text) != text or re.search(
        r"(?i)REDACTED|PRIVATE KEY|password|bearer |api[_ -]?key|пароль|секрет|"
        r"(?:token|токен|authorization)\s*[:=]|(?:sk-|gh[pousr]_)\w{10,}", text,
    ):
        return ""
    return PRIVATE.sub("[…]", text)


def _candidate_ids(conn, trigger, source, sessions):
    if source.startswith("dialog:"):
        yield source.removeprefix("dialog:")
    for session in sessions.split(",")[:6]:
        if not session.strip():
            continue
        rows = conn.execute(
            "SELECT uuid FROM dialog_messages WHERE session_id=? AND role='user' "
            "AND deleted=0 AND length(content) BETWEEN 18 AND 1800 "
            "ORDER BY created_at DESC LIMIT 12", (session.strip(),),
        )
        yield from (row[0] for row in rows)
    for hit in retrieve_dialogs(conn, trigger, k=32, role="user"):
        yield hit.id


def _turn(conn, uid, where, params, excluded):
    row = conn.execute(
        "SELECT d.session_id,d.content FROM dialog_messages d "
        "WHERE d.uuid=? AND d.role='user' AND coalesce(d.project,'')!='subagents' "
        "AND length(d.content)<=6000 AND " + where, (uid, *params),
    ).fetchone()
    if not row or not row[0] or not (text := clean_request(row[1])):
        return None
    sid = row[0]
    if sid not in excluded:
        excluded[sid] = is_harvest_excluded_session(conn, sid)
    if excluded[sid]:
        return None
    return Turn(digest(uid + "\0" + row[1]), digest(sid), text)


def candidate_turns(
    conn: sqlite3.Connection, trigger: str, source: str, sessions: str, cli: str,
) -> list[Turn]:
    if not dialogs_allowed() or not egress.personal_allowed(cli):
        return []
    where, params = candidate_where(conn, "dialog", "d")
    turns = {}
    counts = {}
    excluded = {}
    for uid in _candidate_ids(conn, trigger, source, sessions):
        turn = _turn(conn, uid, where, params, excluded)
        if not turn or turn.text in turns or counts.get(turn.session, 0) >= 3:
            continue
        turns[turn.text] = turn
        counts[turn.session] = counts.get(turn.session, 0) + 1
        if len(turns) == MAX_TURNS:
            break
    return list(turns.values())
