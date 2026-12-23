"""Paths, env-driven defaults, semantic-search availability flag.
Imported wherever a constant or config is needed; cheap to import.

All configuration is read from ~/.threadkeeper/.env (or the file at
THREADKEEPER_ENV_FILE) via pydantic-settings. Real environment variables
override .env values, which override field defaults. The daemon host is
spawned without the inherited variables the .env file sets (host._host_env),
so that file decides them there.

Nested spawn config uses double-underscore notation:
  THREADKEEPER_SPAWN__DEFAULT=claude
  THREADKEEPER_SPAWN__LOOP__SHADOW_OBSERVER=codex
  THREADKEEPER_SPAWN__LOOP__CURATOR=agy
  THREADKEEPER_SPAWN__MODEL__CLAUDE=sonnet
"""
from __future__ import annotations

import importlib.util
import logging
import os
from pathlib import Path
from typing import Annotated, Optional

from pydantic import AliasChoices, BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from .permissions import harden_storage_paths
from .storage import normalize_profile

logger = logging.getLogger(__name__)

CURATOR_CALIPER_ATTEMPT_TIMEOUT_S = 75
CURATOR_CALIPER_ARM_TIMEOUT_S = 300
CURATOR_CALIPER_CLEANUP_TIMEOUT_S = 10
CURATOR_CALIPER_TOOL_TIMEOUT_S = 4 * (
    CURATOR_CALIPER_ARM_TIMEOUT_S + CURATOR_CALIPER_CLEANUP_TIMEOUT_S
) + 30

# These immutable Hugging Face commits identify the two artifacts used by the
# default embedding backends.  FastEmbed consumes Qdrant's optimized ONNX port;
# sentence-transformers consumes the upstream model repository, so the commits
# necessarily differ even though both expose the same logical model.
DEFAULT_FASTEMBED_EMBED_REVISION = "faf4aa4225822f3bc6376869cb1164e8e3feedd0"
DEFAULT_SENTENCE_TRANSFORMERS_EMBED_REVISION = (
    "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
)

# ── env-file path resolved at module load so THREADKEEPER_ENV_FILE override works ──
_ENV_FILE: str = os.environ.get(
    "THREADKEEPER_ENV_FILE",
    str(Path("~/.threadkeeper/.env").expanduser()),
)


# ── Nested spawn config ──────────────────────────────────────────────────────

class SpawnSettings(BaseModel):
    """Spawn routing config. All keys are lowercased (case_sensitive=False)."""

    default: str = ""           # "" = no pin -> resolve_agent uses the active CLI
    loop: dict[str, str] = {}   # role -> cli
    model: dict[str, str] = {}  # cli/role -> model
    effort: dict[str, str] = {}  # cli/role -> reasoning effort


