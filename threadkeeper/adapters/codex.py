"""OpenAI Codex CLI adapter.

Codex stores configuration in ~/.codex/config.toml with sections
`[mcp_servers.<name>]`. Conversation transcripts are JSONL files at
~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl with envelopes like:

  {"timestamp": "...", "type": "session_meta", "payload": {...}}
  {"timestamp": "...", "type": "event_msg",    "payload": {...}}
  {"timestamp": "...", "type": "response_item","payload": {"type": "message", "role": ..., "content": [...]}}

We pick `type=response_item` and `payload.type=message` as turns.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterator

from .base import (
    CHILD_MCP_ENV_KEYS, CLIAdapter, NormalizedMessage, child_mcp_entry_env,
    find_cli_executable,
)
from ..config import CURATOR_CALIPER_TOOL_TIMEOUT_S
from ..config_io import mutate_text_file

_FORCED_CID_RE = re.compile(
    r"Your own cid is ([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)


def _ts(s: str) -> int:
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except Exception:
        import time
        return int(time.time())


def _extract_text(payload: dict) -> str:
    """Codex content blocks: input_text/output_text/tool_call/etc.
    We collect the text-flavored ones, cap tool_call payloads."""
    content = payload.get("content", [])
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        t = block.get("type")
        if t in ("input_text", "output_text", "text"):
            parts.append(block.get("text", ""))
        elif t == "thinking":
            parts.append(f"[thinking] {block.get('text', '')}")
        elif t == "tool_call_output":
            out = block.get("output", "")
            if isinstance(out, str) and out:
                parts.append(f"[tool_result] {out[:800]}")
    return "\n".join(p for p in parts if p)


def _forced_cid_from_text(text: str) -> str:
    if "You were spawned in the background by parent conversation" not in text:
        return ""
    m = _FORCED_CID_RE.search(text)
    return m.group(1) if m else ""


# --- minimal TOML R/W ---------------------------------------------------
# We don't want to depend on tomllib for writes (Python's stdlib has
# tomllib for reads only). The shape we touch is one section:
# `[mcp_servers.<name>]` with key=value lines. Implement just enough.

_THREAD_KEEPER_AUTO_APPROVED_TOOLS = (
    "brief",
    "context",
    "open_thread",
    "close_thread",
    "note",
    "search",
    "dialog_search",
    "broadcast",
    "whisper",
    "wait",
    "inbox",
    "accept_candidate",
    "reject_candidate",
    "lesson_list",
    "lesson_get",
    "lesson_verifications",
    "lesson_append",
    "lesson_patch",
    "lesson_neighbors",
    "lesson_remove",
    "lesson_restore",
    "skill_list",
    "skill_manage",
    "evolve_review",
    "evolve_decide",
    "evolve_issue_create",
    "evolve_apply",
    "evolve_apply_curator_report",
    "evolve_apply_roadmap_issue",
    "evolve_mark_applied",
    "evolve_mark_curator_report_applied",
    "evolve_mark_roadmap_issue_applied",
    "dialectic_claim",
    "dialectic_evidence",
    "dialectic_review",
    "dialectic_synthesis",
    "dialectic_supersede",
    "dialectic_observation_resolve",
)


def _thread_keeper_tools_config() -> dict:
    return {
        "tools": {
            tool: {"approval_mode": "approve"}
            for tool in _THREAD_KEEPER_AUTO_APPROVED_TOOLS
        }
    }


_THREAD_KEEPER_TOOL_PREFIX = "mcp__thread-keeper__"
_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _granted_thread_keeper_tools(allowed_tools: str) -> list[str]:
    """Bare thread-keeper tool names from a Claude-style allowlist, in order.

    Names are spliced into `-c` TOML keys, so anything that is not a plain
    identifier is dropped rather than passed through."""
    tools: list[str] = []
    for item in allowed_tools.split(","):
        item = item.strip()
        if not item.startswith(_THREAD_KEEPER_TOOL_PREFIX):
            continue
        tool = item[len(_THREAD_KEEPER_TOOL_PREFIX):]
        if _TOOL_NAME_RE.fullmatch(tool) and tool not in tools:
            tools.append(tool)
    return tools


def _approval_blocks(name: str) -> str:
    if name != "thread-keeper":
        return ""
    lines: list[str] = []
    for tool in _THREAD_KEEPER_AUTO_APPROVED_TOOLS:
        lines.append("")
        lines.append(f"[mcp_servers.{name}.tools.{tool}]")
        lines.append('approval_mode = "approve"')
    return "\n".join(lines) + "\n"


# A spawned child runs without the rest of ~/.codex/config.toml (see
# spawn_argv), but it still needs the user's provider and account settings,
# and their default model/effort for roles that do not pin their own.
_CHILD_CARRIED_CONFIG_KEYS = (
    "model", "model_reasoning_effort", "model_provider", "model_providers",
    "openai_base_url", "forced_login_method", "forced_chatgpt_workspace_id",
    "cli_auth_credentials_store",
)
_THREAD_KEEPER_ENTRY_KEYS = (
    "command", "args", "cwd", "startup_timeout_sec", "startup_timeout_ms",
    "tool_timeout_sec",
)
_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_IGNORE_USER_CONFIG_SUPPORT: dict[str, bool] = {}


def _toml_key(key: str) -> str:
    return key if _BARE_KEY_RE.fullmatch(key) else json.dumps(key)


def _toml_literal(value) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        items = [_toml_literal(item) for item in value]
        if any(item is None for item in items):
            return None
        return "[" + ", ".join(items) + "]"
    return None  # dates and other exotic values are not carried


def _config_overrides(prefix: str, value) -> list[str]:
    """`-c` strings that recreate one config value; tables are flattened."""
    if isinstance(value, dict):
        out: list[str] = []
        for key, item in value.items():
            out += _config_overrides(f"{prefix}.{_toml_key(str(key))}", item)
        return out
    literal = _toml_literal(value)
    return [] if literal is None else [f"{prefix}={literal}"]


def _thread_keeper_entry_overrides(entry: dict) -> list[str]:
    """The user's thread-keeper MCP entry, minus env the child should not get.

    Without an entry the child runs the same interpreter and package as the
    spawning server, like the synthesized slim config for Claude children.
    """
    command = entry.get("command")
    if not isinstance(command, str) or not command.strip():
        entry = {
            "command": sys.executable,
            "args": ["-m", "threadkeeper.server"],
            "env": {"PYTHONPATH": str(Path(__file__).resolve().parents[2])},
        }
    prefix = "mcp_servers.thread-keeper"
    out: list[str] = []
    for key in _THREAD_KEEPER_ENTRY_KEYS:
        if key in entry:
            out += _config_overrides(f"{prefix}.{key}", entry[key])
    for key, value in child_mcp_entry_env(entry.get("env")).items():
        out.append(f"{prefix}.env.{_toml_key(key)}={json.dumps(value)}")
    return out


def _supports_ignore_user_config(bin_path: str) -> bool:
    """Whether this codex build has `exec --ignore-user-config` (cached)."""
    cached = _IGNORE_USER_CONFIG_SUPPORT.get(bin_path)
    if cached is not None:
        return cached
    try:
        probe = subprocess.run(
            [bin_path, "exec", "--help"], capture_output=True, text=True,
            timeout=10, check=False,
        )
    except Exception:
        return False  # not cached: a later spawn probes again
    supported = "--ignore-user-config" in (probe.stdout or "") + (probe.stderr or "")
    _IGNORE_USER_CONFIG_SUPPORT[bin_path] = supported
    return supported


def _parse_toml(body: str) -> dict:
    try:
        import tomllib  # py3.11+
    except ImportError:
        # Fallback: VERY narrow parser — only used in environments
        # without tomllib. Returns empty (caller treats as "no MCP").
        return {}
    try:
        return tomllib.loads(body)
    except Exception:
        return {}


def _read_toml(fp: Path) -> dict:
    if not fp.exists():
        return {}
    return _parse_toml(fp.read_text())


def _serialize_mcp_section(name: str, command: str,
                           args: list[str], env: dict[str, str]) -> str:
    """Produce the `[mcp_servers.<name>]` TOML block as a string."""
    lines = [f"[mcp_servers.{name}]"]
    lines.append(f"command = {json.dumps(command)}")
    args_str = "[" + ", ".join(json.dumps(a) for a in args) + "]"
    lines.append(f"args = {args_str}")
    if env:
        lines.append("[mcp_servers." + name + ".env]")
        for k, v in env.items():
            lines.append(f"{k} = {json.dumps(v)}")
    return "\n".join(lines) + "\n" + _approval_blocks(name)


_SECTION_HEADER_RE = re.compile(
    r"^\[(mcp_servers\.[A-Za-z0-9_\-]+)(?:\.[A-Za-z0-9_\-]+)?\]\s*$",
    re.MULTILINE,
)


def _replace_or_append_mcp_block(
    body: str, name: str, new_block: str
) -> str:
    """Strip every TOML section beginning with `[mcp_servers.<name>...]`
    (including nested `.env`), then append the new block at end.
    Other sections are preserved as-is."""
    out: list[str] = []
    current_section = ""
    target_prefix = f"mcp_servers.{name}"
    skip_current = False
    for line in body.splitlines(keepends=True):
        m = _SECTION_HEADER_RE.match(line.rstrip("\n"))
        if m:
            section_full = m.group(0).strip("[]")
            current_section = section_full
            skip_current = (
                section_full == target_prefix
                or section_full.startswith(target_prefix + ".")
            )
            if skip_current:
                continue
        if skip_current:
            # still inside the target section — drop the line
            continue
        out.append(line)
    result = "".join(out).rstrip() + "\n\n" + new_block
    return result


# --- adapter ------------------------------------------------------------

class CodexAdapter(CLIAdapter):
    name = "codex"
    uses_stdin_prompt = True

    def __init__(self) -> None:
        self.config_path = Path("~/.codex/config.toml").expanduser()
        self.sessions_dir = Path("~/.codex/sessions").expanduser()
        # Codex loads AGENTS.md from cwd → parents → ~. We manage the
        # home-level fallback so it's always present even outside a
        # project tree.
        self._instructions = Path("~/.codex/AGENTS.md").expanduser()
        # Codex auto-discovers skills under $CODEX_HOME/skills/ — same
        # Anthropic-style SKILL.md format Claude uses. Multi-mirror in
        # skill_manage propagates SKILL.md here so the same skill is
        # available in Codex's own session.
        self._skills_dir = Path(
            os.environ.get("CODEX_HOME", "~/.codex")
        ).expanduser() / "skills"

    def skills_dir(self):
        return self._skills_dir

    def supports_spawn(self) -> bool:
        return True

    def discover_models(self, timeout_s: float = 5.0) -> dict:
        """Ask Codex for its account-aware model catalog; cache is fallback."""
        path = self._skills_dir.parent / "models_cache.json"
        models: list[str] = []
        effort_options: list[str] = []
        model_efforts: dict[str, list[str]] = {}
        error = None
        source_at = None
        binary = find_cli_executable("codex")
        if binary:
            try:
                result = subprocess.run(
                    [binary, "debug", "models"], capture_output=True, text=True,
                    timeout=max(0.5, timeout_s), check=False,
                )
                if result.returncode != 0:
                    raise ValueError((result.stderr or "codex debug models failed")[:300])
                payload = json.loads(result.stdout)
                for item in payload.get("models", []):
                    if not isinstance(item, dict):
                        continue
                    value = str(item.get("slug") or item.get("id") or "").strip()
                    if value and value not in models:
                        models.append(value)
                    per_model: list[str] = []
                    for level in item.get("supported_reasoning_levels", []):
                        effort = str(level.get("effort", "")).strip().lower()
                        if effort and effort not in effort_options:
                            effort_options.append(effort)
                        if effort and effort not in per_model:
                            per_model.append(effort)
                    if value:
                        model_efforts[value] = per_model
                source_at = int(__import__("time").time())
            except (OSError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
                error = f"Native Codex model refresh failed: {exc}"
        if not models and path.exists():
            try:
                payload = json.loads(path.read_text())
                source_at = int(path.stat().st_mtime)
                for item in payload.get("models", []):
                    if not isinstance(item, dict):
                        continue
                    value = str(item.get("slug") or item.get("id") or "").strip()
                    if value and value not in models:
                        models.append(value)
                    per_model = []
                    for level in item.get("supported_reasoning_levels", []):
                        effort = str(level.get("effort", "")).strip().lower()
                        if effort and effort not in effort_options:
                            effort_options.append(effort)
                        if effort and effort not in per_model:
                            per_model.append(effort)
                    if value:
                        model_efforts[value] = per_model
                error = f"{error}; using local cache" if error else None
            except (OSError, ValueError, TypeError) as exc:
                error = f"Could not read Codex model cache: {exc}"
        if not models and not error:
            error = "Codex returned no models and has no readable local cache."
        return {
            "models": models,
            "source": "codex debug models" if models and binary and not error else "Codex local models cache",
            "source_updated_at": source_at,
            "error": error,
            "effort_options": effort_options,
            "model_efforts": model_efforts,
        }

    def spawn_argv(self, prompt, *, model="", permission_mode="auto",
                   effort="", extra_allowed_tools="", mcp_config_path=None):
        """Codex non-interactive: `codex exec --skip-git-repo-check [-m MODEL] -`.
        Codex reads MCP servers from ~/.codex/config.toml which the
        thread-keeper-setup installer already wires up — no
        per-invocation MCP config file needed. Prompt text is supplied via
        stdin so large autonomous-loop inventories do not hit ARG_MAX.

        `--skip-git-repo-check` is required because `codex exec` refuses to run
        ("Not inside a trusted directory and --skip-git-repo-check was not
        specified") whenever the spawn cwd is not a trusted git worktree. The
        cwd is inherited from the spawning server, so without this flag the
        autonomous loops fail intermittently — depending on where the host
        server happened to launch — while `git`-rooted hosts pass. The child
        is already isolated by the sandbox flag below and by the thread-keeper
        permission model, so the repo-trust gate adds nothing here.

        Code-evolve children need to create branches/commits. Codex's default
        sandbox can write ordinary workspace files but blocks `.git` refs, so
        map Claude's `bypassPermissions` request to Codex's explicit
        no-sandbox flag.

        Codex gives MCP servers only a small default environment, so the
        thread-keeper identity variables in ``CHILD_MCP_ENV_KEYS`` are
        forwarded by name through ``env_vars``.

        The child runs with ``--ignore-user-config`` when the codex build has
        it: only the user's provider/account keys and their thread-keeper
        entry are carried over, so no other MCP server, plugin, or hook starts
        inside an autonomous child. ``enabled_tools`` then exposes exactly the
        granted thread-keeper tools.

        `extra_allowed_tools` is the child's full Claude-style allowlist.
        `codex exec` runs with approval policy "never", so a thread-keeper
        write tool that is not pre-approved fails with "MCP tool call requires
        approval". Every granted `mcp__thread-keeper__*` tool is therefore
        approved for this invocation only, which keeps Codex children in step
        with the loop's declared tool contract instead of the static
        config.toml list.
        """
        bin_path = find_cli_executable("codex")
        if not bin_path:
            return None
        # `--search` is a Codex global flag (it must precede `exec`). Curator
        # requests Claude-style WebSearch/WebFetch capability through the
        # adapter-neutral allowlist; translate that request to Codex's native
        # web-search switch instead of silently launching a research-blind
        # validator.
        requested_tools = {
            item.strip().lower()
            for item in extra_allowed_tools.split(",")
            if item.strip()
        }
        argv = [bin_path]
        if {"websearch", "webfetch"} & requested_tools:
            argv.append("--search")
        argv += ["exec", "--skip-git-repo-check"]
        user_config = _read_toml(self.config_path)
        overrides: list[str] = []
        # Like Claude's --strict-mcp-config: the child gets thread-keeper and
        # nothing else from the user's setup. With the user config loaded,
        # every configured MCP server, plugin (computer use, browser, Drive)
        # and hook started inside autonomous children, including the web
        # researcher that reads untrusted pages.
        if _supports_ignore_user_config(bin_path):
            argv.append("--ignore-user-config")
            for key in _CHILD_CARRIED_CONFIG_KEYS:
                if key in user_config:
                    overrides += _config_overrides(_toml_key(key), user_config[key])
            entry = (user_config.get("mcp_servers") or {}).get("thread-keeper")
            overrides += _thread_keeper_entry_overrides(
                entry if isinstance(entry, dict) else {}
            )
        else:
            for name in (user_config.get("mcp_servers") or {}):
                if name != "thread-keeper":
                    overrides.append(f"mcp_servers.{_toml_key(name)}.enabled=false")
        # Codex launches configured stdio MCP servers from the agent cwd.  A
        # repository checkout can therefore shadow the installed package used
        # by thread-keeper's MCP entry.  Scope safe-path mode to the MCP server
        # only; shell/test Python processes in the child keep normal semantics.
        safepath = 'mcp_servers.thread-keeper.env.PYTHONSAFEPATH="1"'
        if safepath not in overrides:
            overrides.append(safepath)
        # Codex also starts MCP servers with a scrubbed environment, so the
        # child's thread-keeper server would not know it is this child: no
        # forced cid, write origin, or Curator pass, and every report write
        # was refused as unauthorized. Forward those names from the child's
        # own environment; the values never land on argv.
        overrides.append(
            "mcp_servers.thread-keeper.env_vars="
            + json.dumps(list(CHILD_MCP_ENV_KEYS))
        )
        # Expose exactly the granted tools, as --allowedTools does for Claude;
        # approvals alone left every tool the user pre-approved callable.
        granted = _granted_thread_keeper_tools(extra_allowed_tools)
        if "curator_evaluate_skill" in granted or "skill_manage" in granted:
            overrides.append(
                f"mcp_servers.thread-keeper.tool_timeout_sec={CURATOR_CALIPER_TOOL_TIMEOUT_S}"
            )
        overrides.append(
            "mcp_servers.thread-keeper.enabled_tools=" + json.dumps(granted)
        )
        overrides += [
            f'mcp_servers.thread-keeper.tools.{tool}.approval_mode="approve"'
            for tool in granted
        ]
        for override in overrides:
            argv += ["-c", override]
        if model:
            argv += ["-m", model]
        if effort:
            argv += ["-c", f'model_reasoning_effort="{effort}"']
        if permission_mode == "bypassPermissions":
            argv.append("--dangerously-bypass-approvals-and-sandbox")
        else:
            argv += ["--sandbox", "workspace-write"]
        argv.append("-")
        return argv

    def instructions_path(self):
        return self._instructions

    def is_installed(self) -> bool:
        if self.config_path.exists() or self.sessions_dir.exists():
            return True
        return bool(find_cli_executable("codex"))

    # ----- MCP registration ---------------------------------------------
    def register_mcp_server(
        self, name, command, args, env, dry_run=False
    ) -> str:
        block = _serialize_mcp_section(name, command, list(args), dict(env))

        def update(body: str, exists: bool) -> tuple[str, str]:
            if not exists:
                return block, "created"
            # Check if already current (cheap normalization compare).
            already = _parse_toml(body).get("mcp_servers", {}).get(name)
            if isinstance(already, dict):
                want = {"command": command, "args": list(args)}
                if env:
                    want["env"] = dict(env)
                if name == "thread-keeper":
                    want.update(_thread_keeper_tools_config())
                if already == want:
                    return body, "already"
            new_body = _replace_or_append_mcp_block(body, name, block)
            if new_body == body:
                return body, "already"
            return new_body, "updated"

        if dry_run:
            exists = self.config_path.exists()
            body = self.config_path.read_text() if exists else ""
            _, result = update(body, exists)
        else:
            result = mutate_text_file(self.config_path, update)
        if result == "created":
            return ("codex: would create config.toml with mcp section"
                    if dry_run else "codex: created config.toml")
        if result == "already":
            return "codex: already current"
        return "codex: would update config.toml" if dry_run else "codex: updated config.toml"

    def unregister_mcp_server(self, name, dry_run=False) -> str:
        def remove(body: str, exists: bool) -> tuple[str, str]:
            if not exists:
                return body, "nothing"
            new_body = _replace_or_append_mcp_block(body, name, "").rstrip() + "\n"
            if new_body.rstrip() == body.rstrip():
                return body, "missing"
            return new_body, "removed"

        if dry_run:
            exists = self.config_path.exists()
            body = self.config_path.read_text() if exists else ""
            _, result = remove(body, exists)
        else:
            result = mutate_text_file(self.config_path, remove)
        if result == "nothing":
            return "codex: nothing to remove"
        if result == "missing":
            return "codex: not present"
        if dry_run:
            return f"codex: would remove {name}"
        return f"codex: removed {name}"

    # ----- Transcript ingestion -----------------------------------------
    def session_dir(self):
        return self.sessions_dir

    def transcript_files(self) -> list[Path]:
        if not self.sessions_dir.exists():
            return []
        return list(self.sessions_dir.glob("**/rollout-*.jsonl"))

    def iter_messages(self, fp: Path) -> Iterator[NormalizedMessage]:
        sess_id = ""
        forced_session_id = ""
        cwd = ""
        pending: list[NormalizedMessage] = []
        try:
            with fp.open("r", encoding="utf-8", errors="replace") as f:
                for idx, line in enumerate(f, start=1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        env = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    typ = env.get("type")
                    payload = env.get("payload") or {}
                    if typ == "session_meta" and isinstance(payload, dict):
                        sess_id = payload.get("id") or sess_id
                        cwd = payload.get("cwd") or cwd
                        for msg in pending:
                            if sess_id and not forced_session_id:
                                msg.session_id = sess_id
                            if cwd:
                                msg.origin_path = cwd
                        continue
                    if typ != "response_item":
                        continue
                    if not isinstance(payload, dict):
                        continue
                    if payload.get("type") != "message":
                        continue
                    role = payload.get("role")
                    if role == "developer":
                        # Codex injects a developer turn with permission
                        # instructions etc. Skip — not user dialog.
                        continue
                    if role not in ("user", "assistant"):
                        continue
                    text = _extract_text(payload)
                    cid = _forced_cid_from_text(text)
                    if cid and not forced_session_id:
                        forced_session_id = cid
                        for msg in pending:
                            msg.session_id = forced_session_id
                        if cwd:
                            for msg in pending:
                                yield msg
                            pending.clear()
                    # Stable per-line id: use payload.id when present,
                    # else fall back to timestamp plus line index.
                    uuid = (
                        payload.get("id")
                        or f"codex:{fp.name}:{idx}:{env.get('timestamp', '')}"
                    )
                    msg = NormalizedMessage(
                        uuid=uuid,
                        session_id=forced_session_id or sess_id,
                        role=role,
                        content=text,
                        model=payload.get("model") or "",
                        created_at=_ts(env.get("timestamp", "")),
                        raw=payload,
                        origin_path=cwd,
                    )
                    if forced_session_id and cwd:
                        yield msg
                    else:
                        pending.append(msg)
                for msg in pending:
                    yield msg
        except OSError:
            return

    def iter_skill_signals(self, fp: Path) -> list:
        from ..skill_signals import codex_rollout_signals

        try:
            with fp.open("r", encoding="utf-8", errors="replace") as f:
                return list(codex_rollout_signals(f, _ts, _forced_cid_from_text))
        except OSError:
            return []

    def project_label(self, fp: Path) -> str:
        # rollout files are in YYYY/MM/DD subdirs — use the parent of
        # parent (year/month) for a coarse but meaningful label.
        return f"codex-{fp.parent.parent.parent.name}"  # year


ADAPTER = CodexAdapter()
