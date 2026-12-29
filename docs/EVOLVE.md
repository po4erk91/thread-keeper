# Evolve

These optional agents review and change the Thread Keeper repository.
Automatic review and implementation both start off. Read the access and
approval rules below before turning either on. For manual merges set
`THREADKEEPER_EVOLVE_AUTOLAND=0` before enabling the applier.

[Settings](CONFIGURATION.md) · [Release process](RELEASING.md) · [Curator reports](CURATOR.md)

## Review and implementation

The Evolve reviewer is thread-keeper's upstream product/engineering auditor. On
its interval it audits thread-keeper itself for security/privacy risks, memory
leaks, runaway daemons, cost waste, reliability gaps, optimizations, and new
ideas from current agent/MCP/memory tooling research. It does **not** implement
code. Its durable outputs are updates to `docs/ROADMAP.md` and GitHub issues
with problem statement, proposed direction, acceptance criteria, test/docs
impact, and research sources when applicable. Legacy `evolve_format(...)`
suggestions are still included as audit input, but durable implementation work
should become GitHub issues.

Every audit checks five areas in order, even when public research is unavailable.

1. System failures and incorrect results
2. Excess token use and repeated work
3. Memory growth and resources left open
4. Security and privacy
5. Lost, duplicated or incomplete work between agents

The structured result of `spawn_budget_status()` includes the same
`audit_checks` counters even when GitHub automation is off. Reviewers receive
local totals for the last seven days, with an additional 24-hour breakdown
of model use. A count is a reason to investigate. Confirm the cause and
user impact before filing an issue. Missing evidence is recorded as unknown.
An audit that exits without reporting all five checks is marked incomplete.

Open `audit_checks.tokens` for the last `24h` and `7d`. Each active role
shows recorded spend, missing counts, retries where present and results.
`linked` follows a task or its child through to a recorded outcome.
`window` counts activity during the period, such as issues that reached a
merged pull request. These counts can include work that started earlier.
The reviewer checks the largest consumers and its own work first.

For example, Shadow shows proposals, accepted changes and whether an
updated lesson was used later. The cost per accepted proposal includes
runs that proposed nothing. A rejection can prevent a bad change. A review
can confirm an existing issue. Check the underlying work before treating
a low acceptance rate as waste. No extra model call is needed for the counts.

Before filing new issues, the privileged audit phase routes candidates through
`evolve_issue_create(...)`, which checks a paginated oldest-first GitHub REST
view of **open and closed** issues, treats closed `not_planned` issues as
duplicate/rejected work, and records reviewer-filed issue fingerprints in the
local `evolve_issues` ledger. Matching nonempty titles after case, punctuation,
and whitespace normalization are skipped even when their evidence changes;
this also applies to the ledger and candidates accepted in the same pass.
Calls sharing a local store are serialized through the history check, publication,
and ledger recording. An overlapping call returns `ERR issue_create_busy retry`;
retry it after the first call finishes. This lock does not coordinate separate
stores on different machines.
Duplicate candidates are skipped with telemetry,
so deduplication is not limited to the newest 50 open issues or to the current
reviewer pass. A ledger row keeps only its title, so it is compared with the
candidate's title, not with the whole issue text. The applier reads open
issues only, so the audit files remaining work as an issue instead of leaving
it in `docs/ROADMAP.md` or in a comment on a closed issue.

