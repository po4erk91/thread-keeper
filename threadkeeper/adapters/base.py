"""CLIAdapter abstract base — contract every adapter implements.

Each adapter knows three things:
  1. How to detect that this CLI is installed on the user's machine
  2. How to register/unregister thread-keeper in that CLI's MCP config
  3. How to enumerate + parse the conversation transcripts the CLI
     writes to disk

Adapters return data through a single normalized shape
(`NormalizedMessage`) so ingest doesn't have to special-case any CLI.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional
import re
import shutil


# What a spawned child's thread-keeper MCP server must see to act as that
# child: its forced cid, write origin, Curator pass scope, and the parent's
# stores. Claude children get these values in their slim MCP config; a CLI
# that starts MCP servers with a scrubbed environment (Codex) is told to
# forward these names from the child process.
CHILD_MCP_ENV_KEYS: tuple[str, ...] = (
    "THREADKEEPER_FORCE_CID",
    "THREADKEEPER_SPAWNED_CHILD",
    "THREADKEEPER_DB",
    "THREADKEEPER_ENV_FILE",
    "THREADKEEPER_CURATOR_CALIPER_DIR",
    "THREADKEEPER_CURATOR_CALIPER_MODEL",
    "THREADKEEPER_SKILL_HISTORY_GATE",
    "THREADKEEPER_TASK_LOG_DIR",
    "CLAUDE_PROJECTS_DIR",
    "THREADKEEPER_TZ",
    "THREADKEEPER_WRITE_ORIGIN",
    "THREADKEEPER_MEMORY_ACCESS",
    "THREADKEEPER_MEMORY_TOKEN",
    "THREADKEEPER_MEMORY_NAMESPACE",
    "THREADKEEPER_NO_EMBEDDINGS",
    "THREADKEEPER_CURATOR_PASS_ID",
    "THREADKEEPER_CURATOR_SNAPSHOT_DIR",
    "THREADKEEPER_MODEL_ROUTER_PASS_ID",
    "THREADKEEPER_CURATOR_PHASE",
    "THREADKEEPER_CURATOR_VERIFY_BATCH",
    "THREADKEEPER_EGRESS_CONSUMER",
    "THREADKEEPER_TRACEPARENT",
    "THREADKEEPER_TRACESTATE",
    "THREADKEEPER_BAGGAGE",
    "THREADKEEPER_TOOL_PROFILE",
    "THREADKEEPER_TOOL_PARENT_ALLOWLIST",
    # A privileged child's PATH starts with the gh safety wrapper; its MCP
    # server needs these to reach the real gh instead of looping on itself.
    "THREADKEEPER_GH_WRAPPER_DIR",
    "THREADKEEPER_REAL_GH",
)

# Environment a user's thread-keeper MCP entry may carry into a spawned
# child's own MCP config: package discovery plus thread-keeper knobs. Anything
# else in that entry (credentials for other tools) stays out of the child.
CHILD_MCP_ENTRY_ENV_ALLOW = frozenset({
    "PYTHONPATH", "PYTHONSAFEPATH", "VIRTUAL_ENV", "PYTHONHOME",
})
CHILD_MCP_ENTRY_ENV_PREFIXES = ("THREADKEEPER_",)


def child_mcp_entry_env(env: dict | None) -> dict[str, str]:
    """Filter a thread-keeper MCP entry's env for a spawned child's config.

    Per-run identity keys are dropped: the child's live values must win.
    """
    return {
        str(k): str(v) for k, v in (env or {}).items()
        if (
            k in CHILD_MCP_ENTRY_ENV_ALLOW
            or any(str(k).startswith(p) for p in CHILD_MCP_ENTRY_ENV_PREFIXES)
        )
        and k not in CHILD_MCP_ENV_KEYS
    }


def find_cli_executable(*names: str) -> str:
    """Find a CLI even when a sandboxed macOS app has a minimal PATH."""
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    home = Path.home()
    roots = [
        home / ".local/bin",
        home / ".volta/bin",
        home / ".bun/bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ]
    nvm_root = home / ".nvm/versions/node"
    if nvm_root.is_dir():
        def node_version(path: Path) -> tuple[int, ...]:
            return tuple(int(part) for part in re.findall(r"\d+", path.parent.name))

        roots.extend(sorted(nvm_root.glob("*/bin"), key=node_version, reverse=True))
    for root in roots:
        for name in names:
            candidate = root / name
            if candidate.is_file() and candidate.stat().st_mode & 0o111:
                return str(candidate)
    return ""


@dataclass
class NormalizedMessage:
    """Adapter output: a single user/assistant turn, normalized.

    Fields:
      uuid        — stable per-message id from the transcript.
      session_id  — opaque identifier for the conversation/session.
      role        — 'user' | 'assistant'.
      content     — extracted text (concatenated text/thinking blocks,
                    capped tool_result blocks).
      model       — model name if known, else "".
      created_at  — unix epoch seconds.
      raw         — the original parsed dict, in case downstream code
                    needs to peek into adapter-specific fields (e.g.
                    Skill tool_use detection in ingest).
      origin_path — originating project/CWD when the transcript provides it.
                    It is used only for pre-persistence ingest policy.
    """
    uuid: str
    session_id: str
    role: str
    content: str
    model: str
    created_at: int
    raw: dict
    origin_path: str = ""


class CLIAdapter(ABC):
    """A pluggable target CLI integration."""

    # Stable, lowercase-hyphen identifier ('claude-code', 'codex', etc).
    # Used in dialog_messages.source and elsewhere as a provenance tag.
    name: str = ""

    # memory_scope for dialog that ingest cannot tie to a repository. Search
    # never returns "unresolved" rows, not even with cross_project=True. A
    # client whose chats belong to no repository can declare "global".
    unscoped_dialog_scope: str = "unresolved"

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------
    @abstractmethod
    def is_installed(self) -> bool:
        """Return True iff this CLI is present on the system (the
        adapter checks for whatever combination of executable + config
        dir + log dir is meaningful for that CLI)."""

    # ------------------------------------------------------------------
    # MCP registration
    # ------------------------------------------------------------------
    @abstractmethod
    def register_mcp_server(
        self,
        name: str,
        command: str,
        args: list[str],
        env: dict[str, str],
        dry_run: bool = False,
    ) -> str:
        """Add thread-keeper to the CLI's MCP server config (idempotent).

        Return a one-line human status: 'created', 'updated', 'already
        current', or 'unsupported: <reason>'.
        """

    @abstractmethod
    def unregister_mcp_server(self, name: str, dry_run: bool = False) -> str:
        """Remove an MCP server entry by name (idempotent)."""

    # ------------------------------------------------------------------
    # Transcript ingestion
    # ------------------------------------------------------------------
    @abstractmethod
    def transcript_files(self) -> list[Path]:
        """Return every transcript file this adapter knows about, in
        any order. ingest will sort/filter by mtime."""

    @abstractmethod
    def iter_messages(self, fp: Path) -> Iterator[NormalizedMessage]:
        """Yield NormalizedMessage from one transcript file, in file
        order. Skip malformed lines silently."""

    def transcript_stat(self, fp: Path) -> tuple[float, int]:
        """(mtime, size) that advances whenever the transcript gains data.
        Ingest skips a file whose pair did not grow. Override when new data
        can land in a sidecar first (e.g. a SQLite -wal file)."""
        st = fp.stat()
        return st.st_mtime, st.st_size

    def ingest_state_key(self, fp: Path) -> str:
        """ingest_state row that holds this file's cursor. Override when a
        setting decides which messages the file yields: a key that depends on
        the setting makes ingest reread the file after a change."""
        return str(fp)

    # ------------------------------------------------------------------
    # Optional hooks (default: no-op)
    # ------------------------------------------------------------------
    def project_label(self, fp: Path) -> str:
        """Project tag stored as dialog_messages.project. Default:
        parent directory name."""
        return fp.parent.name

    def session_dir(self) -> Optional[Path]:
        """Root directory under which transcripts live. Used by ingest
        to decide whether this adapter has anything to scan."""
        return None

    def instructions_path(self) -> Optional[Path]:
        """Path to the per-user system-prompt-style file this CLI reads
        at session start (e.g. Claude's CLAUDE.md, Codex's AGENTS.md).
        Return None when the CLI has no such global file (e.g. Copilot
        only supports per-repo instructions)."""
        return None

    # ------------------------------------------------------------------
    # Spawn — per-CLI headless invocation
    # ------------------------------------------------------------------
    def supports_spawn(self) -> bool:
        """True iff this CLI can be spawned non-interactively from a
        thread-keeper daemon. Implies a working headless invocation
        (`claude -p` / `codex exec` / `agy -p` /
        `copilot -p`) AND
        a way to inject our MCP server config so the spawned child
        can call back into thread-keeper. Default: False (loops will
        gracefully skip this CLI)."""
        return False

    def spawn_argv(self, prompt: str, *,
                   model: str = "",
                   effort: str = "",
                   permission_mode: str = "auto",
                   extra_allowed_tools: str = "",
                   mcp_config_path: Optional[Path] = None,
                   ) -> Optional[list[str]]:
        """Construct the argv list to launch a non-interactive child of
        this CLI with the given prompt. Returns None when the adapter
        doesn't support spawn (caller should skip).

        Default returns None — concrete adapters override."""
        return None

    def discover_models(self, timeout_s: float = 5.0) -> dict:
        """Return the CLI-owned model catalog, when it exposes one safely.

        Shape: ``models`` (list[str]), ``source`` (human label),
        ``source_updated_at`` (epoch seconds or ``None``), and ``error``.
        The default is deliberately honest: callers still offer CLI default
        and custom entry instead of inventing a stale hard-coded list.
        """
        return {
            "models": [],
            "source": "CLI does not expose model enumeration",
            "source_updated_at": None,
            "error": "Use the CLI default or enter a custom model.",
        }

    def skills_dir(self) -> Optional[Path]:
        """Root directory under which this CLI auto-discovers Skill.md
        files (Anthropic-style skill format: YAML frontmatter +
        description-based auto-trigger). Examples:

            Claude (Code/Desktop/IDE) → ~/.claude/skills/
            Codex (CLI/desktop)       → ~/.codex/skills/
            Antigravity CLI (agy)     → ~/.gemini/config/skills/

        Return None when the CLI doesn't natively consume Skills
        (Copilot and generic MCP clients) — those fall
        back to the CLI-agnostic ~/.threadkeeper/lessons.md store.

        Multi-mirror writes in skill_manage use this to propagate one
        SKILL.md across every native skills-store on the machine so a
        single materialization reaches every detected CLI.
        """
        return None

    def iter_skill_signals(self, fp: Path) -> list:
        """Skill uses in one transcript that ingest cannot see as a Skill
        tool call: a tool reading ``skills/<name>/SKILL.md`` or a user typing
        ``$name``. Returns ``threadkeeper.skill_signals.SkillSignal`` items.

        Default: none. Claude Code records the native Skill tool call, which
        ingest counts from its messages.
        """
        return []

    # ------------------------------------------------------------------
    # Hooks (optional)
    # ------------------------------------------------------------------
    def hooks_supported(self) -> bool:
        """True iff this CLI honors shell-style lifecycle hooks
        (SessionStart, PostToolUse, etc.)."""
        return False

    def register_hooks(
        self,
        specs: list[dict],
        dry_run: bool = False,
    ) -> str:
        """Install all `specs` into the CLI's hook config. Each spec is
        `{event, command, matcher?}` — adapter translates to whatever
        local format the CLI uses. Idempotent: existing entries for the
        same event + command are left in place; matchers updated if
        changed. Default: 'unsupported'."""
        return f"{self.name}: hooks unsupported"
