"""Hermes agent adapter.

Home: $HERMES_HOME or ~/.hermes.

  config.yaml   MCP servers under `mcp_servers`. The file is large and
                hand-edited, so setup only reports the entry to add.
  state.db      SQLite (WAL, live writer): `sessions` and `messages`.
  kanban.db     SQLite: `tasks` and `task_runs`. Extra boards live in
                kanban/boards/<slug>/kanban.db.

Which sessions are read is decided by `sessions.source` and three settings:
THREADKEEPER_HERMES_DIALOG_SOURCES (whole conversations),
THREADKEEPER_HERMES_SUMMARY_SOURCES (only the outcome of a session or task)
and THREADKEEPER_HERMES_SUMMARY_MIN_CHARS.

Message rows, as Hermes itself defines them:
  active=1               live row
  active=0, compacted=1  summarized away by compaction, still history
  active=0, compacted=0  taken back by the user, or superseded by a copy
Compaction and session rotation copy rows under new ids; the copy keeps
`timestamp` and, since schema v31, `message_uid`. See `_message_key`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

import yaml

from .. import config
from .antigravity import _PERMANENT_DB_ERRORS
from .base import CLIAdapter, NormalizedMessage, find_cli_executable

# Hermes stores multimodal content as this prefix plus a JSON list of parts.
_JSON_PREFIX = "\x00json:"
_TEXT_PARTS = frozenset({"text", "input_text", "output_text"})

# Hermes can fold an image part into the text of a merged row.
_DATA_URI_RE = re.compile(r"data:[\w.+/-]+;base64,[A-Za-z0-9+/=]+")

_STEER = "steer"  # the one display_kind that carries words the user typed
_STEER_RE = re.compile(
    r"\[OUT-OF-BAND USER MESSAGE[^\]]*\]\s*(.*?)\s*"
    r"(?:\[/OUT-OF-BAND USER MESSAGE\]|\Z)", re.DOTALL,
)

# A compaction handoff can share its row with real text: text before the
# delimiter, or a user message after the end marker.
_SUMMARY_OPENERS = (
    "[CONTEXT COMPACTION", "[CONTEXT SUMMARY]", "[PRIOR CONTEXT",
)
_PRIOR_HEADER = "[PRIOR CONTEXT — for reference only; not a new message]"
_PRIOR_END = "[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]"
_SUMMARY_END = (
    "--- END OF CONTEXT SUMMARY — respond to the message below, "
    "not the summary above ---"
)

# Text Hermes adds to a user row around what the user typed.
_ADDED_CONTEXT_RE = re.compile(
    r"\n+--- (?:Context Warnings|Attached Context) ---\n.*"
    r"|<memory-context>.*?(?:</memory-context>|\Z)"
    r"|\[voice message could not be transcribed[^\]]*\]",
    re.DOTALL,
)
# User-role rows written by Hermes, not by the user. Newer rows also carry a
# display_kind; older ones are recognizable only by these openers.
_SYNTHETIC_USER_PREFIXES = (
    "[System:", "[System note:", "[IMPORTANT:", "[ASYNC DELEGATION",
    "[Your active task list", "[Planning state preserved",
    "[Cron delivery:", "Cronjob Response:",
    "A background subagent you dispatched earlier has finished.",
    "A background fan-out of ",
)
_SYNTHETIC_ASSISTANT_PREFIXES = ("Operation interrupted:",)


def _decode_text(content) -> str:
    """Text of a stored message body; images and other parts are dropped."""
    if not isinstance(content, str):
        return ""
    if not content.startswith(_JSON_PREFIX):
        return content
    try:
        body = json.loads(content[len(_JSON_PREFIX):])
    except ValueError:
        return ""
    if isinstance(body, str):
        return body
    texts = []
    for part in body if isinstance(body, list) else [body]:
        if isinstance(part, str):
            texts.append(part)
        elif isinstance(part, dict) and part.get("type") in _TEXT_PARTS:
            texts.append(str(part.get("text") or ""))
    return "\n".join(t for t in texts if t)


def _without_summary(text: str) -> str:
    if _PRIOR_END in text:
        return text.split(_PRIOR_END, 1)[0].strip().removeprefix(_PRIOR_HEADER)
    if _SUMMARY_END in text:
        return text.split(_SUMMARY_END, 1)[1]
    return ""


def _clean_text(row: dict) -> str:
    """What the user typed or the assistant answered; "" for anything else."""
    kind = row.get("display_kind") or ""
    if kind and kind != _STEER:
        return ""
    if row.get("observed") or _json_object(row.get("display_metadata")).get("model_only"):
        return ""
    text = _DATA_URI_RE.sub("", _decode_text(row.get("content"))).strip()
    if row.get("_compressed_summary") or text.startswith(_SUMMARY_OPENERS):
        text = _without_summary(text).strip()
    if row["role"] == "assistant":
        return "" if text.startswith(_SYNTHETIC_ASSISTANT_PREFIXES) else text
    steer = _STEER_RE.search(text) if kind == _STEER else None
    if steer:
        text = steer.group(1)
    text = _ADDED_CONTEXT_RE.sub("", text).strip()
    return "" if text.startswith(_SYNTHETIC_USER_PREFIXES) else text


def _json_object(value) -> dict:
    try:
        parsed = json.loads(value) if value else {}
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _uid_list(value) -> list[str]:
    try:
        parsed = json.loads(value) if value else []
    except (TypeError, ValueError):
        return []
    return [u for u in parsed if isinstance(u, str)] if isinstance(parsed, list) else []


def _calls_tools(row: dict) -> bool:
    return (row.get("tool_calls") or "") not in ("", "[]", "null")


def _is_visible(row: dict) -> bool:
    return bool(row.get("active", 1) or row.get("compacted"))


def _message_key(row: dict, first_seen: dict[str, float]) -> str:
    """Dialog uuid of one logical message, equal for all of its copies.

    `message_uid` is not used directly: Hermes mints random uids for rows
    older than the column, so the same history would be stored again after a
    Hermes upgrade. The uid only finds the original timestamp of a copy.
    Telegram timestamps are whole seconds, where two messages can collide;
    only there does the text take part.
    """
    stamp = first_seen.get(row.get("message_uid") or "", row["timestamp"])
    micros = round(stamp * 1_000_000)
    parts = [row["role"], str(micros)]
    if micros % 1_000_000 == 0:
        parts.append(_clean_text(row))
    digest = hashlib.sha256("\0".join(parts).encode("utf-8", "replace"))
    return f"hermes:{digest.hexdigest()[:32]}"


def _open_readonly(fp: Path) -> sqlite3.Connection:
    """Open a Hermes database without writing anything next to it.

    A plain read-only open of a WAL database creates missing sidecars, so one
    at rest is opened immutable. Hermes falls back to a rollback journal on
    some filesystems; that mode has no sidecars either, but there an immutable
    open would ignore the writer's locks.
    """
    with fp.open("rb") as f:
        wal_mode = f.read(20)[18:20] == b"\x02\x02"
    live = all(fp.with_name(fp.name + s).exists() for s in ("-wal", "-shm"))
    mode = "immutable=1" if wal_mode and not live else "mode=ro"
    return sqlite3.connect(
        f"file:{quote(str(fp))}?{mode}", uri=True, timeout=1.0,
        isolation_level=None,
    )


def _select(conn: sqlite3.Connection, table: str, required: tuple[str, ...],
            optional: tuple[str, ...], where: str = "", params=()) -> list[dict]:
    """Rows as dicts holding the optional columns this schema version has."""
    present = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    columns = [*required, *(c for c in optional if c in present)]
    cursor = conn.execute(f"SELECT {', '.join(columns)} FROM {table} {where}", params)
    return [dict(zip(columns, row)) for row in cursor]


def _session_source(session: dict) -> str:
    """A delegated session keeps the source of its parent surface, but the
    prompts in it were written by an agent: treat it as a subagent."""
    if "_delegate_from" in _json_object(session.get("model_config")):
        return "subagent"
    return str(session["source"] or "").strip().lower()


def _session_rows(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    return _select(
        conn, "messages",
        ("id", "session_id", "role", "content", "timestamp"),
        ("tool_calls", "active", "compacted", "observed", "_compressed_summary",
         "display_kind", "display_metadata", "message_uid", "absorbed_message_uids"),
        "WHERE session_id = ? AND role IN ('user', 'assistant') ORDER BY id",
        (session_id,),
    )


def _first_seen(rows: list[dict]) -> dict[str, float]:
    seen: dict[str, float] = {}
    for row in rows:
        uid = row.get("message_uid")
        if uid:
            seen[uid] = min(seen.get(uid, row["timestamp"]), row["timestamp"])
    return seen


def _normalized(row: dict, session: dict, uuid: str, text: str) -> NormalizedMessage:
    return NormalizedMessage(
        uuid=uuid,
        session_id=row["session_id"],
        role=row["role"],
        content=text,
        model=session.get("model") or "",
        created_at=int(row["timestamp"]),
        raw={"source": "hermes", "id": row["id"]},
        origin_path=session.get("cwd") or "",
    )


def _dialog_messages(sessions: dict[str, dict],
                     rows: list[dict]) -> Iterator[NormalizedMessage]:
    rows = sorted(
        (r for r in rows if isinstance(r["timestamp"], (int, float))),
        key=lambda r: r["id"],
    )
    first_seen = _first_seen(rows)
    kept: list[tuple[dict, str]] = []
    absorbed: set[str] = set()
    for row in rows:
        if not _is_visible(row) or _calls_tools(row):
            continue
        text = _clean_text(row)
        if text:
            kept.append((row, text))
            # Hermes merged these messages into this row.
            absorbed.update(_uid_list(row.get("absorbed_message_uids")))
    emitted: set[str] = set()
    for row, text in kept:
        if row.get("message_uid") in absorbed:
            continue
        key = _message_key(row, first_seen)
        if key not in emitted:
            emitted.add(key)
            yield _normalized(row, sessions[row["session_id"]], key, text)


def _session_outcome(session: dict, rows: list[dict],
                     min_chars: int) -> NormalizedMessage | None:
    """Title plus final answer of a finished session, None without one.

    It is stored under the key of the answer itself, so moving a source from
    summary to dialog mode later does not store that answer twice.
    """
    for row in reversed(rows):
        if not _is_visible(row) or not isinstance(row["timestamp"], (int, float)):
            continue
        text = _clean_text(row)
        if row["role"] == "user" and not text:
            continue  # a notice after the answer
        if row["role"] == "user" or _calls_tools(row) or len(text) < max(1, min_chars):
            return None
        return _normalized(
            row, session, _message_key(row, _first_seen(rows)),
            _with_title(session.get("title"), text),
        )
    return None


def _with_title(title, text: str) -> str:
    title = str(title or "").strip()
    return f"{title}\n\n{text}" if title else text


def _read_state(conn: sqlite3.Connection, dialog: set[str], summary: set[str],
                min_chars: int) -> list[NormalizedMessage]:
    sessions = {
        s["id"]: s for s in _select(
            conn, "sessions", ("id", "source"),
            ("title", "model", "model_config", "cwd", "ended_at"),
        )
    }
    dialog_rows: list[dict] = []
    outcomes: list[NormalizedMessage] = []
    for session in sessions.values():
        source = _session_source(session)
        if source in dialog:
            dialog_rows += _session_rows(conn, session["id"])
        # Kanban outcomes come from kanban.db, one per task.
        elif source in summary and source != "kanban" and session.get("ended_at"):
            outcome = _session_outcome(
                session, _session_rows(conn, session["id"]), min_chars)
            if outcome:
                outcomes.append(outcome)
    return [*_dialog_messages(sessions, dialog_rows), *outcomes]


def _read_kanban(conn: sqlite3.Connection, min_chars: int) -> list[NormalizedMessage]:
    runs: dict[str, dict] = {}
    for run in _select(
        conn, "task_runs", ("id", "task_id", "outcome", "summary"),
        ("ended_at", "metadata"), "WHERE outcome = 'completed' ORDER BY id",
    ):
        runs[run["task_id"]] = run
    messages = []
    for task in _select(
        conn, "tasks", ("id", "title", "completed_at"), ("result",),
        "WHERE status IN ('done', 'archived') AND completed_at IS NOT NULL "
        "ORDER BY completed_at",
    ):
        run = runs.get(task["id"], {})
        text = str(run.get("summary") or task.get("result") or "").strip()
        if len(text) < max(1, min_chars):
            continue
        # The run id makes the outcome of a reopened and finished again task a
        # new message instead of a duplicate of the outdated one.
        uuid = f"hermes:task:{task['id']}" + (f":{run['id']}" if run else "")
        worker = _json_object(run.get("metadata")).get("worker_session_id")
        messages.append(NormalizedMessage(
            uuid=uuid,
            session_id=worker if isinstance(worker, str) and worker else task["id"],
            role="assistant",
            content=_with_title(task["title"], text),
            model="",
            created_at=int(run.get("ended_at") or task["completed_at"]),
            raw={"source": "hermes", "task_id": task["id"]},
        ))
    return messages


class HermesAdapter(CLIAdapter):
    name = "hermes"
    # A personal agent, not a coding client: its chats have no repository.
    unscoped_dialog_scope = "global"

    def __init__(self) -> None:
        self.home = Path(os.environ.get("HERMES_HOME") or "~/.hermes").expanduser()

    @property
    def config_path(self) -> Path:
        return self.home / "config.yaml"

    @property
    def state_db(self) -> Path:
        return self.home / "state.db"

    def is_installed(self) -> bool:
        # The directory alone is not enough: the Hermes desktop client keeps
        # caches there on machines without an agent.
        return (
            self.config_path.exists() or self.state_db.exists()
            or bool(find_cli_executable("hermes"))
        )

    # ----- MCP registration ---------------------------------------------
    def _registered_entry(self, name: str) -> dict | None:
        """Current MCP entry. Raises ValueError when the config is unreadable."""
        try:
            cfg = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ValueError("unreadable config.yaml") from exc
        servers = cfg.get("mcp_servers") if isinstance(cfg, dict) else None
        entry = servers.get(name) if isinstance(servers, dict) else None
        return entry if isinstance(entry, dict) else None

    def register_mcp_server(
        self, name, command, args, env, dry_run=False
    ) -> str:
        entry = {"command": command, "args": list(args)}
        if env:
            entry["env"] = dict(env)
        try:
            existing = self._registered_entry(name)
        except ValueError as exc:
            return f"hermes: {exc} — left unchanged"
        if existing and all(existing.get(k) == v for k, v in entry.items()):
            return "hermes: already current"
        snippet = yaml.safe_dump(
            {name: entry}, default_flow_style=True, sort_keys=False,
            allow_unicode=True, width=float("inf"),
        ).strip()[1:-1]
        return (
            f"hermes: manual step, {self.config_path} is not edited — "
            f"{'update' if existing else 'add'} under mcp_servers: {snippet}"
        )

    def unregister_mcp_server(self, name, dry_run=False) -> str:
        try:
            existing = self._registered_entry(name)
        except ValueError as exc:
            return f"hermes: {exc} — left unchanged"
        if existing is None:
            return "hermes: not present"
        return (
            f"hermes: manual step, {self.config_path} is not edited — "
            f"remove {name} from mcp_servers"
        )

    # ----- Transcript ingestion -----------------------------------------
    @staticmethod
    def _sources() -> tuple[set[str], set[str], int]:
        """(dialog, summary, min chars), read per call for hot reload. A
        source in both lists is read as full dialog."""
        dialog = set(config.HERMES_DIALOG_SOURCES)
        return (
            dialog, set(config.HERMES_SUMMARY_SOURCES) - dialog,
            config.HERMES_SUMMARY_MIN_CHARS,
        )

    def session_dir(self):
        return self.home

    def transcript_files(self) -> list[Path]:
        dialog, summary, _ = self._sources()
        files = []
        if dialog or summary - {"kanban"}:
            files.append(self.state_db)
        if "kanban" in summary:
            files.append(self.home / "kanban.db")
            files += sorted(self.home.glob("kanban/boards/*/kanban.db"))
        return [fp for fp in files if fp.is_file()]

    def transcript_stat(self, fp: Path) -> tuple[float, int]:
        """Count the -wal sidecar, where Hermes writes first."""
        st = fp.stat()
        try:
            wal = fp.with_name(fp.name + "-wal").stat()
        except OSError:
            return st.st_mtime, st.st_size
        return max(st.st_mtime, wal.st_mtime), st.st_size + wal.st_size

    def ingest_state_key(self, fp: Path) -> str:
        """One cursor per source selection: a changed setting starts without a
        cursor, so older sessions that now qualify are read."""
        dialog, summary, min_chars = self._sources()
        selection = f"{sorted(dialog)}|{sorted(summary)}|{min_chars}"
        return f"{fp}#{hashlib.sha256(selection.encode()).hexdigest()[:12]}"

    def iter_messages(self, fp: Path) -> Iterator[NormalizedMessage]:
        """Everything is read and the connection closed before the first
        yield, so no read transaction stays open while ingest embeds text.
        Transient SQLite errors become OSError: ingest keeps its cursor and
        retries on the next pass."""
        dialog, summary, min_chars = self._sources()
        try:
            conn = _open_readonly(fp)
        except sqlite3.Error as exc:
            raise OSError(f"hermes: cannot open {fp.name}: {exc}") from exc
        try:
            conn.execute("BEGIN")
            if fp.name == "kanban.db":
                messages = _read_kanban(conn, min_chars)
            else:
                messages = _read_state(conn, dialog, summary, min_chars)
        except sqlite3.Error as exc:
            if str(exc).lower().startswith(_PERMANENT_DB_ERRORS):
                return
            raise OSError(f"hermes: cannot read {fp.name}: {exc}") from exc
        finally:
            conn.close()
        yield from messages


ADAPTER = HermesAdapter()