To avoid completing the **lethal trifecta** — private-data access + untrusted
web content + exfiltration — inside one privileged child (#79), the reviewer
runs as **two alternating phases**, never co-granting web research and
shell/`bypassPermissions` to the same child:

- **research phase** — a public web worker with `WebSearch`/`WebFetch` and a
  fixed, bounded public product overview. It has **no general local file or
  memory reads, shell, generic `Write`, peer-message tools, `bypassPermissions`, or GitHub access**.
  The web-free audit checks repository details and existing work. Before
  dispatch, the parent registers one pass ID, owner child, and digest target. The child can submit
  only that pass through `evolve_research_handoff(...)`; it cannot choose a
  path. The handoff is one-shot, capped at 12,000 characters / 400 lines,
  atomically persisted with a SHA-256, and records rejected, failed, expired,
  and tampered outcomes in Evolve telemetry. The later audit reads only a
  fresh accepted handoff whose final file still matches that hash. With no
  `Bash`/`gh` or generic file-write tool it cannot use those tools to act on
  instructions from the pages it reads. Web queries and fetches still send
  requests outside the machine.

  Evolve research requires Claude with `--restricted` and `--bare` support and
  an `ANTHROPIC_API_KEY`: bare mode skips local instruction discovery and does
  not use subscription or keychain authentication. It also uses an explicit
  system prompt. Missing capabilities or credentials refuse dispatch before
  task reservation. Codex, Copilot, Antigravity, and older Claude versions are
  refused because they cannot enforce this launch policy. The Claude
  worker receives only the listed native tools and a strict, narrowed
  thread-keeper MCP server; Curator research receives web tools and its
  handoff only. Both research roles lack repository reads. Configure them to
  use a compatible Claude installation. If public research is unavailable for
  these reasons, the next guarded repository audit runs without a research
  digest. The reviewer tries research again with the next eligible review
  cycle. Status reports the reason while audits remain available. Temporary capacity refusals
  keep the research slot and retry on the short retry cadence.
- **audit phase** — the privileged child (`bypassPermissions` + `Bash`/`Edit`/
  `Write`) that audits the repo, opens the `docs/ROADMAP.md` PR, and creates or
  updates GitHub issues. It holds **no web tools**; it consumes the research
  digest as an explicit, fenced **data** block it must never read as
  instructions (mirroring #76's fencing, applied to the web source).

Before the audit child starts, its isolated worktree fetches and verifies the
configured base branch. This also applies when no roadmap document change is
needed; a fetch or verification failure stops the audit before it can read or
file findings. The managed checkout and its editable environment stay at the
verified provisioning pin; the child MCP server uses its configured runtime
without importing from the audit worktree. Other worktrees are not moved.
Existing roadmap PR branches are reused when documentation needs an update.

A full research → audit cycle spans two due passes. Once an audit returns a
verified five-check report, the next due pass compares the configured remote
base revision, the contents of the pending legacy queue, and new operational
events for memory pressure, Curator changes, Caliper comparisons, and roadmap
issue handoffs. If those inputs are unchanged, the pass records
`unchanged_inputs` and launches no model. Rolling telemetry windows and the
reviewer's own outputs do not start a cycle. The first cycle after an upgrade
builds the initial checkpoint. The checkpoint survives restarts and retention
of task and event history, and evidence arriving during an audit stays
eligible for the next cycle.

A launch rejection keeps the previous timestamp and phase. A launched audit
that fails or produces an invalid report stays eligible for the shorter retry
cadence, with a ceiling of one hour. The existing single-flight checks also
wait for a watchdog continuation, and a valid continuation report completes
the original audit. If the remote base cannot be read, the check retries after
the transient delay.

Privileged reviewer and applier launches use private server-owned launchers.
The public `spawn()` tool refuses `permission_mode="bypassPermissions"` even if
a caller supplies Evolve-looking role or provenance metadata; only the explicit
`THREADKEEPER_ALLOW_BYPASS_PERMISSIONS_SPAWN=1` operator override opens that
mode for public calls.

Before a privileged audit can create more issues, the parent counts only open,
not-yet-applied issues carrying the deliberate `roadmap` label with a paginated
GitHub REST read. Issues without that label do not consume the reviewer cap.
Roadmap issues with an applier skip label or an untrusted author still count:
those gates stop autonomous pickup, not the reviewer's view of intended roadmap
work. At
`THREADKEEPER_EVOLVE_REVIEW_BACKLOG_MAX` (default 25), it withholds that audit
and records `backlog_saturated open=<n> cap=<max>` on the
`evolve_review_pass` event; set the knob to `0` to opt out. The read-only
research phase is unaffected.

Before an audit child can open a roadmap-doc PR, the parent preflights open PRs
with `gh pr list --json ... files` and reports any automation-owned PR already
touching `docs/ROADMAP.md`. The child must append to that PR or skip when no
change is needed; otherwise it uses the deterministic daily
`docs/roadmap-audit-YYYY-MM-DD` branch and reuses an existing local/remote branch
with that name instead of minting overlapping roadmap PRs.

The Evolve applier is the downstream implementer. `evolve_apply_roadmap_issue()`
picks one trusted open issue with the `roadmap` label at a time. It follows
the five categories above, then other work. Within a category critical issues
come first, followed by high and normal impact. The oldest issue wins ties.
New reviewer issues carry a priority marker in the body. Older issues use
a best-effort match on titles and labels, with unmatched items sorted last.
An ordinary issue records an idea without approving implementation; add `roadmap`
to approve automatic pickup. Existing issues are not relabeled. Exact-number
selection deliberately bypasses approval and author trust for that issue only,
while skip labels still block it. `evolve_apply_status()` shows missing approval
and untrusted authors separately. The reviewer backlog counts open, unapplied
`roadmap` issues even when trust or a skip label prevents pickup. The automatic
pass first sweeps eligible PRs from the account thread-keeper's
`gh` acts as. A PR must be in this repository and have a recognized automation
branch (`roadmap/issue-…`, `evolve/apply-…`, or `docs/roadmap-audit-…`) or a
standalone ownership marker in its body. Applier PRs use
`<!-- thread-keeper:evolve-applier-pr -->`; reviewer roadmap PRs use
`<!-- thread-keeper:evolve-reviewer-roadmap-pr -->`. Manual and fork PRs, and
PRs with missing or conflicting ownership signals, stay read-only. If the PR
sweep itself cannot read GitHub state or the `gh` account, the pass fails
closed instead of taking fresh work blind.

The sweep squash-merges the oldest eligible non-draft PR GitHub reports
`CLEAN` (up to date, required checks green) through the protected merge API,
pinned to the head SHA it saw green, and then asks the oldest eligible `BEHIND`
PR to update its branch so CI reruns against the new base. Strict branch
protection lets only one PR merge per base commit, so PRs land one at a time,
oldest first. Between full passes the daemon repeats only this cheap landing
sweep every 15 minutes, so a green PR lands minutes after its checks finish; it
skips while any reviewer/applier git writer runs.

The applier keeps one applier PR (`roadmap/…` or `evolve/…` head branch in
this repository) in flight at a time. While any is open it starts no new
issue, Curator report, or evolve suggestion, and works on the oldest one until
it lands. A conflicted PR gets a conflict-repair child that checks out the
existing PR branch, merges the current base branch, resolves conflicts, runs
the full suite, and pushes back to the same branch. A PR whose finished checks
include a red one is first updated onto the newest base, which clears failures
already fixed there. If it stays red while up to date, a fix child reads the
failing logs, fixes the cause on the same branch (or re-runs a job that failed
outside the code), runs the full suite, and pushes. A green applier draft is
marked ready. Children never merge: the landing sweep lands the PR once it is
green. When that PR needs a child, or the last open applier PR has just
landed, the 15-minute sweep runs the full pass right away. After three repair
or fix children one PR waits for a human and the next open applier PR moves
ahead. When every open applier PR waits for a human, the pass records
`ERR applier_prs_need_human=…`, which the notifier reports as a failure. A
hand-made PR with conflicts or red checks waits for its author and does not
hold back new work. Set `THREADKEEPER_EVOLVE_AUTOLAND=0` to leave every merge
to a human.
The roadmap issue child skips issues carrying denylisted human-gate labels,
skips issues with an active Evolve claim comment, posts its own claim comment
before spawning, and advances to the next issue when an issue-local dispatch
failure prevents startup. It implements exactly that issue, runs focused tests
while it works and the full suite once at the end (re-running only failed tests
after that, since a local full run takes about half of its one-hour budget and
CI runs the whole suite on the PR), opens a PR whose body includes `Closes #N`, and only then calls
`evolve_mark_roadmap_issue_applied(issue_number, pr_url)`. It never commits or
pushes to `main`, and it never marks an issue applied without a real PR URL. If
that PR is later closed without merging, the parent reconciles the marker
against GitHub PR state, records `roadmap_issue_requeued`, and lets the issue
flow through the normal retry backoff/dead-letter gates again. A manual
`evolve_apply_roadmap_issue(issue_number=N)` remains exact: it reports why that
issue cannot start instead of silently switching to another issue.
The queue fetch uses paginated GitHub REST reads in oldest-created order, then
applies the approval gate and priority sort locally. A generous local candidate
window is retained as a runaway guard; if it ever truncates, the applier logs
how many open issues were outside the window.
All roadmap-automation GitHub calls share a local `github_rate_budget` ledger:
the applier's parent-side `gh` calls and the PATH-prepended child `gh` wrapper
honor the same per-account cooldown. Included REST response headers update
remaining/reset values; primary 403s cool down until reset (bounded), and
secondary-rate-limit / `Retry-After` responses use bounded exponential backoff.
`agent_status` / `tk-agent-status` and `evolve_apply_status()` show the current
remaining count or cooldown window so operators can see when GitHub is
throttling the roadmap loop.

Before any PR-producing reviewer/audit or applier child is spawned, the parent
checks the target checkout with `git status --porcelain --untracked-files=no`.
Tracked-file WIP records `skipped_dirty_worktree` and no child is dispatched;
the default managed checkout first preserves orphaned untracked files under
`~/.threadkeeper/evolve-recovery/untracked-*/` and removes them from the next
task’s tree. This prevents unrelated unfinished tests from blocking every PR
repair. Ignored files (including `.venv`) and explicit operator checkouts stay
in place; live writers prevent recovery, and backup failures block dispatch.
Each managed-checkout child fetches the
configured branch, prepares or resumes its deterministic local/remote feature
branch from the freshly fetched `origin/<THREADKEEPER_EVOLVE_REPO_BRANCH>` tip,
rebases onto it, and re-syncs the managed venv to that branch's declared
dependencies. `THREADKEEPER_EVOLVE_REPO_COMMIT` bounds only what the parent
provisions and parks the checkout at; it is never a branch base, because a base
that never moves cut every applier PR from one stale commit and each PR was
born conflicted with `main`. Retries
therefore validate prior branch work instead of discovering a branch-name
collision after changing the base checkout. A shared git-writer running-task
check prevents the privileged reviewer audit and code/PR applier from
overlapping in the same checkout.

If a killed child leaves an unresolved merge or plain tracked WIP in the default
auto-managed checkout, the next code-producing pass archives the diff before
recovering it. Merge recovery remains limited to `roadmap/…`/`evolve/…`
branches whose exact PR is confirmed open or merged. For an open PR, the parent
archives the interrupted merge (including edits the child made after staging
a resolution), resets it, refreshes the disposable checkout, and lets the
normal conflict-repair sweep retry that same PR. A merged PR's
leftover merge is discarded as stale. Plain abandoned WIP is recoverable on
those applier branches when PR state is readable, and also on the configured
base branch: the disposable base can contain orphaned edits when an older child
failed during late branch creation. Recovery patches are owner-only files under
`~/.threadkeeper/evolve-recovery/`, and `evolve_git_safety` records the action.
Unknown ownership, a live writer, a closed-unmerged PR, or unreadable required
PR state remains fail-closed. An explicit `THREADKEEPER_EVOLVE_REPO_ROOT` is
never auto-reset.

The default managed checkout is refreshed before every code-producing pass:
after checking that no Evolve git writer is live, it archives and recovers any
eligible orphaned tracked WIP, fetches the configured branch, and checks out the
pinned `THREADKEEPER_EVOLVE_REPO_COMMIT`. Provisioning refuses clone URLs
outside the HTTPS `github.com` allowlist, verifies `HEAD` against that pin before
creating or reusing its virtualenv, and the config watcher ignores source/pin
edits until the process is restarted. The managed clone runs `pip install -e`
and its test suite, so leave auto-clone off
(`THREADKEEPER_EVOLVE_AUTO_CLONE=0`) on shared or multi-user hosts unless that
execution boundary is explicitly acceptable. Explicit
`THREADKEEPER_EVOLVE_REPO_ROOT` checkouts are never refreshed or reset by this
path. Provisioning reserves 5 GiB by default before clone or `.venv` creation
(`THREADKEEPER_EVOLVE_REPO_MIN_FREE_BYTES=0` disables that preflight), and a
contended provisioning lock returns a retryable error after 5 seconds rather
than holding a foreground tool call behind `pip install`. `mp_dashboard()`
reports the managed repository, virtualenv, total, and free-disk sizes. To
reclaim the optional heavyweight virtualenv while retaining the clone, call
`evolve_prune_managed_venv(confirm=True)`; the next managed pass rebuilds it.

**Skip-label gate.** Autonomous issue pickup refuses issues with labels listed
in `THREADKEEPER_EVOLVE_APPLY_SKIP_LABELS` (default
`blocked,needs-design,wontfix,question,discussion,help wanted`). These labels
mean the issue needs human design, discussion, or intervention before a
permission-bypassing implementer should try it. Queue mode excludes those
issues and records `roadmap_issue_skipped` telemetry; exact mode returns
`skipped: label X` for the named issue rather than selecting a different one.
Set the knob to another comma-separated list, or to `off`, to override the
default.

**Author-trust gate (this repo is public).** Any GitHub account can open an
issue, and an open issue's body is injected into the permission-bypassing
implementer child — so **autonomous** pickup is gated on the issue author's
GitHub association. Only issues whose `authorAssociation` is in
`THREADKEEPER_EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS` (default
`OWNER,MEMBER,COLLABORATOR`) are auto-drained; everything else is skipped until
a human promotes it — by applying a label listed in
`THREADKEEPER_EVOLVE_TRUST_LABELS` (empty by default; on a public repo only
collaborators can label, so a trust label is itself a maintainer endorsement).
Automatic pickup also requires the `roadmap` approval label. Naming an exact
issue via `evolve_apply_roadmap_issue(issue_number=N)` bypasses both gates as
explicit promotion. This removes the untrusted input
at the boundary and complements the in-prompt data-fencing of #22/#76. The
public claim comment also carries only an opaque per-host token (a 6-char hash
of the hostname), never the raw hostname/PID/git-rev; the full host identity is
recorded in the local event log for multi-host triage. A visible claim marker is
also not a bearer token: the claim lock accepts it only when the comment's
GitHub `author_association` is in that trusted association set, or when its
author login is listed in `THREADKEEPER_EVOLVE_CLAIM_AUTOMATION_ACTORS`. Missing
author metadata and untrusted marker comments remain visible on GitHub but do
not block roadmap work or affect claim-race resolution.

**Privilege + public-body guard.** Stored evolve suggestions and external
GitHub issue bodies are wrapped in explicit data fences before a privileged
child sees them. The public `spawn()` tool refuses
`permission_mode="bypassPermissions"` regardless of caller-supplied role or
provenance metadata; privileged Evolve launches use private server-owned
capabilities, and public calls need the explicit
`THREADKEEPER_ALLOW_BYPASS_PERMISSIONS_SPAWN=1` operator override. Privileged
Evolve children also get a PATH-prepended `gh` wrapper that scrubs the text of
`gh issue` and `gh pr` publishing commands (create, comment, edit, review,
close, merge) and of `gh api` calls before the real GitHub CLI sees it:
home-directory paths and common token shapes are redacted from titles, bodies,
comments, API fields, and body files, and the command is refused if a known
unsafe pattern remains. `spawn()` also refuses any `permission_mode` the Claude
CLI does not know, and an MCP client may pre-approve for a child only
thread-keeper tools and `Read`, `Glob`, `Grep`. Name more tools in
`THREADKEEPER_SPAWN_PREAPPROVED_TOOLS` to let clients pre-approve them.

Fallback/manual paths remain:

- `evolve_apply_conflicted_pr(pr_number=0)` repairs the oldest conflicted
  same-repo applier PR, or a specific conflicted PR when numbered.
- `evolve_apply_curator_report(report_path="")` applies safe Curator memory
  maintenance when no roadmap issue is being drained.
- `evolve_apply(evolve_id)` still implements legacy promoted
  `evolve_format(...)` suggestions behind a PR and calls
  `evolve_mark_applied(evolve_id, pr_url)`.

Set `THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S>0` to run periodic audit/research
passes and `THREADKEEPER_EVOLVE_APPLY_INTERVAL_S>0` to drain one issue per pass.
Pin the agent/model with `THREADKEEPER_SPAWN__LOOP__EVOLVE_APPLIER` /
`THREADKEEPER_SPAWN__MODEL__EVOLVE_APPLIER`. Single-flight (one applier child at
a time, enforced by a short dispatch file lock plus running-task detection) and
the shared git-writer guard keep code edits and roadmap PR writes from
colliding. Reviewer roadmap-doc PRs also use a parent open-PR preflight and a
daily deterministic `docs/roadmap-audit-YYYY-MM-DD` branch so repeated audit
passes update or skip the existing roadmap PR rather than opening a second one.
Automatic apply passes respect the configured interval so multiple foreground
MCP server startups do not repeatedly spawn workers for the same open issue.
That interval is consumed only by a real child launch or a completed empty
check, including when issues lack approval or have untrusted authors. Their
separate diagnostics remain visible in status. A busy applier,
checkout/GitHub/claim/race error, or refused spawn keeps
the prior cursor and retries on a bounded short cadence; repeated identical
blockers are recorded once until the blocker changes. `evolve_apply_status()`
shows the last attempt, last successful dispatch, and any pending retry time.
Manual tools such as `evolve_apply_conflicted_pr()` and
`evolve_apply_roadmap_issue()` dispatch immediately. If no applier PR is open
and no roadmap issue is startable, the pass falls back to Curator reports and
then legacy promoted `evolve_format(...)` suggestions.

[Back to Thread Keeper](../README.md#guides)
