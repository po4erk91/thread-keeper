# Curator

Curator reviews new and changed lessons and eligible skills. It normally
checks every three days. It can apply changes, including removals. For advice
only, set `THREADKEEPER_CURATOR_DESTRUCTIVE=0`. Set `THREADKEEPER_CURATOR_INTERVAL_S=0`
to stop scheduled passes. Web research has a [separate switch](../apps/macos-agent-status/README.md).

[Evaluation](#test-skill-behaviour-during-curator-passes) · [Caliper](CURATOR_CALIPER.md) · [Settings](CONFIGURATION.md)

## Scheduled passes

Every `THREADKEEPER_CURATOR_INTERVAL_S` seconds (default `259200`, three days),
Curator scans the library locally. It sends **only new or changed lessons and
eligible skills** for scheduled review. It compares lesson text, `SKILL.md`
and supporting files with the last successfully completed review. Views,
routine usage and elapsed time alone do not trigger another review. A skill
that becomes eligible for the first time is included. When nothing qualifies,
Curator starts no research, evaluation or verification sessions.

The first review without a previous audit covers all eligible lessons and
skills. Manual reviews still cover the full inventory, including concepts.

Skill source and support-file sizes, full lesson bodies, and the bodies referenced by lesson
clusters limit each batch to 125,000 bytes of review material and 40 review
entries, counting every cluster member.
A larger individual entry stays in its own batch; its content is never cut off
to fit the limit. Pinned skills, and `[PROTECTED]` skills with no recorded use
(for example an installed third-party skill pack), get no batch: no Curator
phase may change a pinned skill, and reviewing an unused protected pack would
cost child sessions for every skill in it on every pass. Workers read large files
in pages and must finish the review before declaring completion.

Before the children start, a deterministic validator writes
`~/.threadkeeper/curator/AUDIT-<isodate>.json`: one logical record per skill
(physical CLI mirrors are grouped), full source path, telemetry, frontmatter,
ThreadKeeper/Claude Code/Codex/Agent Skills compatibility, resource/link
findings, mirror hashes, exact-body duplicate groups, and lexical candidates
for semantic review. System and installed-plugin sources are resolved from
their read-only caches rather than misreported as missing mirrors. A telemetry
row with no readable primary source becomes `unavailable`, is non-compatible,
and shows only `restore_source` until validation sees a source again; repeated
validation does not create duplicate repair work. Skill listings show
`validate_restore` when an unavailable source returns. Review catalogs and
fallback patch suggestions exclude missing, unreadable, and still-unavailable
sources until validation restores their eligibility; listing and routing do not
change the saved availability. A scoped Curator verifier can
archive or remove a confirmed registry-only orphan only after rechecking every
configured root, the primary archive, and external cache and saving its usage row plus
audit evidence to recovery trash. The same inventory also
checks Markdown links and unambiguous slash-containing inline-code resource
paths for missing local files. A standalone instruction such as “Create
`evals/evals.json` in the target skill.” identifies an output, so that occurrence is not treated as a bundled input. The instruction must name the
file and the target, new, or skill being authored; ambiguous mentions are
checked. If the same path is also referenced as an input, that reference is
still checked.
An isolated statement such as “`assets/example.png` is illustrative and not
shipped with the skill.” also excludes that occurrence, as does “Inspect
`src/main.ts` from the target application repository root.” Other wording is
checked conservatively; another input use of either path still reports a
missing file. Markdown links remain input references. The audit ignores URLs,
absolute or escaping paths, shell fragments, frontmatter, headings, and fenced
examples. It also reports
only substantial repeated prose: normalized paragraphs of at least 160
characters that occur at least three times in the same skill. The same findings
are returned by `skill_validate`, before a Curator repair is mirrored. The
inventory also flags a dense lesson subtopic when at least
`THREADKEEPER_CURATOR_PROMOTION_MIN_LESSONS` lessons (default 3) share two
concrete title terms and a non-generic body mechanism. Generic joins and
domain-wide/high-document-frequency title words cannot form a candidate. The
inventory and `curator_review_status()` report emitted/rejected counts and
rejection reasons, so the rule can be tuned from production data. Every
candidate, protected members included, becomes a PROMOTE proposal: the
verifier creates or patches one validated, checklist-style canonical skill
before it retires the source lessons. The evaluator reads every complete skill and relevant support
file, but has no web tools. External research is off by default. With explicit
`THREADKEEPER_CURATOR_WEB_RESEARCH=1`, a separate Claude-only researcher gets
only fixed public compatibility queries, `WebSearch`, `WebFetch`, and one
parent-authorized handoff writer; it cannot read local memory or the
repository. One verified digest is shared by skill batches in the same pass;
each evaluator receives its own authorized, fenced copy as untrusted data and
writes numbered per-skill verdicts to
`~/.threadkeeper/curator/REPORT-<isodate>.md` for a one-batch pass or
`REPORT-<isodate>-batch-NNN-of-MMM.md` for a multi-batch pass: KEEP / REPAIR /
UPDATE / MERGE / SPLIT / DEPRECATE / DELETE / CROSS_LINK / DEFER. DEFER means
the evidence is insufficient for now and a later pass re-examines the entry;
no verdict waits for a person. Similar names and cosine scores are only
candidates; merge/delete decisions compare intent, workflow, inputs, outcomes,
and unique details. Pinned entries are marked `[PINNED]` (keep only), and
foreground-authored or legacy entries `[PROTECTED]`; the mutating tools enforce
both boundaries server-side.

Destructive decisions are settled by a second agent, not by a person. The
evaluator applies only in-place edits that remove nothing (lesson and skill
patches, repairs, cross-links, concept curation) to entries that are neither
`[PROTECTED]` nor `[PINNED]`. Every removal, consolidation, merge, split and
promotion, and every change to a `[PROTECTED]` entry, goes into a
`VERIFY_PROPOSALS` block at the end of its report. When that block holds at
least one numbered proposal, the batch gets a third child: an independent
verifier that re-reads every lesson and skill a proposal touches, tries to
refute it (a merge that would lose a distinct rule, a removal whose "covered
by" claim is only partly true, a promotion that is not one procedure), and
applies only the confirmed or corrected proposals inside the pass snapshot. It
patches missing residue into a covering skill before removing a lesson,
records `keep_both` merge verdicts for the pairs it refutes, and writes a
provenanced `VERIFY-<pass>[-batch-NNN-of-MMM].md` report ending with
`CURATOR_VERIFY_COMPLETE`. A pass is endorsed only after every batch's
verification is complete or has used its three attempts. Server-side,
`lesson_remove` and `skill_manage(action='delete')` refuse the evaluator
outright, and `lesson_patch` / same-slug `lesson_append` refuse it on protected
lessons; only the verifier phase, inside a pass carrying both pass-id and
snapshot-dir context, may change protected entries, and no curator phase may
touch a pinned one. The verifier is also scoped: the parent records every name
its batch's proposals mention under the pass snapshot
(`verify_scope/batch-NNN.json`), and the server refuses a verifier change to
any lesson or skill outside that list. The batch inventory and the proposals
reach it as fenced, untrusted data. The Evolve report applier never removes
anything: it may patch, and the server refuses its `lesson_remove` and skill
deletes. The parent records the mode each evaluator actually ran in, so a batch
whose research failed (and was evaluated without mutation tools) never reaches
the verifier. Report destinations are authorized by exact pass and name, so a
long pass cannot age them out. The pass is
single-flight across processes — a non-blocking `fcntl.flock` pidfile
(`<db dir>/curator.lock`) plus a running-children check serialize it, so
multiple MCP server instances can't run overlapping (now destructive) passes
against the same store. Before that lock, the pass also checks the last
recorded `curator_pass` high-water, so fresh MCP server restarts and
non-forced direct `curator_review()` calls return `not_due` inside the
configured interval and record that status without spawning. A manual
`curator_review(force=True)` bypasses the interval but still respects the lock.

When a Curator reviews a lesson pair and deliberately keeps both, it records a
structured `keep_both` merge verdict with the two slugs and a short reason.
Later inventories show those prior verdicts and each lesson's current
bidirectional `[[wikilink]]` adjacency (`links=[...]`), including for the
relevant side of a multi-batch review. This preserves intentional
general/specific and prevention/recovery layering without making a child
re-read both lesson bodies to rediscover it.

For automation-created skills, the audit keeps foreground consultation separate
from maintenance: a background-review skill with `fg_uses=0` after 14 days is
still a false-positive prune candidate even if automatic review or sync loops
have increased its patch counter. Patches are maintenance activity, not proof
that a foreground user or agent consulted the skill.

Before spawning, the scheduler hashes lessons, concepts, skill bodies, support
trees, validators, and mirror state. Support-tree integrity hashing uses one
64 KiB buffer regardless of resource size, preserving existing digests. Failed
reads or observed file changes produce `integrity_incomplete` mirror checks
and source/mirror findings; missing hashes never count as matching copies.
It persists the full pass audit manifest
for parent coordination and provenance, then writes one smaller, hash-checked
audit slice for every frozen batch. A worker reads only its slice: assigned
skill records and their relevant consumer, link, mirror, source, duplicate, and
candidate findings, plus integrity evidence for its assigned lessons and any
promotion source lessons. A lesson-only batch receives its lesson evidence
with an explicit no-skills marker. Curator audit schema 3 records exact and
normalized lesson body hashes, content-addressed revisions, safe provenance,
usage times, sorted link targets and unresolved links, and duplicate candidates.
Lesson text and lesson source paths stay out of the manifest; free-form
provenance is hashed. The scheduler stores the expected reports,
slice hashes, and rendered text before launching any child. A dispatch is not
completion: every batch must exit successfully and have a final, matching
provenance record before the inventory is endorsed.
Repeated manual calls over identical bytes return `unchanged_inventory` only
after that endorsement. Scheduled checks verify the saved audit before
selecting changes. A missing or damaged file for a recorded audit stops the
check with `inventory_error source=previous_audit`. Every required inventory
source (lessons, skill telemetry, skill files, and concepts) must read
successfully before a pass is created. A
successfully empty source remains valid, while a failed one records
`inventory_error source=<source> error=<type>` without authorizing a report,
creating a recovery snapshot, or launching a child.

A pass keeps reviewing the batches it froze even when the live inventory
changes. Before evaluation and report writing, it checks the assigned lessons'
live revisions. The prompt flags changed or removed lessons for DEFER, and the
server adds a `CURATOR_AUDIT` header to each report with the frozen manifest
schema version, SHA-256, reviewed revisions, and observed revision changes.
Report writing and completion verify the saved manifest and batch slice;
changed audit files cannot authorize a final report or endorsement. The frozen
manifest stays unchanged, so a later pass can review the new lesson revision.
Schema 1 and 2 skill-only manifests retain their original report contract;
unsupported versions fail with `unsupported_curator_audit_version`.
Resuming does not rebuild the full inventory. Failed and timed-out
batches are retried without redispatching completed work, up to three launched
attempts per batch; a spawn memory or spend-budget refusal leaves the batch
waiting without using an attempt (a spend-cap refusal also alerts). A child
that exits on a provider usage limit (for example "You've hit your 5-hour
limit") also keeps its attempt, and the whole pass launches nothing for 30
minutes (`curator_paused … reason=usage_limit`) instead of failing every
remaining batch until the limit resets. A pass
whose batch exhausts its attempts, or that outlives two Curator intervals
(at least six hours), is abandoned so the next due tick starts fresh.
`THREADKEEPER_CURATOR_MAX_CONCURRENT_BATCHES` (default `1`) bounds one pass's
live children while normal spawn admission still enforces the shared RSS
budget. While a pass is active, the daemon polls it every
`THREADKEEPER_CURATOR_BATCH_POLL_S` seconds (default `60`) instead of waiting
for the next full Curator interval. `curator_review_status()` and the Curator
row in `agent_status` expose expected, running, failed, complete, and
unapplied batch counts alongside the inventory hash, reports, audit manifest,
and recovery snapshot.

The parent authorizes a research handoff for one pass, inventory fingerprint,
manifest digest, and batch. `curator_research_write` accepts only that destination
from the matching researcher and records the final SHA-256 as provenance. One
successful public digest is reused across skill batches in that pass. Before each
web-free evaluator starts, the parent checks the shared handoff and that batch's
own authorization; no batch receives another batch's inventory. The status shows
shared research separately from batch evaluation. Failed, missing, malformed,
swapped, or mismatched research uses one shared budget of three attempts. Once
exhausted, skill batches get non-mutating evaluators that mark `DEFER` for
decisions needing current external facts. A destructive pass takes its recovery
snapshot right before its first mutating evaluator.
`THREADKEEPER_CURATOR_WEB_RESEARCH=0` skips the research phase entirely (and
its token cost); the evaluator then judges currency from local evidence only.
A batch that holds no skills never gets a researcher: the fixed research topics
only concern skills, so its evaluator starts at once.
Curator pass and snapshot values are explicit, per-child launch data rather
than temporary server-process environment. Ordinary foreground and daemon
spawns strip stale inherited values. The private launcher binds each task,
child identity, pass, batch, phase, role, origin, and exact
report/research destination before launch; a watchdog retry restores only that
recorded data.
`curator_report_write` records its SHA-256 in `curator_report_provenance`.
This makes the report directory an untrusted transport: a stray or forged
`REPORT-*.md` file cannot acquire the provenance needed by the applier.

## Test skill behaviour during Curator passes

Curator can run a skill's benchmark with and without the skill, then try a
proposed repair on the same cases. The independent verifier builds at least
five cases from why the skill was created or added. When that reason is
unknown, it infers a use case from the skill itself. At least three cases
represent mutually exclusive conditions. It uses the result to keep the skill, apply the
tested repair, or confirm a standalone removal under the existing snapshot
and recovery rules. An unavailable or inconclusive result leaves the skill in
place. [Set up Caliper for Curator](CURATOR_CALIPER.md).

With `THREADKEEPER_CURATOR_CALIPER_DIR` unset, Curator skips these additional
scenarios. The publication check still runs by default. The verifier
decides promotions, merges, splits and skill repairs from the full text of
the lessons and skills, the cited sources and `skill_validate`.

Curator rates each skill's usefulness for the user from 1 to 10 after its
applicable checks. The report explains the score or marks it unscored if the
evidence is incomplete. A skill rated 1 or 2 can be retired as a standalone
skill if it contains only a rule and the verifier confirms that the complete
rule remains in a lesson. `skill_deletion_log()` shows the removed skill, date,
score, reason, retained lesson, and recovery reference.

The web-enabled researcher never receives lesson, skill, or concept mutation
tools. The evaluator never receives web tools. By default the evaluator applies
its own in-place edits directly after writing the REPORT, and the verifier
applies the confirmed destructive proposals; neither the evaluator's toolset
nor the server lets the evaluator remove anything. Set
`THREADKEEPER_CURATOR_DESTRUCTIVE=0` for advisory REPORT-only. Pinned and
untracked skills remain protected. Foreground-authored skills are `[PROTECTED]`
by default, so only the verifier changes them;
`THREADKEEPER_CURATOR_MANAGE_FOREGROUND_SKILLS=1` (which does not limit the
verifier) additionally lets the
evaluator make in-place repairs to them. Lessons are
stamped with an explicit `origin=<THREADKEEPER_WRITE_ORIGIN>` marker when
appended; missing, legacy, or unknown lesson provenance is protected by
default. Protection preserves authored content; it does not certify that every
factual claim is current. `lesson_verifications(slug)` returns the current
lesson revision and its factual checks. After reading an official source,
Curator can call `curator_verify_lesson(slug, lesson_revision, claim, status,
source_url, source_revision)` with an exact claim excerpt, `verified`,
`contradicted`, or `unsubstantiated`, an official HTTPS URL, and its revision
identifier or ETag. When no official revision is available, omit
`source_revision` and pass the checked page text as `source_text`; the server
hashes it without retaining the text. Use a consistent revision identifier or
page text for each URL. The server records check time separately from lesson
content. Repeated checks update the same claim record. `lesson_get` and
`lesson_list(query=...)` show source-linked warnings for contradicted or
unsubstantiated claims. A changed lesson or an observed source revision change
makes old checks require a new audit; a verified recheck clears the warning.
Sources are checked by the caller: these tools do not fetch pages, certify
domains, or detect remote changes between audits. Unavailable research means
defer the check, not declare the claim unsubstantiated. Content edits still
follow the existing approval and verifier rules.

`lesson_remove` and `skill_manage(action='delete')` refuse protected
foreground/unknown-origin entries unless `force=True` is called from a
foreground writer or the caller is the Curator verifier phase; curator/spawned
children cannot elevate themselves with `force`. Before a destructive child is spawned, thread-keeper writes
a recoverable snapshot under
`<reports_dir>/snapshots/<pass-id>/` (default
`~/.threadkeeper/curator/snapshots/<pass-id>/`). The snapshot contains
`lessons.md`, copied in-scope skill dirs, a `manifest.json`, and per-action
tombstones for curator prunes/deletes. Retention is bounded by
`THREADKEEPER_CURATOR_SNAPSHOT_RETENTION` (default 10) for legacy/direct
snapshots. Daemon-owned snapshots instead follow the coordinated workflow
retention policy, so their pass, report, manifest, and recovery archive cannot
age out on different schedules; active work and an endorsed report that has not
been applied always keep recovery material.
Use `curator_restore(pass_id, lesson_slug="...")` or
`curator_restore(pass_id, skill_name="...")` to restore an item from a snapshot.
As a prevention layer before recovery is needed, a destructive Curator pass
has one server-side shared admission budget for `lesson_remove` and
`skill_manage(action='delete')`, including across bounded child batches.
`THREADKEEPER_CURATOR_MAX_DESTRUCTIVE_PER_PASS` defaults to 30 (only verified
proposals delete anything); set it to 0 to
disable those autonomous deletes. The pass ID makes the count durable and
cross-process, while foreground/human deletes are unaffected. `mp_dashboard`
shows admitted and refused operations with `status=HIT` when the Curator reaches
the ceiling.
Before `lesson_remove` or `skill_manage(action='delete')` removes anything, it
also rewrites inbound `[[wikilinks]]` when a consolidation provides
`replacement_slug` / `replacement_name` for the surviving umbrella. A plain
removal returns its complete `dangling_wikilinks=` source list instead, so
those links can be repaired immediately. It writes a recovery artifact under
`<db dir>/curator/trash/`: lessons store
the exact sentinel section plus usage row, and skills store the full skill
directory plus usage row. Restore trash artifacts with `lesson_restore(slug=...)`
or `skill_manage(action='restore', name=...)`. Trash retention is bounded by
`THREADKEEPER_CURATOR_TRASH_TTL_DAYS` (30 days by default) and swept on new
trash writes. Advisory mode does not write snapshots. The existing Evolve
applier is
also the Curator apply worker: after the roadmap issue queue is empty, it
takes turns between Curator reports and promoted suggestions, so a long report
queue cannot starve the suggestions. A promoted suggestion is never retried
forever and never parked: when its child declines it (already implemented, or
not a brief change), or no pull request appears after
`THREADKEEPER_ROADMAP_ISSUE_MAX_ATTEMPTS` attempts, the applier returns it to
the reviewer with the reason, and the reviewer files it as an issue or
dismisses it. For reports it
enumerates every complete, unapplied report in the newest endorsed Curator pass;
a new endorsement durably retires unapplied reports of older passes without
marking them applied, so they cannot return after cleanup or restart. Each report must have `CURATOR_PASS_COMPLETE` as a separate final line and a
path and current SHA-256 matching a `curator_report_provenance` event. The
applier then spawns a child to apply only safe, still-current memory
maintenance through `lesson_append` / `lesson_patch` / `lesson_remove` /
`skill_manage` /
`concept_manage`. It never touches `[PROTECTED]`,
foreground/user, pinned, or validated entries. Only after the child finishes
does it call `evolve_mark_curator_report_applied(...)` with the verified hash;
the mark rechecks that hash and prevents replaying the same report.

The shared lesson file has its own write serialization: `lesson_append`,
`lesson_patch`, `lesson_remove`, and `lesson_restore` hold a blocking `fcntl.flock` on
`lessons.md.lock` around file creation/read/mutate/write, so foreground calls
and learning-loop children cannot last-writer-win over each other's sections.

`lesson_list(k=20, query="")` lists the newest lessons, or with `query` (the
managed instructions pass the opening request) the most relevant ones with a
relevance score: semantic when embeddings are available, otherwise the share
of query words (any script) a lesson contains. Lesson vectors are stored in the
`lesson_vectors` table keyed by body hash and embedding fingerprint, so each
body is encoded once per install. Missing vectors are encoded in chunks of 32
within an 8-second budget per call; a call that runs out falls back to the
lexical ranking and the next call resumes. Each line shows the lesson's summary. Without a query a session
would only ever see the newest few lessons, whatever the task.

**Lesson index.** Agents rarely search lessons on their own, so every lesson
write also refreshes `lesson-index.md` next to `lessons.md`
(`~/.threadkeeper/lesson-index.md` by default), a sorted list of lesson
titles. The managed instructions import it
(`@~/.threadkeeper/lesson-index.md`), so a CLI that supports imports, such as
Claude Code, loads the titles with its instructions; other CLIs are told to
read the file at session start. Each title is the rule, and the agent opens
the ones that apply with `lesson_get`.

Every session pays for the index (about 51 000 characters for 760 lessons), so
it lists a lesson only while the lesson is in use: written in the last 30
days, opened with `lesson_get` in the last
`THREADKEEPER_LESSON_INDEX_IDLE_DAYS` days (60), or pinned. The other lessons
stay in the store, the index header says how many there are, and
`lesson_list(query=...)` still finds them. Opening one puts it back in the
index at once. Nothing leaves the index until the recorded opens cover the
whole window, so a new install or a reset database lists every lesson. Set the
knob to 0 to list every lesson always.

On 160 real user
prompts an agent that saw only this index opened 65-70% of the lessons judged
relevant, and 51-59% of its picks were relevant. Injecting the lessons whose
embedding is closest to the prompt reached 25% recall at 12% precision.

Lesson access is tracked the same way skill access is: `lesson_list` increments
`lesson_usage.view_count` for displayed rows and `lesson_get` increments
`lesson_usage.use_count` for the returned lesson. Foreground and ordinary task
reads count as consultations. Curator evaluator and verifier reads are neutral
only while the caller owns a live task with a server-issued Curator launch
record. This also applies to retries and every batch of a pass. An origin label
or a caller-supplied pass ID cannot suppress normal usage. Curator dry runs
include a ranked `STALE LESSONS (dry-run decay ranking)` section computed as
`access_frequency × exp(-days_since_access / tau)`, filtered to unprotected
lessons with no recent access and low pull-count. That decay list is advisory
only; it never becomes an automatic `lesson_remove` path by itself, and pinned
or validated lessons are excluded. A lesson is unprotected only when its
explicit `origin` marker is a known loop origin; foreground, legacy, empty, and
unknown-origin lessons fail closed.

The curator also audits the `concepts` store (abstract regularities triangulated
across paraphrase runs). Concepts are no longer write-only: `register_concept`
and accepted concept candidates **dedup on write** — a re-surfaced equivalent
invariant (description cosine ≥ 0.85) corroborates the existing concept, bumping
its `last_evidence_at` and raising confidence, instead of inserting a
near-duplicate — so `last_evidence_at` is a real corroboration-recency signal the
brief orders on. The curator's `CONSOLIDATE_CONCEPT` / `PRUNE_CONCEPT` /
confidence-review recommendations are applied via `concept_manage`
(`remove` / `consolidate` / `set_confidence`). Concepts are all
system-generated, so `concept_manage` needs no `force` guard.

Curator can also feed the roadmap loop upstream: when a skill or lesson exposes
an important way to improve thread-keeper itself, the curator child may call
`evolve_format(...)` and add an `EVOLVE_CANDIDATE:` line to its report. Evolve
reviewer then audits that candidate and turns it into a GitHub issue when it is
worth doing.

[Back to Thread Keeper](../README.md#guides)