# ── Main Settings class ──────────────────────────────────────────────────────

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="THREADKEEPER_",
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    # ── Paths ────────────────────────────────────────────────────────────────
    # env: THREADKEEPER_DB (not THREADKEEPER_DB_PATH — old key is "THREADKEEPER_DB")
    db: Path = Field(
        default=Path("~/.threadkeeper/db.sqlite"),
        validation_alias=AliasChoices("THREADKEEPER_DB", "db"),
    )
    # The default stays ordinary SQLite. SQLCipher is an explicit opt-in; its
    # key is looked up by threadkeeper.storage in the OS secret store and is
    # never read from this settings object, a config file, or process args.
    storage_profile: str = "sqlite"
    # Unprefixed env names — bypass prefix via AliasChoices
    claude_skills_dir: Path = Field(
        default=Path("~/.claude/skills"),
        validation_alias=AliasChoices(
            "CLAUDE_SKILLS_DIR", "THREADKEEPER_CLAUDE_SKILLS_DIR", "claude_skills_dir"
        ),
    )
    claude_projects_dir: Path = Field(
        default=Path("~/.claude/projects"),
        validation_alias=AliasChoices(
            "CLAUDE_PROJECTS_DIR",
            "THREADKEEPER_CLAUDE_PROJECTS_DIR",
            "claude_projects_dir",
        ),
    )
    task_log_dir: Path = Field(default=Path("~/.threadkeeper/tasks"))

    # ── MCP tool surface ─────────────────────────────────────────────────────
    # Profiles are resolved once while the server starts. Restart the server
    # after changing these values so its advertised registry stays stable.
    tool_profile: str = "full"
    tool_include: str = ""
    tool_exclude: str = ""
    # Internal child constraint emitted by spawn(); it only ever narrows the
    # profile selection and is intentionally not part of setup guidance.
    tool_parent_allowlist: str = ""
    child_tool_profile: str = ""

    # ── Embeddings ───────────────────────────────────────────────────────────
    # env: THREADKEEPER_EMBED_MODEL (field name: embed_model → EMBED_MODEL_NAME)
    embed_model: str = Field(
        default="paraphrase-multilingual-MiniLM-L12-v2",
        validation_alias=AliasChoices("THREADKEEPER_EMBED_MODEL", "embed_model"),
    )
    embed_backend: str = "onnx"
    # Empty selects the backend-specific immutable default below. Supplying a
    # value overrides that pin, which is deliberate model-space migration work.
    embed_revision: str = Field(
        default="",
        validation_alias=AliasChoices(
            "THREADKEEPER_EMBED_REVISION", "embed_revision"
        ),
    )
    # Optional explicit identity for an LLM that synthesizes durable memory.
    # Empty values preserve the active client/model resolution and are recorded
    # as "unknown" only when that host cannot expose a model identifier.
    writer_provider: str = ""
    writer_model: str = ""
    writer_revision: str = ""
    # Refuse network access when the required snapshot should already be in the
    # Hugging Face cache. This is useful for deterministic/offline CI and
    # air-gapped deployments.
    embed_local_files_only: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "THREADKEEPER_EMBED_LOCAL_FILES_ONLY", "embed_local_files_only"
        ),
    )
    # Keep model snapshots in a durable cache instead of FastEmbed's temporary
    # default. CI can override this with a workspace cache that survives tests'
    # isolated HOME directories.
    embed_cache_dir: Path = Field(
        default=Path("~/.cache/huggingface/hub"),
        validation_alias=AliasChoices(
            "THREADKEEPER_EMBED_CACHE_DIR", "embed_cache_dir"
        ),
    )
    # Vector width the vec0 (`notes_vec`/`dialog_vec`) tables are CREATEd with.
    # Defaults to 384 (paraphrase-multilingual-MiniLM-L12-v2). When swapping in
    # a model of a different dimension via THREADKEEPER_EMBED_MODEL, set this to
    # the new width AND drop & recreate the *_vec tables, otherwise every vec0
    # insert mismatches FLOAT[384] and the fast KNN path silently goes dead (the
    # failed insert keeps the BLOB fallback). See embeddings._vec_dim_ok, which
    # warns loudly on a width mismatch instead of swallowing it.
    embed_dim: int = Field(
        default=384,
        validation_alias=AliasChoices("THREADKEEPER_EMBED_DIM", "embed_dim"),
    )
    no_embeddings: bool = False

    # ── Client / process identity ────────────────────────────────────────────
    client: str = Field(
        default="claude",
        validation_alias=AliasChoices("THREADKEEPER_CLIENT", "client"),
    )
    write_origin: str = "foreground"
    spawned_child: bool = False
    # Opt-in OTLP/HTTP tracing. The endpoint stays empty by default, so no
    # trace worker or network traffic exists unless both values are configured.
    otel_enabled: bool = False
    otel_endpoint: str = ""
    otel_export_timeout_s: float = Field(default=2.0, ge=0.1, le=30.0)
    otel_export_queue_size: int = Field(default=256, ge=1, le=2048)
    # Hard kill-switch for every background daemon (memory_guard, spawn_budget,
    # search_proxy, ingest, skill_watcher, shadow_review, ...). Independent of
    # each daemon's poll/interval knob so flipping one of those back on (e.g. a
    # test monkeypatching MEMORY_GUARD_POLL_S to exercise status output) cannot
    # accidentally spin up a live thread. Tests set THREADKEEPER_DISABLE_BG_DAEMONS=1.
    disable_bg_daemons: bool = False
    menubar_auto_launch: bool = True

    # ── Auto-update daemon ──────────────────────────────────────────────────
    auto_update_interval_s: float = 86400.0
    auto_update_restart: bool = True
    auto_update_timeout_s: int = 600
    # Post-update setup mode:
    #   check (default) -> run thread-keeper-setup --dry-run and record whether
    #                      CLI config rewrites would be needed, but do not write
    #   apply           -> run the full installer after updates
    #   skip            -> do not run setup from auto-update at all
    auto_update_setup: str = "check"
    auto_update_verify_provenance: bool = True
    auto_update_pypi_base_url: str = "https://pypi.org"
    auto_update_expected_publisher_repository: str = "po4erk91/thread-keeper"
    auto_update_expected_publisher_workflow: str = "publish.yml"
    auto_update_expected_publisher_environment: str = "pypi"

    # ── Phase 1: daemon-host + thin servers (ON by default) ──
    # One elected headless host per machine owns the background loops, the
    # warm embedding model, and the embed socket; per-session servers run
    # thin. THREADKEEPER_DAEMON_HOST=0 reverts to the legacy per-process
    # daemon threads.
    daemon_host: bool = True               # THREADKEEPER_DAEMON_HOST
    role: str = "server"                   # THREADKEEPER_ROLE: server | host
    host_sock: str = ""                    # "" -> <db dir>/host.sock
    host_heartbeat_ttl_s: float = 120.0
    # Heartbeat staleness beyond which a still-alive lock-holding host is
    # treated as wedged and SIGTERM/SIGKILL-recovered (issue #223). Must be
    # comfortably larger than the TTL so transient DB contention never kills
    # a healthy host; 0 disables the kill path (legacy spawn-only behavior).
    host_wedge_kill_after_s: float = 600.0
    thin_embed_fallback: str = "fts"       # fts | local

    # ── Skill update daemon ─────────────────────────────────────────────────
    # Twice weekly by default. It syncs installed skills across known CLI roots
    # and can update GitHub-backed skills from configured source roots.
    skill_update_interval_s: float = 7 * 86400 / 2
    skill_update_timeout_s: int = 300
    # Comma-separated specs: owner/repo@ref:path/to/skills/root. The default
    # covers Codex's curated skill installer source; exact source metadata in a
    # skill directory is always honored even when this list is empty.
    skill_update_sources: str = "openai/skills@main:skills/.curated"
    skill_update_infer_sources: bool = True
    # Safety default: an untracked local skill that merely shares an upstream
    # name is adopted only when its tree already matches that upstream. Set this
    # to 1 to let the daemon overwrite inferred, untracked older copies.
    skill_update_allow_untracked_overwrite: bool = False

    # ── Hot-config reload (config_watcher daemon) ────────────────────────────
    # Poll interval for the watcher that re-reads ~/.claude/settings.json and
    # hot-reloads threadkeeper config in-process (no Claude Code restart). The
    # poll is a single mtime stat — cheap, so it defaults ON. 0 = off.
    config_watch_interval_s: float = 2.0
    # Override the watched file. "" => the host CLI's settings.json
    # (~/.claude/settings.json). Tests point this at a tmp file.
    config_watch_path: str = ""

    # ── Daemon thread supervision ──────────────────────────────────────────
    # The host checks enabled loop threads on this cadence and restarts a
    # thread that exited.  0 leaves reporting available but disables restart.
    daemon_supervisor_interval_s: float = 30.0
    # A live thread that has not completed a non-"*_running" pass for this
    # many configured intervals is reported as stale.  This is observability,
    # not a kill/restart threshold: a legitimately long child remains intact.
    daemon_stale_intervals: int = 3

    # ── Ingest ───────────────────────────────────────────────────────────────
    # env: THREADKEEPER_INGEST_CAP (not INGEST_CAP_PER_CALL)
    ingest_cap: int = Field(
        default=50,
        validation_alias=AliasChoices("THREADKEEPER_INGEST_CAP", "ingest_cap"),
    )
    ingest_interval_s: float = 3.0
    # env: THREADKEEPER_INGEST_WINDOW_S (not INGEST_RECENT_WINDOW_S)
    ingest_window_s: int = Field(
        default=600,
        validation_alias=AliasChoices(
            "THREADKEEPER_INGEST_WINDOW_S", "ingest_window_s"
        ),
    )
    # Comma- or newline-separated project/CWD globs that ingest must skip
    # before any dialog, FTS, vector, or learning-loop write occurs.
    ingest_deny_globs: str = ""
    ingest_denylist_file: Path = Field(
        default=Path("~/.threadkeeper/ingest_denylist.txt"),
        validation_alias=AliasChoices(
            "THREADKEEPER_INGEST_DENYLIST_FILE", "ingest_denylist_file"
        ),
    )
    redact_dialog_secrets: bool = True
    # Hermes sessions by `sessions.source`: whole conversations, or only the
    # outcome. An empty env value means "use the default"; "none" clears a list.
    hermes_dialog_sources: Annotated[list[str], NoDecode] = [
        "desktop", "telegram", "tui",
    ]
    hermes_summary_sources: Annotated[list[str], NoDecode] = []
    hermes_summary_min_chars: int = 200

    # ── SQLite retention / compaction ────────────────────────────────────────
    # Destructive table retention defaults OFF for non-task tables: 0 means
    # keep forever. Completed task rows use the spawn-task retention knobs below.
    retention_interval_s: float = 0.0
    dialog_retention_days: float = 0.0
    signal_retention_days: float = 0.0
    events_retention_days: float = 0.0
    probe_result_retention_days: float = 0.0
    retention_wal_checkpoint: bool = False
    retention_vacuum_after_rows: int = 0

    # ── Identity / session ───────────────────────────────────────────────────
    self_cid_ttl_s: float = 5.0

    # ── Nudges / brief ───────────────────────────────────────────────────────
    memory_nudge_interval: int = 10
    skill_nudge_interval: int = 10
    brief_lean: bool = False
    brief_no_thread_nudge: bool = False

    # ── Spawn budget ─────────────────────────────────────────────────────────
    spawn_budget_mb: int = 3072
    spawn_estimate_slim_mb: int = 500
    spawn_estimate_full_mb: int = 1500
    spawn_budget_poll_s: float = 10.0
    # Optional spend guardrails for spawned children. 0 = disabled (default,
    # preserving existing behavior). The admission path compares recorded
    # spend/tokens over the last 24h against these ceilings before starting a
    # new child.
    spawn_token_budget: int = 0
    spawn_cost_budget_usd: float = 0.0
    # Wall-clock backstop for visible (pid=0) children: a Terminal-launched
    # row whose process can't be resolved from its cid is marked ended once it
    # outlives this, so an unresolvable row can't pin budget capacity forever
    # (#64). 0 disables the reaper.
    spawn_visible_ttl_s: float = 3600.0
    # Retention for completed spawn task rows. `consolidate()` prunes ended
    # rows outside BOTH protections: newer than this age and among the newest
    # N ended rows. Live rows (ended_at IS NULL) are never pruned. Set either
    # knob to 0 to disable that protection; set both to 0 to disable row
    # pruning while still allowing orphan spool-file cleanup.
    task_retention_days: int = 30
    task_retention_count: int = 1000
    # Wall-clock lifetime cap for any spawned child (#80). A child that hangs
    # while still alive — a wedged WebFetch/gh/git, an agent loop that never
    # converges, a prompt that never arrives — would otherwise stall its loop's
    # single-flight slot and burn tokens forever. The budget daemon first marks
    # the row of a pid>0 child that has outlived this as ended with
    # return_code 124 (the timeout(1) convention) so the loop's single-flight
    # releases, then SIGTERMs it and SIGKILLs it after SPAWN_KILL_GRACE_S. Generous
    # default so legitimate long runs aren't cut; 0 disables (no surprise kills
    # on upgrade).
    spawn_max_runtime_s: float = 3600.0
    # Grace between the SIGTERM and the SIGKILL of a timed-out child (#80).
    spawn_kill_grace_s: float = 10.0
    # Immediate recovery for watchdog-killed children. A positive limit means
    # each timeout chain is re-spawned up to this many times with a continuation
    # prompt. 0 disables retry; keep a cap so a pathological task cannot loop
    # forever and burn CPU/tokens.
    spawn_timeout_retry_limit: int = 3
    spawn_timeout_retry_delay_s: float = 0.0

    # ── Memory guard ─────────────────────────────────────────────────────────
    memory_guard_poll_s: float = 30.0
    memory_guard_warn_mb: int = 1536
    memory_guard_kill_mb: int = 3072
    memory_guard_agg_warn_mb: int = 2048
    memory_guard_agg_kill_mb: int = 3072
    memory_guard_reclaim_mb: int = 1024
    memory_guard_target_servers: int = 1
    memory_guard_retire_idle_s: int = 900
    memory_guard_retire_live: bool = False
    memory_guard_notify: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "THREADKEEPER_MEMORY_GUARD_NOTIFY", "memory_guard_notify"
        ),
    )
    memory_guard_cooldown_s: int = 300
    # Reclaim guard: skip unloading the embedding model when it was used
    # within this window. An active ingester lazily reloads the model seconds
    # after an unload, so trimming a hot model is net-negative (fresh copy
    # resident while the freed arenas are still mapped). 0 disables the guard.
    memory_guard_embed_hot_s: float = 300.0

    # ── Notifier (issue #257) ────────────────────────────────────────────────
    # Surfaces silent background-loop degradation (a loop couldn't bring up its
    # model/CLI — credits/limits exhausted, auth expired, binary missing, spawn
    # timeout, or a spawned child died) and, optionally, skill/lesson
    # materialization. Off by default: notify_poll_s=0 disables the daemon.
    notify_poll_s: float = 0.0            # daemon tick; 0 = notifier off
    notify_loop_failure: bool = True      # alert when a loop fails to run
    notify_skill_materialized: bool = False
    notify_lesson: bool = False
    notify_channel: str = "macos,log"     # comma list: macos, log (webhook: TODO)
    notify_failure_cooldown_s: int = 3600  # min seconds between repeats of one loop's failure

    # ── Auto-review ──────────────────────────────────────────────────────────
    auto_review: bool = Field(
        default=False,
        validation_alias=AliasChoices("THREADKEEPER_AUTO_REVIEW", "auto_review"),
    )

    # ── Cross-provider memory egress (issue #74) ─────────────────────────────
    # Which sensitivity classes may render into a brief() consumed by a
    # third-party LLM vendor. Personal-class memory (verbatim quotes + dialectic
    # user-model) egresses to whatever vendor backs the active/spawned CLI.
    #   all          (default) — current behavior, no gating, egress everywhere
    #   same-vendor  — personal renders only for the native vendor (Anthropic /
    #                  Claude); omitted for OpenAI / Google / Microsoft
    #   work-only    — personal never renders, for any vendor
    # Unknown values normalize to `all` (fail-open — don't regress the product).
    memory_egress: str = Field(
        default="all",
        validation_alias=AliasChoices("THREADKEEPER_MEMORY_EGRESS", "memory_egress"),
    )

    # ── Shadow review daemon ─────────────────────────────────────────────────
    shadow_review_interval_s: float = 0.0
    shadow_review_window_s: int = 900
    shadow_review_min_chars: int = 500
    # Age-flush for the accumulating shadow window: a below-min-chars window
    # is retried (cursor kept) until its oldest eligible message is this old,
    # then reviewed anyway so sparse dialog is never silently dropped.
    # 0 = never flush (accumulate until min_chars).
    shadow_review_flush_age_s: float = 21600.0
    # Rendered dialog characters one shadow window may carry. A backlog stops
    # here and the cursor stays on the last included turn, so the next pass
    # takes the rest; it keeps the prompt well under CLI input limits.
    shadow_review_max_chars: int = Field(default=300_000, ge=10_000)

    # ── Curator daemon ───────────────────────────────────────────────────────
    # Deep library audit every three days by default. The pass snapshots before
    # mutation and can be disabled explicitly with interval 0.
    curator_interval_s: float = 259_200.0
    curator_min_lessons: int = 3
    # A dense lesson subtopic is eligible for promotion once this many lessons
    # share the same pair of meaningful title terms.
    curator_promotion_min_lessons: int = 3
    # THREADKEEPER_CURATOR_REPORTS_DIR — default is relative to db dir; computed post-init
    curator_reports_dir: Optional[Path] = None
    # Destructive-by-default: once the curator daemon is enabled
    # (curator_interval_s > 0) the child writes its REPORT, then applies its own
    # PATCH/PRUNE/CONSOLIDATE directly. Set THREADKEEPER_CURATOR_DESTRUCTIVE=0
    # for advisory REPORT-only. [PROTECTED] (foreground/user/pinned/validated)
    # entries are never mutated regardless.
    curator_destructive: bool = True
    # Optional explicit authority for a snapshotted Curator pass to repair,
    # merge, or delete foreground-authored skills. Off by default globally;
    # users who want full autonomous consolidation opt in deliberately.
    curator_manage_foreground_skills: bool = False
    # External web research never receives Curator inventory by default. Set
    # this explicit operator consent to allow a separate, brief-only web
    # researcher to look up the fixed public compatibility topics.
    curator_web_research: bool = False
    curator_caliper_dir: Optional[Path] = None
    curator_caliper_model: str = ""
    # Keep the last N destructive curator snapshots under
    # CURATOR_REPORTS_DIR/snapshots. The current pass is always retained, so
    # values below 1 behave as 1.
    curator_snapshot_retention: int = 10
    # Recovery artifacts for destructive curator operations. Lesson prune and
    # skill delete capture full pre-images under <db dir>/curator/trash before
    # mutating; this TTL bounds disk growth.
    curator_trash_ttl_days: int = 30
    # Server-side admission limit shared by every destructive child batch in
    # one curator pass. 0 disables curator lesson/skill deletes for that pass;
    # foreground deletes are never subject to this limit. Only the verifier
    # deletes, after failing to refute the proposal, inside a snapshotted pass.
    curator_max_destructive_per_pass: int = 30
    # Terminal Curator/Evolve workflow output can include frozen memory bodies.
    # Age and count each protect recent artifacts; setting both to zero disables
    # workflow pruning.
    workflow_retention_days: float = 30.0
    workflow_retention_count: int = 100
    # Maximum curator child batches that may be live at once. Spawn itself
    # still makes the atomic global RSS-budget decision; this cap keeps one
    # pass from racing a burst of asynchronous launches against that budget.
    curator_max_concurrent_batches: int = Field(default=1, ge=1)
    # While a pass is incomplete, wake often enough to reconcile child exits
    # and refill only failed/missing batch slots instead of waiting a full
    # curator interval. The normal interval applies again once it is endorsed.
    curator_batch_poll_s: float = Field(default=60.0, ge=1.0)
    # ── Extract daemon ───────────────────────────────────────────────────────
    extract_interval_s: float = 0.0
    extract_window_min: int = 30

    # ── Candidate reviewer daemon ─────────────────────────────────────────────
    candidate_review_interval_s: float = 0.0
    candidate_review_min: int = 3
    # Age-flush for the review threshold: an undersized pending queue is still
    # reviewed once its oldest candidate is this old, so a trickle of signal
    # is not starved by the min-count gate. 0 = threshold only.
    candidate_review_flush_age_s: float = 259200.0
    # Most pending candidates one reviewer child receives. The rest stay
    # pending for the next pass, so a backlog cannot grow the prompt without
    # bound (#24).
    candidate_review_batch_size: int = Field(default=40, ge=1)
    # A lesson whose rule is observed broken this many times inside the window
    # is memory-insufficient: recommend an active guard (hook) instead (#228).
    lesson_violation_threshold: int = Field(default=3, ge=1)
    lesson_violation_window_days: int = Field(default=90, ge=1)
    # The lesson index is loaded into every session, so it lists a lesson only
    # while it is new or was opened within this many days. 0 lists them all.
    lesson_index_idle_days: int = Field(default=60, ge=0)
    learning_loop_skill_create_limit: int = 2
    # ── Skill quality gates ──────────────────────────────────────────────────
    # Master switch for the write-time skill quality gates below (template,
    # history noise, wikilinks, duplicates, repetition, patch evidence).
    skill_quality_gates: bool = True
    # Cosine similarity (name + description) at which a new skill is refused
    # as a duplicate of an installed one. Real near-duplicates scored 0.55-0.78.
    skill_duplicate_threshold: float = Field(default=0.62, ge=0.0, le=1.0)
    # Rarity-weighted word similarity at which a new skill or reference file
    # is refused as a restatement of a stored lesson (0 = off). Restated
    # lessons scored 0.24-0.30; unrelated new skills 0.16-0.18.
    skill_lesson_overlap_threshold: float = Field(default=0.22, ge=0.0, le=1.0)
    # Comma-separated project names. A shared skill may not mention them;
    # a project skill passes project=<name> and names it in its description.
    skill_project_terms: str = ""
    # Distinct sessions (or days) a topic must appear in before a new skill.
    skill_create_min_sessions: int = Field(default=2, ge=1)
    # Patches allowed to a skill that has no recorded use since its last patch.
    skill_patch_cap_without_use: int = Field(default=2, ge=0)
    # 'propose' queues session-agent skill writes for review like background
    # writes; 'direct' applies them at once after the same quality gates.
    session_skill_writes: str = "propose"
    # Active production skills thread-keeper keeps. Above it, loop writers may
    # not create and the aging pass stales the lowest-contribution loop skills.
    skill_active_cap: int = Field(default=100, ge=0)
    # Corrections (plus 'wrong' outcomes) after which a used skill is retired
    # when they outnumber its clean uses.
    skill_retire_min_harmful: int = Field(default=3, ge=1)
    # Run Caliper's with/without-skill check on new loop skills during the
    # Curator verifier pass and retire those the model already handles.
    skill_value_check: bool = False
    # Pre-publication replay is separate from Curator's retrospective retirement policy.
    skill_history_gate: bool = True
    # Every Nth candidate-review pass carries known-bad canary candidates.
    candidate_review_canary_every: int = Field(default=5, ge=0)

    # ── Probe daemon ─────────────────────────────────────────────────────────
    probe_interval_s: float = 0.0
    probe_cooldown_s: int = 7 * 86400  # one week

    # ── Judge panel ──────────────────────────────────────────────────────────
    panel_size: int = 3
    panel_roles: list[str] = ["skeptic", "critic", "generator"]
    panel_require_skeptic: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "THREADKEEPER_PANEL_REQUIRE_SKEPTIC", "panel_require_skeptic"
        ),
    )
    panel_vote_weight: float = 1.0
    panel_model: str = ""
    panel_effort: str = ""

    # ── Evolve review daemon ──────────────────────────────────────────────────
    evolve_review_interval_s: float = 0.0
    evolve_review_min: int = 2
    # Maximum open, not-yet-applied roadmap issues allowed before the
    # privileged reviewer audit is withheld. 0 opts out of the governor.
    evolve_review_backlog_max: int = Field(default=25, ge=0)

    # ── Evolve applier daemon ─────────────────────────────────────────────────
    # Periodically picks the top promoted+unapplied evolve suggestion and fires
    # evolve_apply (spawns a child that implements it + opens a PR). 0 = off.
    evolve_apply_interval_s: float = 0.0
    # Land your own PRs: the parent squash-merges an open non-draft PR authored
    # by the account `gh` acts as once GitHub reports it up to date with
    # required checks green, and updates one that fell behind. Other accounts'
    # PRs are never touched. 0 = a human merges every PR.
    evolve_autoland: bool = True
    # Absolute path to the thread-keeper git checkout the evolve reviewer and
    # applier operate on (branch, run tests, open PRs against). Empty => resolve
    # automatically: the package's parent dir when it is itself a checkout (the
    # editable-from-checkout install.sh), else a managed checkout under the DB
    # dir that is auto-cloned on first use (PyPI/site-packages installs). Set
    # this to pin an explicit checkout and skip auto-provisioning.
    evolve_repo_root: str = ""
    # Auto-provision (git clone + .venv with test deps) a managed checkout when
    # thread-keeper is installed without a source tree. ON by default so the
    # evolve loops work out of the box; set 0/false to disable — then the loops
    # require an editable install or an explicit EVOLVE_REPO_ROOT.
    evolve_auto_clone: bool = True
    # Canonical repo the managed checkout is cloned from. The mutable branch is
    # used only to retrieve the immutable commit below; managed code always
    # checks out and executes that exact commit.
    evolve_repo_url: str = "https://github.com/po4erk91/thread-keeper"
    evolve_repo_branch: str = "main"
    # Immutable commit allowed to execute in an auto-managed checkout. Bump
    # this with a reviewed release; never follow a moving branch tip here.
    evolve_repo_commit: str = "3580726833b6a3d7ed872aa2bc5512552ca94532"
    # Fail before a managed clone / its heavyweight semantic+dev venv can
    # consume the last free space on a host. 0 deliberately disables the
    # guard for constrained test or operator-managed environments.
    evolve_repo_min_free_bytes: int = Field(default=5 * 1024 ** 3, ge=0)
    # A provisioning winner can spend many minutes in pip. Never leave a
    # foreground MCP call blocked behind that work indefinitely.
    evolve_repo_provision_lock_timeout_s: float = Field(default=5.0, ge=0)
    # After posting a roadmap-issue claim comment, wait this long, re-fetch
    # comments, and retract our claim if another host raced us. Cross-host
    # TOCTOU guard. Set to 0 in tests to skip the wait.
    roadmap_claim_race_window_s: float = 3.0
    # Author-trust gate for autonomous GitHub-issue pickup (issue #63). This
    # repo is public, so any account can open an issue whose body is then
    # injected into a permission-bypassing implementer child. Auto-pickup is
    # limited to issues whose GitHub author association is in this set;
    # everything else needs explicit human promotion (a trust label below, or
    # invoking the applier on the exact issue number). CSV string or list.
    # NoDecode: keep a raw env string out of pydantic-settings' JSON decoder so
    # the CSV validator below handles it.
    evolve_trusted_author_associations: Annotated[list[str], NoDecode] = [
        "OWNER", "MEMBER", "COLLABORATOR",
    ]
    # Optional GitHub logins for automation that may post roadmap claim
    # comments without a maintainer-level repository association. Empty by
    # default: a public marker is never sufficient proof of ownership.
    evolve_claim_automation_actors: Annotated[list[str], NoDecode] = []
    # Optional escape hatch for the author gate: issues carrying any of these
    # labels are eligible for auto-pickup regardless of author association. On
    # a public repo only collaborators can apply labels, so a trust label is
    # itself a maintainer endorsement. Empty by default — association is the
    # sole gate. CSV string or list.
    evolve_trust_labels: Annotated[list[str], NoDecode] = []
    # Label denylist for autonomous roadmap-issue pickup (#50). These labels
    # mean "not safe/suitable for an unsupervised permission-bypassing
    # implementer" even when the issue otherwise sorts into the roadmap queue.
    # Exact issue-number invocation still reports the label skip instead of
    # silently switching tasks. CSV string or list; set to "off" to clear.
    evolve_apply_skip_labels: Annotated[list[str], NoDecode] = [
        "blocked", "needs-design", "wontfix", "question", "discussion",
        "help wanted",
    ]
    # Poison-issue guard for the evolve applier. After an implementer child is
    # spawned for a roadmap issue but no PR results, the issue stays selectable
    # once its 24h claim TTL lapses. Without a cap that re-spawns a costly
    # bypassPermissions child every ~24h forever. So each spawn records an
    # attempt; an escalating backoff (base * 2^(attempts-1)) defers re-selection,
    # and after this many attempts the issue is dead-lettered: a `blocked` label
    # is applied and it drops out of auto-selection until a human intervenes.
    roadmap_issue_max_attempts: int = 3
    # Base backoff window after the first failed attempt (seconds). The window
    # doubles per attempt. Default 2 days so it always exceeds the 24h claim TTL.
    roadmap_issue_backoff_base_s: float = 172800.0

    # ── Thread janitor daemon ─────────────────────────────────────────────────
    thread_janitor_interval_s: float = 0.0
    thread_idle_close_days: float = 1.0

    # ── Dialectic auto-feed daemons ───────────────────────────────────────────
    dialectic_mine_interval_s: float = 0.0
    dialectic_validate_interval_s: float = 0.0
    dialectic_validate_min: int = 5
    # Age-flush for the validate threshold: an undersized observation buffer
    # is still validated once its oldest eligible row is this old, so a lone
    # strong signal cannot age out to the 30-day stale skip unvalidated.
    # 0 = threshold only.
    dialectic_validate_flush_age_s: float = 259200.0
    dialectic_validate_batch_size: int = 50
    dialectic_max_new_claims: int = 3
    # How many times a claimed observation may be requeued (validator child
    # exited without resolving it) before it is terminally skipped as poison.
    # 0 disables the cap (pre-cap behavior: unlimited respawns).
    dialectic_obs_max_requeues: int = 3

    # ── Proposal reviewer daemon ─────────────────────────────────────────────
    # Decides the queue of proposed memory writes: an independent verifier
    # judges each proposal and this process applies the verdicts. A child is
    # launched only while proposals are pending. 0 disables the loop;
    # proposals then wait for memory_proposal_decide.
    proposal_review_interval_s: float = 900.0
    # Most pending proposals (oldest first) one verifier child receives.
    proposal_review_batch_size: int = Field(default=20, ge=1, le=50)

    # ── Model router daemon ──────────────────────────────────────────────────
    # Weekly CLI/model/effort routing for roles set to `auto`. 0 disables the
    # loop, and `auto` then keeps its pre-router meaning (follow active CLI).
    model_router_interval_s: float = 604800.0
    model_router_fallback_cli: str = "codex"
    model_router_fallback_model: str = "gpt-6.1-sol"
    model_router_fallback_effort: str = "xhigh"

    # ── Cross-machine sync (feature-gated; off until re-id migration ran) ──────
    # Symmetric P2P anti-entropy replication of the memory tables across a
    # user's machines. All default OFF: sync stays dormant until the operator
    # runs `tk-sync-migrate` (which sets sync_state.sync_schema_version) AND
    # configures peers + a listen address. See docs/sync.md.
    sync_interval_s: float = 0.0          # daemon tick; 0 = sync daemon off
    # Seconds the client waits for one peer request. A first reconcile ships
    # the whole store in one request, so raise it for that run on a large one.
    sync_timeout_s: float = 30.0
    sync_peers: str = ""                  # CSV of peer base URLs (host:port)
    sync_listen: str = ""                 # local listen "host:port"; "" = no server
    sync_token: str = ""                  # shared bearer token for peer auth
    # The DB replicates full private transcripts, so the server refuses to bind a
    # wildcard/public address (0.0.0.0, ::, a public IP, or an unresolvable host)
    # by default. Set true to override — only behind your own network controls.
    sync_allow_public_bind: bool = False

    # ── Nested spawn config ───────────────────────────────────────────────────
    spawn: SpawnSettings = SpawnSettings()

    # ── Validators ───────────────────────────────────────────────────────────

    @field_validator(
        "db",
        "claude_skills_dir",
        "claude_projects_dir",
        "task_log_dir",
        "embed_cache_dir",
        mode="after",
    )
    @classmethod
    def _expand_path(cls, p: Path) -> Path:
        return p.expanduser()

    @field_validator("storage_profile")
    @classmethod
    def _normalize_storage_profile(cls, value: str) -> str:
        return normalize_profile(value)

    @field_validator("curator_reports_dir", mode="before")
    @classmethod
    def _parse_curator_dir(cls, v):
        if v is None:
            return None
        return Path(str(v)).expanduser()

    @field_validator("embed_backend", mode="after")
    @classmethod
    def _normalize_backend(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("memory_egress", mode="after")
    @classmethod
    def _normalize_egress(cls, v: str) -> str:
        # Light tidy only (lower/strip); canonicalization + alias mapping +
        # fail-open fallback live in egress.normalize_policy so the policy
        # vocabulary has a single owner and config stays import-cycle free.
        return v.strip().lower()

    @field_validator("auto_update_setup", mode="after")
    @classmethod
    def _normalize_auto_update_setup(cls, v: str) -> str:
        value = str(v).strip().lower()
        aliases = {
            "1": "apply",
            "true": "apply",
            "yes": "apply",
            "on": "apply",
            "0": "skip",
            "false": "skip",
            "no": "skip",
            "off": "skip",
            "disabled": "skip",
            "dry-run": "check",
            "dry_run": "check",
        }
        value = aliases.get(value, value)
        if value not in {"check", "apply", "skip"}:
            raise ValueError(
                "auto_update_setup must be one of: check, apply, skip"
            )
        return value

    @field_validator("panel_roles", mode="before")
    @classmethod
    def _parse_panel_roles(cls, v):
        """Accept comma-separated string or list."""
        if isinstance(v, str):
            return [r.strip() for r in v.split(",") if r.strip()]
        return v

    @field_validator("evolve_trusted_author_associations", mode="before")
    @classmethod
    def _parse_trusted_assocs(cls, v):
        """Accept CSV string or list; normalize to UPPER (GitHub's casing)."""
        if isinstance(v, str):
            v = [a for a in v.split(",")]
        return [str(a).strip().upper() for a in (v or []) if str(a).strip()]

    @field_validator("evolve_claim_automation_actors", mode="before")
    @classmethod
    def _parse_claim_automation_actors(cls, v):
        """Accept CSV string or list; normalize GitHub logins to lower."""
        if isinstance(v, str):
            v = [a for a in v.split(",")]
        return [str(a).strip().lower() for a in (v or []) if str(a).strip()]

    @field_validator("evolve_trust_labels", mode="before")
    @classmethod
    def _parse_trust_labels(cls, v):
        """Accept CSV string or list; normalize to lower (case-insensitive)."""
        if isinstance(v, str):
            v = [a for a in v.split(",")]
        return [str(a).strip().lower() for a in (v or []) if str(a).strip()]

    @field_validator(
        "hermes_dialog_sources", "hermes_summary_sources",
        "evolve_apply_skip_labels", mode="before",
    )
    @classmethod
    def _parse_clearable_csv(cls, v):
        """Accept CSV string or list; normalize to lower (case-insensitive)."""
        if isinstance(v, str):
            raw = v.strip().lower()
            if raw in {"0", "false", "none", "off"}:
                return []
            v = [a for a in v.split(",")]
        return [str(a).strip().lower() for a in (v or []) if str(a).strip()]


_EXTRA_THREADKEEPER_ENV_KEYS = {
    # Consumed before Settings instantiation or by hook/app helper code.
    "THREADKEEPER_ACTIVE_CLI",
    "THREADKEEPER_AGENT_STATUS_COMMAND",
    "THREADKEEPER_EGRESS_CONSUMER",
    "THREADKEEPER_ENV_FILE",
    "THREADKEEPER_EXTRA_SKILLS_DIRS",
    "THREADKEEPER_FORCE_CID",
    "THREADKEEPER_ISOLATED_DB",
    "THREADKEEPER_MEMORY_ACCESS",
    "THREADKEEPER_MEMORY_TOKEN",
    "THREADKEEPER_MEMORY_NAMESPACE",
    "THREADKEEPER_GH_WRAPPER_DIR",
    "THREADKEEPER_LESSONS",
    "THREADKEEPER_MENUBAR_RESTART_RSS_MB",
    "THREADKEEPER_PYTHON",
    "THREADKEEPER_PROJECT_NAMESPACE",
    "THREADKEEPER_REAL_GH",
    "THREADKEEPER_REPO",
    "THREADKEEPER_SEARCH_PROXY_POLL_S",
    "THREADKEEPER_SKILL_WATCH_INTERVAL_S",
    "THREADKEEPER_STATE_DIR",
    "THREADKEEPER_TZ",
    "THREADKEEPER_VISIBLE_STATUS",
    "THREADKEEPER_CURATOR_PASS_ID",
    "THREADKEEPER_CURATOR_SNAPSHOT_DIR",
    "THREADKEEPER_MODEL_ROUTER_PASS_ID",
    "THREADKEEPER_CURATOR_PHASE",
    "THREADKEEPER_CURATOR_VERIFY_BATCH",
}

_THREADKEEPER_NESTED_ENV_KEYS = {
    "THREADKEEPER_SPAWN__DEFAULT",
    "THREADKEEPER_SPAWN__LOOP",
    "THREADKEEPER_SPAWN__MODEL",
    "THREADKEEPER_SPAWN__EFFORT",
}
_THREADKEEPER_NESTED_ENV_PREFIXES = (
    "THREADKEEPER_SPAWN__LOOP__",
    "THREADKEEPER_SPAWN__MODEL__",
    "THREADKEEPER_SPAWN__EFFORT__",
)

_UNSUPPORTED_NESTED_ENV_SUFFIXES = {"GEMINI"}


def _alias_strings(validation_alias) -> list[str]:
    if validation_alias is None:
        return []
    if isinstance(validation_alias, str):
        return [validation_alias]
    choices = getattr(validation_alias, "choices", None)
    if choices is None:
        return []
    return [choice for choice in choices if isinstance(choice, str)]


def _known_threadkeeper_env_keys() -> set[str]:
    known = set(_EXTRA_THREADKEEPER_ENV_KEYS)
    for name, field in Settings.model_fields.items():
        known.add(f"THREADKEEPER_{name.upper()}")
        for alias in _alias_strings(field.validation_alias):
            if alias.upper().startswith("THREADKEEPER_"):
                known.add(alias.upper())
    known.update(_THREADKEEPER_NESTED_ENV_KEYS)
    return known


def unknown_threadkeeper_env_keys(environ: Optional[dict] = None) -> list[str]:
    """Return THREADKEEPER_* process-env keys that Settings will not consume."""
    env = os.environ if environ is None else environ
    known = _known_threadkeeper_env_keys()
    unknown = []
    for key in env:
        upper = key.upper()
        if not upper.startswith("THREADKEEPER_"):
            continue
        if upper in known:
            continue
        if any(
            upper.startswith(prefix)
            and upper.removeprefix(prefix) in _UNSUPPORTED_NESTED_ENV_SUFFIXES
            for prefix in _THREADKEEPER_NESTED_ENV_PREFIXES
        ):
            unknown.append(key)
            continue
        if any(
            upper.startswith(prefix)
            for prefix in _THREADKEEPER_NESTED_ENV_PREFIXES
        ):
            continue
        unknown.append(key)
    return sorted(unknown, key=str.upper)


def _warn_unknown_threadkeeper_env_keys() -> None:
    keys = unknown_threadkeeper_env_keys()
    if keys:
        logger.warning(
            "Ignoring unknown THREADKEEPER_* env key(s): %s",
            ", ".join(keys),
        )


# ── Instantiate ──────────────────────────────────────────────────────────────

settings = Settings()
_warn_unknown_threadkeeper_env_keys()

# Pickup-thread claims mirror roadmap issue claims: abandoned work should stop
# excluding a thread from self-initiated pickup after one day.
PICKUP_CLAIM_TTL_S = 24 * 60 * 60


# ── Compat shim: re-export all prior module-level names ──────────────────────
# Every name listed here is imported by ≥1 call site in the package. They are
# computed from `settings` by `_derive_constants` so that `reload_settings()`
# (the hot-config-reload path, issue #2) can recompute and re-publish them in
# place without a process restart. Consumers that did `from .config import X`
# still see updates because `reload_settings` propagates the new value into
# every loaded `threadkeeper.*` module that holds a copy (see `_propagate`).


def _derive_constants(s: "Settings") -> dict:
    """Map a Settings instance to the package's UPPER_CASE constants.

    Pure: no side effects, no globals touched. Used once at import and again
    on every `reload_settings()`. Only operational knobs live here — identity
    flags (SEMANTIC_AVAILABLE, BACKGROUND_DAEMONS_ALLOWED) and the embedding
    backend are computed once below and are NOT hot-reloaded.
    """
    # CURATOR_REPORTS_DIR: if not explicitly set, anchor to DB_PATH.parent/curator
    # so a custom THREADKEEPER_DB co-locates its curator reports.
    curator_reports_dir = (
        s.curator_reports_dir
        if s.curator_reports_dir is not None
        else (s.db.parent / "curator")
    )
    return {
        "DB_PATH": s.db,
        "STORAGE_PROFILE": s.storage_profile,
        "EMBED_MODEL_NAME": s.embed_model,
        "EMBED_BACKEND": s.embed_backend,  # already normalized to lower
        "WRITER_PROVIDER": s.writer_provider,
        "WRITER_MODEL": s.writer_model,
        "WRITER_REVISION": s.writer_revision,
        "NO_EMBEDDINGS": s.no_embeddings,
        "CLIENT_LABEL": s.client,
        "WRITE_ORIGIN": s.write_origin,
        "SPAWNED_CHILD": s.spawned_child,
        "OTEL_ENABLED": s.otel_enabled,
        "OTEL_ENDPOINT": s.otel_endpoint,
        "OTEL_EXPORT_TIMEOUT_S": s.otel_export_timeout_s,
        "OTEL_EXPORT_QUEUE_SIZE": s.otel_export_queue_size,
        "DISABLE_BG_DAEMONS": s.disable_bg_daemons,
        "MENUBAR_AUTO_LAUNCH": s.menubar_auto_launch,
        "AUTO_UPDATE_INTERVAL_S": s.auto_update_interval_s,
        "AUTO_UPDATE_RESTART": s.auto_update_restart,
        "AUTO_UPDATE_TIMEOUT_S": s.auto_update_timeout_s,
        "AUTO_UPDATE_SETUP": s.auto_update_setup,
        "AUTO_UPDATE_VERIFY_PROVENANCE": s.auto_update_verify_provenance,
        "AUTO_UPDATE_PYPI_BASE_URL": s.auto_update_pypi_base_url,
        "AUTO_UPDATE_EXPECTED_PUBLISHER_REPOSITORY": (
            s.auto_update_expected_publisher_repository
        ),
        "AUTO_UPDATE_EXPECTED_PUBLISHER_WORKFLOW": (
            s.auto_update_expected_publisher_workflow
        ),
        "AUTO_UPDATE_EXPECTED_PUBLISHER_ENVIRONMENT": (
            s.auto_update_expected_publisher_environment
        ),
        "DAEMON_HOST_ENABLED": bool(s.daemon_host),
        "PROCESS_ROLE": (s.role or "server").strip().lower(),
        "HOST_HEARTBEAT_TTL_S": float(s.host_heartbeat_ttl_s),
        "HOST_WEDGE_KILL_AFTER_S": float(s.host_wedge_kill_after_s),
        "THIN_EMBED_FALLBACK": (s.thin_embed_fallback or "fts").strip().lower(),
        "SKILL_UPDATE_INTERVAL_S": s.skill_update_interval_s,
        "SKILL_UPDATE_TIMEOUT_S": s.skill_update_timeout_s,
        "SKILL_UPDATE_SOURCES": s.skill_update_sources,
        "SKILL_UPDATE_INFER_SOURCES": s.skill_update_infer_sources,
        "SKILL_UPDATE_ALLOW_UNTRACKED_OVERWRITE": (
            s.skill_update_allow_untracked_overwrite
        ),
        "CONFIG_WATCH_INTERVAL_S": s.config_watch_interval_s,
        "CONFIG_WATCH_PATH": s.config_watch_path,
        "DAEMON_SUPERVISOR_INTERVAL_S": s.daemon_supervisor_interval_s,
        "DAEMON_STALE_INTERVALS": s.daemon_stale_intervals,
        "CLAUDE_SKILLS_DIR": s.claude_skills_dir,
        "CLAUDE_PROJECTS_DIR": s.claude_projects_dir,
        "TASK_LOG_DIR": s.task_log_dir,
        "DIALOG_LOG": s.task_log_dir / "dialog.log",
        "INGEST_CAP_PER_CALL": s.ingest_cap,
        "INGEST_INTERVAL_S": s.ingest_interval_s,
        "INGEST_RECENT_WINDOW_S": s.ingest_window_s,
        "INGEST_DENY_GLOBS": s.ingest_deny_globs,
        "INGEST_DENYLIST_FILE": s.ingest_denylist_file,
        "RETENTION_INTERVAL_S": s.retention_interval_s,
        "DIALOG_RETENTION_DAYS": s.dialog_retention_days,
        "TASK_RETENTION_DAYS": s.task_retention_days,
        "SIGNAL_RETENTION_DAYS": s.signal_retention_days,
        "EVENTS_RETENTION_DAYS": s.events_retention_days,
        "PROBE_RESULT_RETENTION_DAYS": s.probe_result_retention_days,
        "RETENTION_WAL_CHECKPOINT": s.retention_wal_checkpoint,
        "RETENTION_VACUUM_AFTER_ROWS": s.retention_vacuum_after_rows,
        "REDACT_DIALOG_SECRETS": s.redact_dialog_secrets,
        "HERMES_DIALOG_SOURCES": s.hermes_dialog_sources,
        "HERMES_SUMMARY_SOURCES": s.hermes_summary_sources,
        "HERMES_SUMMARY_MIN_CHARS": s.hermes_summary_min_chars,
        "SELF_CID_TTL_S": s.self_cid_ttl_s,
        "MEMORY_NUDGE_INTERVAL": s.memory_nudge_interval,
        "SKILL_NUDGE_INTERVAL": s.skill_nudge_interval,
        "BRIEF_LEAN": s.brief_lean,
        "BRIEF_NO_THREAD_NUDGE": s.brief_no_thread_nudge,
        "AUTO_REVIEW_ENABLED": s.auto_review,
        "MEMORY_EGRESS": s.memory_egress,
        "SPAWN_BUDGET_MB": s.spawn_budget_mb,
        "SPAWN_ESTIMATE_SLIM_MB": s.spawn_estimate_slim_mb,
        "SPAWN_ESTIMATE_FULL_MB": s.spawn_estimate_full_mb,
        "SPAWN_BUDGET_POLL_S": s.spawn_budget_poll_s,
        "SPAWN_TOKEN_BUDGET": s.spawn_token_budget,
        "SPAWN_COST_BUDGET_USD": s.spawn_cost_budget_usd,
        "SPAWN_VISIBLE_TTL_S": s.spawn_visible_ttl_s,
        "TASK_RETENTION_DAYS": s.task_retention_days,
        "TASK_RETENTION_COUNT": s.task_retention_count,
        "SPAWN_MAX_RUNTIME_S": s.spawn_max_runtime_s,
        "SPAWN_KILL_GRACE_S": s.spawn_kill_grace_s,
        "SPAWN_TIMEOUT_RETRY_LIMIT": s.spawn_timeout_retry_limit,
        "SPAWN_TIMEOUT_RETRY_DELAY_S": s.spawn_timeout_retry_delay_s,
        "MEMORY_GUARD_POLL_S": s.memory_guard_poll_s,
        "MEMORY_GUARD_WARN_MB": s.memory_guard_warn_mb,
        "MEMORY_GUARD_KILL_MB": s.memory_guard_kill_mb,
        "MEMORY_GUARD_AGG_WARN_MB": s.memory_guard_agg_warn_mb,
        "MEMORY_GUARD_AGG_KILL_MB": s.memory_guard_agg_kill_mb,
        "MEMORY_GUARD_RECLAIM_MB": s.memory_guard_reclaim_mb,
        "MEMORY_GUARD_TARGET_SERVERS": s.memory_guard_target_servers,
        "MEMORY_GUARD_RETIRE_IDLE_S": s.memory_guard_retire_idle_s,
        "MEMORY_GUARD_RETIRE_LIVE": s.memory_guard_retire_live,
        "MEMORY_GUARD_NOTIFY": s.memory_guard_notify,
        "MEMORY_GUARD_COOLDOWN_S": s.memory_guard_cooldown_s,
        "MEMORY_GUARD_EMBED_HOT_S": s.memory_guard_embed_hot_s,
        "NOTIFY_POLL_S": s.notify_poll_s,
        "NOTIFY_LOOP_FAILURE": s.notify_loop_failure,
        "NOTIFY_SKILL_MATERIALIZED": s.notify_skill_materialized,
        "NOTIFY_LESSON": s.notify_lesson,
        "NOTIFY_CHANNEL": s.notify_channel,
        "NOTIFY_FAILURE_COOLDOWN_S": s.notify_failure_cooldown_s,
        "SHADOW_REVIEW_INTERVAL_S": s.shadow_review_interval_s,
        "SHADOW_REVIEW_WINDOW_S": s.shadow_review_window_s,
        "SHADOW_REVIEW_MIN_CHARS": s.shadow_review_min_chars,
        "SHADOW_REVIEW_FLUSH_AGE_S": float(s.shadow_review_flush_age_s),
        "SHADOW_REVIEW_MAX_CHARS": int(s.shadow_review_max_chars),
        "CURATOR_INTERVAL_S": s.curator_interval_s,
        "CURATOR_MIN_LESSONS": s.curator_min_lessons,
        "CURATOR_PROMOTION_MIN_LESSONS": s.curator_promotion_min_lessons,
        "CURATOR_REPORTS_DIR": curator_reports_dir,
        "CURATOR_DESTRUCTIVE": s.curator_destructive,
        "CURATOR_MANAGE_FOREGROUND_SKILLS": s.curator_manage_foreground_skills,
        "CURATOR_WEB_RESEARCH": s.curator_web_research,
        "CURATOR_CALIPER_DIR": (
            s.curator_caliper_dir.expanduser().resolve() if s.curator_caliper_dir else None
        ),
        "CURATOR_CALIPER_MODEL": s.curator_caliper_model.strip(),
        "CURATOR_SNAPSHOT_RETENTION": s.curator_snapshot_retention,
        "CURATOR_TRASH_DIR": curator_reports_dir / "trash",
        "CURATOR_TRASH_TTL_DAYS": s.curator_trash_ttl_days,
        "CURATOR_MAX_DESTRUCTIVE_PER_PASS": (
            s.curator_max_destructive_per_pass
        ),
        "WORKFLOW_RETENTION_DAYS": s.workflow_retention_days,
        "WORKFLOW_RETENTION_COUNT": s.workflow_retention_count,
        "CURATOR_MAX_CONCURRENT_BATCHES": s.curator_max_concurrent_batches,
        "CURATOR_BATCH_POLL_S": s.curator_batch_poll_s,
        "EXTRACT_INTERVAL_S": s.extract_interval_s,
        "EXTRACT_WINDOW_MIN": s.extract_window_min,
        "CANDIDATE_REVIEW_INTERVAL_S": s.candidate_review_interval_s,
        "CANDIDATE_REVIEW_MIN": s.candidate_review_min,
        "CANDIDATE_REVIEW_FLUSH_AGE_S": float(s.candidate_review_flush_age_s),
        "CANDIDATE_REVIEW_BATCH_SIZE": int(s.candidate_review_batch_size),
        "LESSON_VIOLATION_THRESHOLD": int(s.lesson_violation_threshold),
        "LESSON_VIOLATION_WINDOW_DAYS": int(s.lesson_violation_window_days),
        "LESSON_INDEX_IDLE_DAYS": int(s.lesson_index_idle_days),
        "LEARNING_LOOP_SKILL_CREATE_LIMIT": s.learning_loop_skill_create_limit,
        "SKILL_QUALITY_GATES": bool(s.skill_quality_gates),
        "SKILL_DUPLICATE_THRESHOLD": float(s.skill_duplicate_threshold),
        "SKILL_LESSON_OVERLAP_THRESHOLD": float(s.skill_lesson_overlap_threshold),
        "SKILL_PROJECT_TERMS": tuple(
            term.strip() for term in s.skill_project_terms.split(",") if term.strip()
        ),
        "SKILL_CREATE_MIN_SESSIONS": int(s.skill_create_min_sessions),
        "SKILL_PATCH_CAP_WITHOUT_USE": int(s.skill_patch_cap_without_use),
        "SESSION_SKILL_WRITES": (
            "direct" if s.session_skill_writes.strip().lower() == "direct" else "propose"
        ),
        "SKILL_ACTIVE_CAP": int(s.skill_active_cap),
        "SKILL_RETIRE_MIN_HARMFUL": int(s.skill_retire_min_harmful),
        "SKILL_VALUE_CHECK": bool(s.skill_value_check),
        "SKILL_HISTORY_GATE": bool(s.skill_history_gate),
        "CANDIDATE_REVIEW_CANARY_EVERY": int(s.candidate_review_canary_every),
        "PROBE_INTERVAL_S": s.probe_interval_s,
        "PROBE_COOLDOWN_S": s.probe_cooldown_s,
        "PANEL_SIZE": s.panel_size,
        "PANEL_ROLES": s.panel_roles,
        "PANEL_REQUIRE_SKEPTIC": s.panel_require_skeptic,
        "PANEL_VOTE_WEIGHT": s.panel_vote_weight,
        "PANEL_MODEL": s.panel_model,
        "PANEL_EFFORT": s.panel_effort,
        "EVOLVE_REVIEW_INTERVAL_S": s.evolve_review_interval_s,
        "EVOLVE_REVIEW_MIN": s.evolve_review_min,
        "EVOLVE_REVIEW_BACKLOG_MAX": s.evolve_review_backlog_max,
        "EVOLVE_APPLY_INTERVAL_S": s.evolve_apply_interval_s,
        "EVOLVE_AUTOLAND": bool(s.evolve_autoland),
        "EVOLVE_REPO_ROOT": s.evolve_repo_root,
        "EVOLVE_AUTO_CLONE": s.evolve_auto_clone,
        "EVOLVE_REPO_URL": s.evolve_repo_url,
        "EVOLVE_REPO_BRANCH": s.evolve_repo_branch,
        "EVOLVE_REPO_COMMIT": s.evolve_repo_commit,
        "EVOLVE_REPO_MIN_FREE_BYTES": s.evolve_repo_min_free_bytes,
        "EVOLVE_REPO_PROVISION_LOCK_TIMEOUT_S": (
            s.evolve_repo_provision_lock_timeout_s
        ),
        "ROADMAP_CLAIM_RACE_WINDOW_S": s.roadmap_claim_race_window_s,
        "EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS": (
            s.evolve_trusted_author_associations
        ),
        "EVOLVE_CLAIM_AUTOMATION_ACTORS": s.evolve_claim_automation_actors,
        "EVOLVE_TRUST_LABELS": s.evolve_trust_labels,
        "EVOLVE_APPLY_SKIP_LABELS": s.evolve_apply_skip_labels,
        "ROADMAP_ISSUE_MAX_ATTEMPTS": s.roadmap_issue_max_attempts,
        "ROADMAP_ISSUE_BACKOFF_BASE_S": s.roadmap_issue_backoff_base_s,
        "THREAD_JANITOR_INTERVAL_S": s.thread_janitor_interval_s,
        "THREAD_IDLE_CLOSE_DAYS": s.thread_idle_close_days,
        "DIALECTIC_MINE_INTERVAL_S": s.dialectic_mine_interval_s,
        "DIALECTIC_VALIDATE_INTERVAL_S": s.dialectic_validate_interval_s,
        "DIALECTIC_VALIDATE_MIN": s.dialectic_validate_min,
        "DIALECTIC_VALIDATE_FLUSH_AGE_S": float(s.dialectic_validate_flush_age_s),
        "DIALECTIC_VALIDATE_BATCH_SIZE": s.dialectic_validate_batch_size,
        "DIALECTIC_MAX_NEW_CLAIMS": s.dialectic_max_new_claims,
        "DIALECTIC_OBS_MAX_REQUEUES": s.dialectic_obs_max_requeues,
        "PROPOSAL_REVIEW_INTERVAL_S": float(s.proposal_review_interval_s),
        "PROPOSAL_REVIEW_BATCH_SIZE": int(s.proposal_review_batch_size),
        "MODEL_ROUTER_INTERVAL_S": float(s.model_router_interval_s),
        "MODEL_ROUTER_FALLBACK_CLI": s.model_router_fallback_cli.strip().lower(),
        "MODEL_ROUTER_FALLBACK_MODEL": s.model_router_fallback_model.strip(),
        "MODEL_ROUTER_FALLBACK_EFFORT": (
            s.model_router_fallback_effort.strip().lower()
        ),
        "SYNC_INTERVAL_S": s.sync_interval_s,
        "SYNC_TIMEOUT_S": max(1.0, float(s.sync_timeout_s)),
        "SYNC_PEERS": s.sync_peers,
        "SYNC_LISTEN": s.sync_listen,
        "SYNC_TOKEN": s.sync_token,
        "SYNC_ALLOW_PUBLIC_BIND": s.sync_allow_public_bind,
    }


# Publish the initial constants into this module's namespace.
globals().update(_derive_constants(settings))

# Phase 1: daemon-host socket/lock paths. Module-scope, computed once from
# DB_PATH right after it is published above — like FASTEMBED_MODEL_ID/EMBED_DIM
# below, these are intentionally NOT part of _derive_constants (not
# hot-reloaded): moving a running host's socket/lock path mid-process would
# desync it from servers already connected to the old path.
_HOST_SOCK_OVERRIDE = (settings.host_sock or "").strip()
HOST_SOCK_PATH: Path = (
    Path(_HOST_SOCK_OVERRIDE).expanduser() if _HOST_SOCK_OVERRIDE
    else DB_PATH.parent / "host.sock"
)
HOST_LOCK_PATH: Path = DB_PATH.parent / "host.lock"
# Neutral working directory for background loop children. A child that a
# learning loop spawns without an explicit cwd must not inherit the project
# directory of whichever session started this process (tools/spawn.py).
BACKGROUND_WORKSPACE_DIR: Path = DB_PATH.parent / "workspace"


def _harden_current_storage() -> None:
    harden_storage_paths(
        DB_PATH,
        env_file=_ENV_FILE,
        curator_reports_dir=CURATOR_REPORTS_DIR,
    )


def _propagate(new_values: dict) -> None:
    """Push reloaded constant values into every loaded `threadkeeper.*` module
    that imported a copy via `from .config import X`.

    This is what makes hot-reload reach consumers. A function reading a
    module-global name resolves it against that module's `__dict__` at call
    time, so overwriting the copy makes the next daemon tick / tool call see
    the new value — no re-import needed. Only names a module already defines
    are touched; we never inject new globals into unrelated modules.
    """
    import sys as _sys

    me = _sys.modules.get(__name__)
    for mod_name, mod in list(_sys.modules.items()):
        if mod is me or mod is None:
            continue
        if not mod_name.startswith("threadkeeper"):
            continue
        d = getattr(mod, "__dict__", None)
        if not d:
            continue
        for cname, val in new_values.items():
            if cname in d:
                d[cname] = val


_RELOAD_PRESERVABLE_FIELDS = {
    "EVOLVE_REPO_URL": "evolve_repo_url",
    "EVOLVE_REPO_BRANCH": "evolve_repo_branch",
    "EVOLVE_REPO_COMMIT": "evolve_repo_commit",
}


def reload_settings(env: Optional[dict] = None,
                    remove: Optional[list] = None,
                    preserve: Optional[set[str]] = None) -> dict:
    """Re-read configuration in place (hot-config reload — issue #2).

    Steps:
      1. Optionally mutate `os.environ`: drop `remove` keys, set `env` keys.
         (The config_watcher uses this to mirror ~/.claude/settings.json.)
      2. Re-instantiate `Settings()` (re-reads os.environ + the .env file).
         `preserve` keeps selected restart-only constants at their prior values.
      3. Recompute the UPPER_CASE constants and republish them on this module.
      4. Propagate every CHANGED constant to all loaded `threadkeeper.*`
         modules so daemons/tools that imported a copy observe the new value.

    Returns a dict of changed constants: ``{NAME: {"old": ..., "new": ...}}``.
    Embedding availability / process-identity flags are intentionally NOT
    reloaded (hot-swapping the embedding backend in a live process is unsafe).
    """
    global settings
    changed_env_keys = set(remove or ()) | set(env or ())
    previous_env = {key: os.environ.get(key) for key in changed_env_keys}
    if remove:
        for k in remove:
            os.environ.pop(k, None)
    if env:
        for k, v in env.items():
            os.environ[k] = str(v)

    old = _derive_constants(settings)
    refreshed = Settings()
    preserved = {
        field: getattr(settings, field)
        for const, field in _RELOAD_PRESERVABLE_FIELDS.items()
        if const in (preserve or set())
    }
    candidate = refreshed.model_copy(update=preserved) if preserved else refreshed
    from .source_guard import guard_shared_database
    try:
        guard_shared_database(candidate.db, __file__, _ENV_FILE)
    except RuntimeError:
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        raise
    settings = candidate
    _warn_unknown_threadkeeper_env_keys()
    new = _derive_constants(settings)

    globals().update(new)
    _harden_current_storage()
    changed = {
        name: {"old": old.get(name), "new": val}
        for name, val in new.items()
        if old.get(name) != val
    }
    if changed:
        _propagate({name: c["new"] for name, c in changed.items()})
    return changed

# ── Derived constants (unchanged logic, computed after settings) ──────────────

# fastembed addresses the model under its sentence-transformers org prefix;
# SentenceTransformer accepts the bare name. Normalize for the ONNX backend.
FASTEMBED_MODEL_ID: str = (
    EMBED_MODEL_NAME
    if "/" in EMBED_MODEL_NAME
    else f"sentence-transformers/{EMBED_MODEL_NAME}"
)

# Backend and revision are both model-space contracts: changing either in a
# live process while its old model remains resident could tag vectors with the
# wrong generation. Like EMBED_DIM, they intentionally take effect on restart.
EMBED_REVISION: str = (
    settings.embed_revision.strip()
    or (
        DEFAULT_SENTENCE_TRANSFORMERS_EMBED_REVISION
        if EMBED_BACKEND == "sentence-transformers"
        else DEFAULT_FASTEMBED_EMBED_REVISION
    )
)
EMBED_LOCAL_FILES_ONLY: bool = bool(settings.embed_local_files_only)
EMBED_CACHE_DIR: Path = settings.embed_cache_dir

# Embedding dimension the vec0 virtual tables are created with. Computed once
# here (NOT via _derive_constants) because, like the embedding backend, it is
# baked into already-created vec0 schema — hot-swapping it in a live process
# would desync the tables from the data. Override with THREADKEEPER_EMBED_DIM.
EMBED_DIM: int = int(settings.embed_dim)


def _installed(*mods: str) -> bool:
    """True if every module is importable, checked WITHOUT importing it.

    `find_spec` locates the module via the import machinery but never executes
    it — so probing availability here doesn't pull PyTorch / ONNX Runtime /
    tokenizers (and their thread pools) into every process that imports config.
    The heavy import stays lazy in `embeddings._get_model()`.
    """
    try:
        return all(importlib.util.find_spec(m) is not None for m in mods)
    except (ImportError, ValueError):
        return False


if NO_EMBEDDINGS:
    SEMANTIC_AVAILABLE: bool = False
elif EMBED_BACKEND == "sentence-transformers":
    SEMANTIC_AVAILABLE = _installed("sentence_transformers", "numpy")
else:  # 'onnx' (default)
    SEMANTIC_AVAILABLE = _installed("fastembed", "numpy")

# Autonomous daemons may spawn children or do expensive background work. They
# should run only in user-facing parent processes, never inside spawned review
# children, where they can recurse.
BACKGROUND_DAEMONS_ALLOWED: bool = (
    not SPAWNED_CHILD and WRITE_ORIGIN == "foreground" and not DISABLE_BG_DAEMONS
)

# ── DB-path setup + legacy migration ─────────────────────────────────────────

from .source_guard import SourceCheckoutError, guard_shared_database

try:
    guard_shared_database(DB_PATH, __file__, _ENV_FILE)
except SourceCheckoutError as error:
    raise SystemExit(str(error)) from None
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
_harden_current_storage()

# One-shot migration from the historical name `memory_partner`. If the new
# DB doesn't exist yet but the legacy one does, take a SQLite online backup so
# uncheckpointed WAL frames are copied into a consistent destination database
# without copying machine-local `-shm` state or racing sidecar files. After this
# import the legacy directory is left in place — caller can `rm -rf` once
# they've verified the new path is working.
#
# Gate: only run when DB_PATH is the default `~/.threadkeeper/db.sqlite`.
# Tests + custom paths must NOT trigger the migration — otherwise every
# test would copy the user's ~683MB DB into its tmp dir and exhaust disk.
_DEFAULT_DB = Path("~/.threadkeeper/db.sqlite").expanduser()
_LEGACY_DIR = Path("~/.memory_partner").expanduser()
_LEGACY_DB = _LEGACY_DIR / "db.sqlite"


def _remove_sqlite_files(db_path: Path) -> None:
    for path in (
        db_path,
        db_path.with_name(db_path.name + "-wal"),
        db_path.with_name(db_path.name + "-shm"),
    ):
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _migrate_legacy_db(legacy_db: Path, db_path: Path) -> None:
    import sqlite3

    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = db_path.with_name(f".{db_path.name}.migrating-{os.getpid()}")
    _remove_sqlite_files(tmp_db)

    try:
        with sqlite3.connect(str(legacy_db), timeout=10.0) as src:
            src.execute("PRAGMA busy_timeout=10000")
            with sqlite3.connect(str(tmp_db), timeout=10.0) as dst:
                dst.execute("PRAGMA busy_timeout=10000")
                src.backup(dst)
                integrity = dst.execute("PRAGMA integrity_check").fetchone()
                if integrity is None or integrity[0] != "ok":
                    raise RuntimeError(
                        "legacy DB migration integrity_check failed: "
                        f"{integrity[0] if integrity else 'no result'}"
                    )
        os.replace(tmp_db, db_path)
    except Exception:
        _remove_sqlite_files(tmp_db)
        raise


if (
    settings.storage_profile == "sqlite"
    and DB_PATH == _DEFAULT_DB
    and not DB_PATH.exists()
    and _LEGACY_DB.exists()
):
    _migrate_legacy_db(_LEGACY_DB, DB_PATH)
    _harden_current_storage()
