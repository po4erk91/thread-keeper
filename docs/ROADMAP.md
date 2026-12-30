# Roadmap

The old version of this file described five phases: portability, three-tier
memory, ML-extraction, ACL, federation. The product now supports several
clients, autonomous learning and skills, and optional sync between one user's
machines. A hosted service for independent users remains a separate design
question. Below is the current work and the history behind it.

---

## 2026-12-30 reviewer audit

**Stop reporting labelled skill examples as missing files
([#615](https://github.com/po4erk91/thread-keeper/issues/615)).**

People reviewing skills still receive missing-file warnings for clearly marked
sample filenames. The warnings can distract from real missing inputs and send
later repair work toward a correct skill. Recognize explicit Example and
Examples lists and prose within a bounded hypothetical directory example.
Keep actual links, invoked inputs, and ambiguous or mixed uses checked.

The narrower illustration and application-root controls completed in #518
still pass. Disposable checks reproduced the remaining warnings with synthetic
script, reference, and asset examples and explanatory prose after a sample
tree. The installed skill-creator independently showed the same behavior.
A fenced tree alone was clean; real missing inputs remained findings and
existing resources passed. No skill was changed. The complete issue history,
including rejected work, contained no open issue for this remaining gap.

All five audit areas were checked with healthy and failure controls. Existing
failure reporting, connection cleanup, notice redaction, and claim-ownership
gaps remain tracked. Recorded spending does not yet establish a whole-pass
cost or all later outcomes, so no additional spending issue was justified.
Verification on fetched main passed 86 focused checks, including 11 disposable
probe cases. Checkout imports used temporary databases with background daemons
disabled. This update changes only roadmap documentation; #615 remains
implementation work.

## 2026-12-29 reviewer audit

**Resume scheduled audits when new failures appear
([#614](https://github.com/po4erk91/thread-keeper/issues/614)).**

People relying on automatic audits can miss a newly failing background
operation after an earlier audit completed. A new failure can appear in the
audit's own counters while the scheduler still treats its inputs as unchanged.
Include relevant new failure evidence when deciding whether another audit is
needed. Keep skipping reviews when no useful input has changed.

A disposable check followed the real scheduler, completion recorder, and
applier event writer with model launches intercepted. After a completed audit,
an unchanged check correctly skipped work. A new recognized failure was then
counted by the audit snapshot, but the next due check also skipped work. A
local control included that failure's durable cursor: it started another
review cycle and skipped unchanged inputs again after completion. This is
separate from the failure-display classification in #577. The check establishes
local scheduling behavior, not a production outage.

All five audit areas were checked with healthy and failure controls. Existing
failure reporting, handoff cleanup, skill-notice sanitation, and claim-ownership
gaps remain tracked. Whole-pass cost and some later outcomes remain unknown.
The checks used temporary databases and disabled background daemons. This
update changes only roadmap documentation; #614 remains implementation work.

**Test the changed checkout before reporting success
([#611](https://github.com/po4erk91/thread-keeper/issues/611)).**

People relying on a background worker's test report can receive a passing
result for code the worker did not test. Python settings intended to keep the
memory server on its installed source also reach worker shell commands. In a
separate task checkout, those commands can import the host copy instead of the
changed code. Keep server startup pinned to the intended installation while
making project commands use the checkout they are meant to check.

A disposable check used the real server registration and launcher environment,
with model process creation intercepted. A test passed while the task's module
had an incorrect value because it imported a separate host module. With normal
working-directory lookup, the same test failed against the incorrect task
module and passed after that fixture module was corrected. A separate control
kept the memory server's source and safe-path settings pinned. This confirms
false local validation, not a bad production merge. Preserve the shared-data
startup protection completed in #534 and the exit recorder's installed runtime.

All five audit areas were checked. Existing failure reporting (#577), research
connection cleanup (#603), bounded research reads (#607), skill-notice
sanitation (#588), claim ownership (#596), and research-delivery history (#602)
remain tracked. Whole-pass cost and some later outcomes remain unknown; no
additional spending issue was justified. Verification on fetched main passed
109 focused checks, including seven paired probes, with source identity
asserted, temporary databases, and background daemons disabled. This commit
updates only roadmap documentation; #611 remains implementation work.

**Skip reviews when there is no new useful input.**

People who leave background review running now avoid model calls for routine
replies and for completed repository audits whose inputs have not changed.
Short corrections still enter Shadow review. New repository revisions,
pending suggestions, or selected operational events make another audit
eligible. A worker that exits without a complete audit report remains eligible
for retry; a successful process exit alone does not finish the review.

The follow-up audit verified these controls on fetched main, alongside the
existing quota pauses, bounded retries, and shared Curator research. The
supplied history does not yet establish savings from the new controls or the
cost of a whole pass. No additional spending issue was justified. The other
reproduced findings remain covered by their open issues. This update changes
only roadmap documentation.

## 2026-12-27 reviewer audit

**Keep suggestion review working after enabling sync
([#610](https://github.com/po4erk91/thread-keeper/issues/610)).**

People who enable sync between their machines can lose the ability to promote
or dismiss format suggestions. The migration changes suggestion identifiers to
text, while the review and apply paths still require whole numbers. An already
promoted suggestion can also stop an apply pass before it reaches Curator
reports. Accept both identifier forms throughout these paths, keep older
integer identifiers working, and prevent one suggestion from blocking later work.

A disposable check ran the real migration on a temporary database. Suggestion
decisions and the promoted-suggestion return step worked before migration.
After migration, both raised conversion errors for the same suggestion. This
confirms local behavior; it does not establish that a live user's queue stopped.
The existing issue covers the correction, so no duplicate issue was filed.

**Bound memory used to select the latest research
([#607](https://github.com/po4erk91/thread-keeper/issues/607)).**

People who keep automatic research running can make a normal audit read load
earlier research that it will never use. The reader loads every accepted
handoff, including retained digest bodies, before checking the newest one.
When that newest digest is usable, it returns immediately. Earlier bodies
can therefore be loaded again on later reads while the result stays the same.
Read only the fields needed for validation, examine candidates incrementally,
and release resources after success or failure. Preserve freshness, ownership,
target and hash checks, fallback to a valid older candidate, and retained history.

A disposable check used one valid newest handoff and synthetic older consumed
handoffs within the history window. Increasing unused stored bodies raised
peak Python allocation on three repeated reads without changing the returned
digest. An incremental-iteration control removed that history-sized Python
peak. Allocation fell after each call; this establishes a temporary allocation,
not a permanent leak, measured resident-memory growth, or a production outage.
Artifact retention in completed #349 and polling cleanup in completed #556
remain present. Open #597 covers a separate legacy-queue read; #603 covers
submission-owned connections.

The five audit areas were checked with isolated healthy and failure controls.
Existing failure reporting (#577), shell-startup redaction (#453), claim
ownership (#596), and research delivery history (#602) remain tracked.
Current controls reuse Curator research within a pass, skip completed unchanged
inventories, and bound retries. Full pass cost and some later outcomes remain
unknown, so spending totals alone do not justify another issue. Focused checks
and six paired probes passed with temporary databases and background daemons
disabled. No model worker, external request, or notification ran in the probes.
This update changes only roadmap documentation; #607 remains implementation work.

## 2026-12-20 reviewer audit

**Release database resources after research submissions
([#603](https://github.com/po4erk91/thread-keeper/issues/603)).**

People submitting or retrying automatic research can keep unused database
resources alive after the request finishes. The handoff opens its own
connection and leaves cleanup to later garbage collection. Close that
connection on successful, refused, and failed submissions while preserving
ownership checks, one-shot delivery, content limits, and stale-digest refusal.
This is a separate submission path from the completed polling cleanup in #556
and the remaining Shadow review cleanup in #598.

A disposable check called the registered handoff tool with synthetic research.
An accepted submission and refused replays retained owned connections while
automatic collection was paused. Manual collection released them. An explicit
cleanup control retained none, returned the same refusal, and left the caller's
separate connection usable. Invalid identifier preflight opened no connection.
The probe establishes delayed cleanup; it does not establish a permanent leak,
sustained resident-memory growth, a held writer, or a live outage.

The five audit areas were checked with healthy and failure controls on fetched
main. Existing failure-reporting, queue-read, notice-redaction, claim-ownership,
and research-history findings remain covered by their open issues. Complete
pass cost and some later outcomes remain unknown, so no additional token-waste
issue was justified. Focused checks and paired probes passed with temporary
databases and background daemons disabled. No model worker, external request,
or notification ran in the probes. This update changes only roadmap
documentation; #603 remains implementation work.

## 2026-12-19 reviewer audit

**Keep completed research visible after its digest expires
([#602](https://github.com/po4erk91/thread-keeper/issues/602)).**

People comparing background work can see research that an audit already used
reported as lost once its digest becomes too old to reuse. The same handoff
then disappears from the researcher's recorded results, making spend comparisons
less reliable. Preserve the earlier delivery and consumption record while
continuing to refuse stale research. Keep genuinely failed or undelivered work
separate, and leave missing evidence unknown.

A disposable paired check followed the real handoff writer, fresh-digest reader,
consumption recorder, expiry reader, and both reporting consumers. Expiry changed
the reports from delivered to lost even though the consumption receipt remained.
A local counting correction preserved that receipt in the reports and still
refused the stale digest. Fresh accepted, undelivered expiry, and failed-launch
controls retained their expected outcomes. This proves local reporting behavior;
it does not identify the cause of any particular production loss count.

The other checks confirmed existing follow-ups for failure visibility (#580),
waiting queue reads (#597), delayed Shadow connection release (#598), skill
notice redaction (#588), and claim ownership (#596). Current controls skipped
unchanged scheduled work, paused after quota failures, restricted research tools,
and released Evolve and Curator polling connections. Whole-pass cost and some
later outcomes remain unknown. No additional issue or legacy queue decision was
warranted.

Verification used focused tests and paired probes on fetched main, with temporary
databases and background daemons disabled. No worker, web request, or notification
ran in the probes. Private usage figures remain outside this roadmap. This update
changes only roadmap documentation; #602 remains implementation work.

## 2026-12-18 reviewer audit

**Show confirmed failures when a worker's exit code is missing
([#599](https://github.com/po4erk91/thread-keeper/issues/599)).**

People checking background work can see an empty failure history after a
worker stops because its subscription quota is exhausted and its exit code
was not captured. The notifier already recognizes this case from the captured
log, but status excludes every task with a missing code. Share the existing
eligibility rule so both consumers agree. A missing code alone must remain
unknown; keep clean or unavailable logs out of the failure list and preserve
redaction, limits, and read-only access. This is remaining status work after
completed #257, separate from the loop-summary and event-selection gaps in
#577 and #580.

Disposable paired checks confirmed the missing status entry and the notifier's
existing detection. A known nonzero code restored the entry; clean-log and
zero-exit controls stayed out of failures. Stored rows remained unchanged.
The audit also rechecked the tracked memory, presentation, and claim-ownership
gaps listed below. Current scheduling controls skipped unchanged work and
paused after quota failures. Whole-pass cost and comparison outcomes remain
partly unknown; no new token-waste issue was justified. Private usage figures
stay outside this roadmap.

Verification on fetched main: 489 focused regression checks and 18 disposable
probe cases passed with temporary databases and background daemons disabled.
These checks establish local behavior, not a live failure, model quality, or
delivered notifications. This update changes only roadmap documentation.

## 2026-12-17 reviewer audit

The audit adds the remaining Shadow review cleanup and links the existing
follow-ups below.

- **Release database resources after Shadow review checks
  ([#598](https://github.com/po4erk91/thread-keeper/issues/598)).** People who
  leave background review running can retain unused database connections
  between checks, even when there is no new conversation text. Close the
  owned connection on waiting, empty, failed, and other exits before the
  observer sleeps. Paired checks showed delayed release until garbage
  collection, without a held writer lock or evidence of a permanent leak or
  growing process memory. The completed Evolve and Curator cleanup in #556
  remains effective; Shadow was outside that fix.
- **Keep review inputs small
  ([#597](https://github.com/po4erk91/thread-keeper/issues/597)).** People with
  many older format suggestions can make a due audit load the whole queue
  before its review input is capped. Waiting checks now skip suggestion reads.
  The remaining work is to bound queue reads and
  text preparation for a due audit. The reproduced allocation is temporary;
  it does not establish a growing memory leak. The completed
  polling-connection cleanup in #556 remains effective.
- **Mask sensitive text in successful skill notices
  ([#588](https://github.com/po4erk91/thread-keeper/issues/588)).** A skill's
  heading can reach the status feed without the display protection used by
  other notices. Apply the same protection before returning the success
  result, while preserving the original skill and useful heading text.
- **Respect another machine's claim before assigning work
  ([#596](https://github.com/po4erk91/thread-keeper/issues/596)).** The applier
  can start a second worker when its claim recheck sees only another owner's
  active claim. Check ownership before accepting that response. Keep the
  existing handling of empty responses, competing claims, and failed reads.

Failure reporting remains tracked in #577 and #580. Isolated checks confirmed
the missed error classification and the failure-history limit, with healthy
controls. Research isolation, failed-handoff recovery, required-tool checks,
and the completed Curator scheduling and quota-pause work also passed their
focused checks. No external research digest or legacy suggestions were
available for this pass.

Token accounting was checked separately from useful outcomes. Fresh dialog
windows and completed, unchanged Curator work did not cause duplicate model
dispatch in the isolated controls. Some historical usage and the links from
whole passes and skill comparisons to useful results remain unknown; a low
acceptance rate or a high token total alone did not justify another issue.
Private usage figures stay outside this roadmap.

Verification used disposable databases with background daemons disabled and
intercepted worker and external calls. It establishes local behavior, not
production model quality or delivered notifications. This update changes only
roadmap documentation.

## 2026-12-16 reviewer audit

**Keep failure history visible during normal activity
([#580](https://github.com/po4erk91/thread-keeper/issues/580)).**

People checking background work can see an empty failure history while a
recent failure is still inside its one-hour window. Status selects the newest
30 pass events before checking which are failures, so normal activity from
another loop can hide it. Apply the result limit to qualifying failures while
keeping reads bounded, ordered, and free of side effects. Preserve expiry,
redaction, notification controls, and project access. This follows the completed
reporting work in #257; #577 separately covers unrecognized failure summaries.

A disposable probe used the real Evolve and Curator event writers and the
shared status snapshot. A recognized failure remained visible after 29 normal
events and disappeared after 30 or 60. The source row stayed inside the window;
the notifier's separate scanner and a larger-limit control still found it.
An expired-failure control stayed absent, and the reads changed no durable
rows. No worker, external request, or notification ran. This establishes local
selection behavior, not a production outage or failed macOS delivery.

The full paginated issue history, including rejected work, was checked before
filing. The supplied research leads remain covered by existing evidence and
answer evaluation, temporal and forgetting fixtures, memory authority checks,
and MCP annotation and protocol coverage. No additional research issue or
legacy queue decision was needed.

Verification: 509 focused Evolve, Curator, status, connection-lifecycle,
research-launch, memory-evaluation, authority, annotation, protocol, and
documentation checks passed. One semantic smoke check was excluded; these
offline checks do not establish hybrid retrieval quality or live model behavior.
All checkout imports used isolated temporary databases with background daemons
disabled. This change updates only roadmap documentation.

## 2026-12-15 reviewer audit

**Report failed background checks accurately
([#577](https://github.com/po4erk91/thread-keeper/issues/577)).**

People monitoring background work can see healthy status and no failure entry
when an inventory or GitHub read fails before review starts. Curator inventory
errors, reviewer backlog-read errors, and applier issue-fetch errors are treated
as neutral outcomes by the shared reporting classifier. They can replace the
last successful pass used for health checks. Recognize these failures across
health, failure history, and notification eligibility while preserving normal
waiting outcomes, retry timing, redaction, and read-only status behavior.
The supervision and notification work in #114 and #257 remains complete;
this follow-up covers the missed outcome families.

A disposable probe ran all three real pass producers with synthetic dependency
failures, a live-thread observation, and an older successful pass. Each reported
healthy status and no failure entry. A test-bench classifier control preserved
the older success, restored the stale verdict, and exposed one failure entry
for each case. Normal waiting and existing error controls kept their behavior,
and status reads changed no durable rows. The probe launched no worker,
external request, or notification.

Audit verification on fetched main: 580 focused offline checks passed, with one
semantic smoke check excluded. The research leads remain covered by existing
memory evaluation, temporal fixtures, authority and forgetting checks, and MCP
schema and protocol coverage. No additional research issue or legacy queue
decision was needed. All checkout imports used isolated temporary databases
with background daemons disabled. These checks do not establish hybrid
retrieval quality or live model behavior.

## 2026-12-14 reviewer audit

**Restore private security reporting
([#543](https://github.com/po4erk91/thread-keeper/issues/543)).**

The December 14 audit found that private reporting was disabled. People
trying to use the GitHub form saw a 404. See [SECURITY.md](../SECURITY.md)
for current reporting instructions and #543 for the follow-up.

## 2026-12-13 reviewer audit

**Keep newer issues visible to duplicate checking
([#570](https://github.com/po4erk91/thread-keeper/issues/570)).**

Maintainers can receive repeated requests once the history grows past 1,000
issues. The released reviewer fetches all pages, then keeps only the oldest
1,000 non-PR issues and reports a successful check. Newer issues outside the
local ledger can therefore be filed again, including work already rejected.
The correction proposed in [#586](https://github.com/po4erk91/thread-keeper/pull/586)
checks all fetched non-PR issues without truncation, preserving the existing
gate, locking, redaction, and request-budget controls. The applier's separate
candidate-selection window remains outside this follow-up to completed
#103, #527, and #548. As of the December 28 audit, the issue and pull request
remain open; the correction has not been released.

A disposable probe supplied 1,001 issues through the real history parser and
publication gate. The final issue produced an intercepted create request for
open, completed, and `not_planned` states. Retaining all records blocked each
duplicate and still allowed unrelated work. The live repository is below the
threshold; this is a reproduced scale boundary, not an observed public
duplicate. The probe verified checkout-source identity, used temporary data
with background daemons disabled, and launched no worker or external request.

**Completed in v0.31.15: keep repository audits available without public-research credentials
([#566](https://github.com/po4erk91/thread-keeper/issues/566)).**

People using subscription authentication can lose automatic repository reviews
because isolated public research now requires an API key. A refused research
launch preserves its phase, so repeated checks never reach the separate web-free
audit. Give persistent research-unavailable outcomes a bounded route to an audit
with no external digest, while preserving transient retries, backlog limits,
current-base preparation, and the research privacy boundary. Recheck research
eligibility on a bounded schedule so a compatible setup can restore the cycle.
The completed fallback records the refusal, runs the guarded audit without a
digest, and retries research at the next review interval. Temporary capacity
refusals continue to retry research without consuming the review slot.

A disposable probe ran the real reviewer and research preflight three times
without an API key. It recorded three failed handoffs, no task reservations,
and no audit dispatch. An empty-digest phase-selection control reached the audit.
No worker or external request ran; temporary data and disabled background
daemons kept the check isolated. This is a persistent capability gap after
completed #545, separate from the transient cursor fix in #356.

Verification for this follow-up: 467 focused Evolve, Curator, status,
research-launch, authority, annotation, memory-evaluation, and documentation
checks passed, together with the paired credential/phase probe. One semantic
smoke check was excluded; these offline checks do not establish hybrid
retrieval quality or live model behavior. All checkout imports used isolated
temporary databases with background daemons disabled.

**Completed in v0.31.14: sanitize background diagnostics in status feeds
([#563](https://github.com/po4erk91/thread-keeper/issues/563)).**

People checking background work can receive a credential value or private home
path from an error in the normal status feed, even though its failure
notification is scrubbed. The completed child-log protection in #299 remains
in place. Loop-event diagnostics took a separate route through `last_summary`
and the displayed `work` fallback. The shared status snapshot now sanitizes them before
structured or formatted output, preserving useful error codes, stored
diagnostics, classification, timestamps, and read-only behavior. Project
visibility remains separate work in #513.

A disposable paired probe injected a synthetic dependency error through the
real reviewer pass. Status JSON and formatted text retained its fake credential
and home path; the existing notification control removed both. A test-bench
sanitizer control made both status formats clean while preserving behavior and
stored data. No model worker, notification, or external request ran. The probe
used temporary data with background daemons disabled and does not establish a
production disclosure.

**Completed in v0.31.13: keep public research reporting inside its checked handoff
([#560](https://github.com/po4erk91/thread-keeper/issues/560)).**

People using automatic roadmap research previously could receive unreviewed
web-derived messages in active conversations. Research now reports only through
its checked digest handoff, so the audit can review findings before they reach
other work. The researcher's tool catalog and launch permissions exclude
general peer reporting, and worker recovery preserves those restrictions.
Ordinary child coordination, handoff ownership, and content limits remain in
place. The separate local-reader restriction is complete in v0.31.6 (#545).

A disposable paired probe intercepted the original launch path. The then-current
read-only research grant allowed the registered broadcast tool to store a
synthetic all-session signal. A handoff-only policy control launched with no
broadcast capability and still submitted its digest; both digest controls
were accepted. No worker, live peer message, or web request ran. Existing
inbox fencing remains in place; this check does not show message-driven
action execution. Current launch-policy checks cover restricted research,
accepted and rejected handoffs, and recovery without widening permissions.
The October 1 entry below also records the completed reporting restriction.

**Existing follow-ups now visible here**

- **Release polling connections between background checks
  ([#556](https://github.com/po4erk91/thread-keeper/issues/556)).** In v0.31.11,
  [PR #569](https://github.com/po4erk91/thread-keeper/pull/569) closes the
  connections Evolve and Curator open for polling and dispatch, including on
  errors and before sleep. Connections supplied by the caller stay open.
  The earlier lesson-read fix in #533 is complete in v0.31.1.
- **Deliver memory updates to modern listeners
  ([#557](https://github.com/po4erk91/thread-keeper/issues/557)).**
  In v0.31.12, modern `subscriptions/listen` streams receive content-free,
  filtered updates for committed memory changes independently of legacy
  subscriptions. The shared poller stops when all memory listeners leave;
  legacy subscriptions and pull-only clients continue to work.

The full paginated issue history, including rejected work, was checked before
filing. The research leads map to existing evidence/answer scoring, temporal
and operational fixtures, authority/forgetting checks, annotations, and
protocol coverage. The modern subscription gap already has #557. No extra
research-specific issue was warranted, and there were no pending legacy
suggestions. Curator batch audit slices (#413) and protected-lesson freshness
flags (#372) are delivered; the older entries below now say so.

Verification: all 519 focused Evolve, Curator, status, research-launch,
memory-authority, annotation, resource, evaluation, SDK, and documentation
regressions passed, along with both disposable reporting probes. The semantic
smoke case was excluded. These checks cover offline behavior, not hybrid
retrieval quality or live model actions. All checkout imports used temporary
databases with background daemons disabled. This change updates only roadmap
documentation; the linked implementation work remains open.

## 2026-12-12 reviewer audit

**Completed in v0.31.8: keep status summaries accurate when worker details are limited
([#552](https://github.com/po4erk91/thread-keeper/issues/552)).**

People monitoring background work could see lower memory totals and an idle
review loop when a worker was outside the displayed rows. Status now counts
workers, sums cached memory, and determines each loop's activity independently
of the detail limit. It reports omitted rows and keeps the existing access
limits and read-only behavior. Project access remains separate work in #513;
the budget measurement fixes in #93 remain complete.

A disposable probe with two running workers reported one worker and 200 MiB
at a one-row limit, but two workers and 300 MiB with a larger limit. Curator
changed from idle to running without any task change. With 51 workers, the
default 50-row limit also hid the oldest Curator worker from its loop summary.
An ended-worker control stayed excluded, and the reads changed no durable
rows. These are synthetic cached values, not process-memory measurements; the
probe launched no worker or external request.

Verification: 499 focused Evolve, Curator, status, research-launch, authority,
memory-evaluation, annotation, tracing, resource, and documentation checks
passed, along with the paired status probe. One semantic smoke check was
excluded; this does not establish hybrid retrieval quality or live model
behavior. All checkout imports used temporary databases with background
daemons disabled.

**Completed in v0.31.6: keep local files out of Evolve's public research
([#545](https://github.com/po4erk91/thread-keeper/issues/545)).**

Evolve public research now receives a fixed, bounded public overview and no
general file or memory readers. The web-free audit retains source inspection.
The checked handoff and Curator's separate research boundary remain in place.

A disposable probe intercepted the real launch path. Evolve enabled `Read`,
`Glob`, and `Grep` with `WebSearch` and `WebFetch` under `dontAsk`; the Curator
control enabled none of those local readers. A narrower Evolve policy in the
probe removed them while preserving its approved handoff and reporting tools.
This verifies launch permissions, not successful data export. The probe used
synthetic data and a temporary database with background daemons disabled; it
launched no model workers or external requests.

Verification: 396 Evolve, Curator, and status regressions, 39 memory-authority,
annotation, tracing, and evaluation checks, and two documentation checks
passed. The semantic smoke case was excluded; this audit did not verify
hybrid retrieval or live model behavior.

The full issue history, including rejected work, was checked before filing.
The October Evolve research entry had been mapped to closed #355, whose fix
applies only to Curator. Issue #545 now gives that remaining work an open
tracker. The supplied research leads remain covered by separate evidence and
answer evaluation, temporal retrieval checks, authority and forgetting
fixtures, MCP annotations, and bounded private tracing. No additional
research-specific issue was warranted. There were no pending legacy
suggestions.

**Serialize overlapping issue submissions (implemented in v0.31.7,
[#548](https://github.com/po4erk91/thread-keeper/issues/548)).**

The issue gate now serializes the history check, publication, and ledger
recording for callers sharing a local store. An overlapping call can retry after
the first finishes. The existing safety and GitHub budget checks remain in
place, without a database write transaction during network calls. Separate
stores on different machines are not coordinated.

A controlled local probe captured two overlapping create requests and two
filed events, while the ledger held one row. A serialized test-bench control
captured one create, deferred its competitor, skipped the duplicate on retry,
and still allowed an unrelated title. The probe intercepted GitHub writes and
used synthetic content and a temporary database with background daemons
disabled. It launched no worker and made no external request.

Verification for this follow-up: 396 Evolve, Curator, and status regressions,
72 memory-authority, annotation, tracing, resource, and evaluation checks, and
both disposable concurrency probes passed. One semantic smoke check was
excluded; these results do not establish hybrid retrieval quality or live
model behavior.

## 2026-12-11 reviewer audit

The following findings have implementation issues. Their
earlier entries referred to completed work, so the automatic implementer could not
pick them up:

- **Completed in v0.30.13: warn before learned advice changes user-wide CLI
  settings ([#523](https://github.com/po4erk91/thread-keeper/issues/523)).**
  The existing owner-review screen recognizes add/edit advice for supported
  user-level CLI paths while keeping inspection and project-local cases clean.
- **Completed in v0.30.14: refresh briefs after a remembered preference changes
  ([#524](https://github.com/po4erk91/thread-keeper/issues/524)).** Replacing
  a visible claim now tells subscribed clients to refresh their brief. Updates
  carry no claim content and rolled-back writes remain silent.
- **Completed in v0.30.15: bound Shadow review's conversation-input memory
  ([#525](https://github.com/po4erk91/thread-keeper/issues/525)).** The shared
  host reads conversation bodies incrementally while preserving window output,
  filters, and cursor progress.
- **Completed in v0.30.16: reject repeated issue titles when the evidence changes
  ([#527](https://github.com/po4erk91/thread-keeper/issues/527)).** A new
  evidence body no longer hides a matching normalized title, including
  requests already rejected. Unrelated work remains eligible.
- **Completed in v0.30.18: check required tools before starting background work
  ([#528](https://github.com/po4erk91/thread-keeper/issues/528)).** An audit
  worker needs the tools to record its findings. Dispatch now checks each
  phase before reserving capacity, while preserving the parent's limits.

The first three gaps reproduced on current main with paired controls. The
probes used synthetic data and temporary databases with background daemons disabled;
they launched no workers or external requests. All 142 focused regressions
and three disposable probes passed. These checks cover local behavior, not
production incidents or measured process RSS.

Further paired checks reproduced the title and worker-capability gaps. All
110 focused regressions and five disposable checks passed. The title probes
intercepted GitHub creation and checked stored skip telemetry; the worker probe
intercepted process creation and inspected task reservations and the restricted
child configuration. They used synthetic data and temporary databases with
background daemons disabled, and launched no model workers or external requests.

The full issue history, including rejected work, was checked before filing.
The research leads overlap the existing memory outcome/temporal evaluation,
bounded evidence windows, annotations, and dual-era protocol tests. No new
research-specific issue was warranted. The log-read bound in #512 is complete
in v0.30.10; task-content scope and the other linked follow-ups remain open.

Three older roadmap items gained implementation issues:

- **Completed in v0.31.0: reuse public research within one Curator pass
  ([#532](https://github.com/po4erk91/thread-keeper/issues/532)).** Every
  eligible skill batch now shares one verified public digest and one bounded
  retry budget. Each evaluator keeps its own authorization, and unavailable
  research keeps the review advisory.
- **Completed in v0.31.1: release lesson-read connections promptly
  ([#533](https://github.com/po4erk91/thread-keeper/issues/533)).** Repeated
  lesson lookups now release owned connections on success, early returns,
  and errors while preserving consultation counts and authorized
  maintenance-read neutrality.
- **Completed in v0.31.2: protect shared memory during branch development
  ([#534](https://github.com/po4erk91/thread-keeper/issues/534)).** Unmerged and
  modified checkouts must use explicitly isolated development data.

All 21 focused regressions and three disposable probes passed. Two synthetic
Curator batches dispatched the same public brief; worker creation was
intercepted. Twenty lesson lookups retained twenty connections with automatic
collection paused; explicit collection and an explicit-close control released
them. Simulated ordinary and task package locations passed the database guard,
while the managed-layout control was refused; the ordinary-layout case then
bootstrapped a temporary database. These checks used synthetic data and
temporary databases with background daemons disabled. They launched no model
workers or external requests and do not establish production impact.

Two older roadmap gaps gained issues, and a separate memory allocation gap
was verified:

- **Completed in v0.31.3: keep unavailable skills out of patch recommendations
  ([#538](https://github.com/po4erk91/thread-keeper/issues/538)).** When the
  main catalog fails, review context no longer recommends a skill whose source
  is missing or unavailable. A restored file stays out of both routes until
  validation clears its unavailable state. Owner listings show the recovery
  action. The availability and cleanup work in #373 is complete.
- **Define required and optional skill roots
  ([#539](https://github.com/po4erk91/thread-keeper/issues/539), needs design).**
  An empty configured root produces a missing-copy warning for every skill,
  even when persistent consumer copies match. Agree how an intentionally
  unmaterialized workspace root is declared optional and report that gap once.
  Use the same policy for writes and audits; empty or failing required roots
  must retain their per-skill failures. Verified writes from #388 remain in
  place until a deliberate policy changes the root requirements.
- **Completed in v0.31.4: bound memory while verifying skill copies
  ([#540](https://github.com/po4erk91/thread-keeper/issues/540)).** Managed
  write verification streams assets while preserving per-file hashes, copy
  checks, and failure results. Metadata still grows with entry count. Curator's
  separate streamed audit hashing from #437 is complete.

All 47 focused regressions and three disposable probes passed. The routing
probe covered missing sources, real review fallback, and restoration before
and after validation. Three matching synthetic skills gained three missing-copy
findings when one empty root was added; a missing required-copy control gained
one. Write-manifest hashing used about 1 MiB and 16 MiB of peak Python
allocations for 1 MiB and 16 MiB assets; the existing streamed audit helper
used about 70 KiB for the larger tree. These are allocation measurements, not
process RSS. All probes used synthetic data and temporary databases with
background daemons disabled, and launched no model workers or external
requests.

The research leads remain covered by separate evidence/answer scoring,
full-store correction and forgetting checks, private bounded tracing, and
machine-readable resource freshness. Production MCP uses stdio; HTTP is a
test-only conformance transport. No new research-specific issue was warranted.

## 2026-12-10 reviewer audit

Verified follow-ups were recorded; task-content scope and cached status reads
remain open. Their earlier roadmap entries linked only to comments on closed
issues, which the automatic
implementer does not pick up:

- **Completed in v0.30.6: keep obsolete Curator advice retired
  ([#506](https://github.com/po4erk91/thread-keeper/issues/506)).** Replaced
  reports stay out of the queue after cleanup, and their frozen bodies can
  expire while pending work and recovery material remain protected.
- **Completed in v0.30.7: review current code before filing findings
  ([#507](https://github.com/po4erk91/thread-keeper/issues/507)).** The audit
  verifies a freshly fetched configured base in its isolated worktree before
  launch, while the managed provisioning checkout remains pinned.
- **Completed in v0.30.8: recover exited safety threads
  ([#508](https://github.com/po4erk91/thread-keeper/issues/508)).** The shared
  host now monitors and restarts the spawn watchdog and memory guard when
  enabled. Status reports their liveness without starting work.

- **Completed in v0.30.9: keep research workers within their approved access
  ([#511](https://github.com/po4erk91/thread-keeper/issues/511)).** Research
  uses a restricted Claude launch with a narrow tool set and checked handoff;
  unsupported adapters are refused before a worker is reserved.
- **Completed in v0.30.10: bound memory while returning worker logs
  ([#512](https://github.com/po4erk91/thread-keeper/issues/512)).** Completion
  and line-tail reads use bounded byte suffixes before decoding. Long lines
  and requests for all lines stay bounded, omitted output is marked, and safe
  file access remains in place.
- **Keep worker output within its project
  ([#513](https://github.com/po4erk91/thread-keeper/issues/513)).** Task prompts
  and logs can cross the existing project boundary, including under a saved
  read-only child grant. Apply the current scope limits before returning
  content or opening logs; keep whole-system capacity counts content-free.
- **Completed in v0.31.5: let read-only workers read cached status
  ([#517](https://github.com/po4erk91/thread-keeper/issues/517)).** The status
  tool and resource read the existing budget cache without schema setup and
  retain the same access limits.
- **Keep unapproved work on the normal schedule (completed in v0.30.12,
  [#519](https://github.com/po4erk91/thread-keeper/issues/519)).** A successful
  check with only unapproved or untrusted work consumes the configured
  interval while keeping separate diagnostics and the existing approval rules.

The December 6 legacy-suggestion retry finding is resolved on current main:
an explicit abort or the finished-attempt limit returns the suggestion to the
reviewer, allowing later work to proceed. The matching two regression tests
passed. Do not promote a returned suggestion again; file remaining work as an
issue or dismiss it with the reason.

The research leads remain covered by evidence-versus-answer evaluation and
temporal cases (#71, #347), poisoning and full-store forgetting checks (#338,
#371), and MCP annotations and read-purity tests (#67, #348). Approved worker
recovery (#502) is complete in v0.30.17; proposal erasure (#503) remains open.
These leads do not justify duplicate issues.

Verification: three disposable probes reproduced the follow-up gaps, and 34
existing focused report, retention, liveness, worktree, retry, memory-lifecycle,
and annotation tests passed. The probes used temporary databases, disabled
background daemons, and launched no model workers or external requests. They
show local behavior, not a production incident; the report-cleanup replay used
count protection disabled.

Follow-up verification used three current-main disposable probes for adapter
translation, log-reading allocations, and task-content scope. An 8 MiB log
produced the same short replies as a 64 KiB log, while peak Python allocations
grew to about 16 MiB for completion and 50 MiB for a line tail. A bounded-suffix
control preserved completion output at about 0.13 MiB. The scope probe exposed
an unrelated project's synthetic task prompt and log; the existing recall
predicate selected only the allowed task. These probes launched no workers or
external requests and used temporary databases with background daemons disabled.

Further checks reproduced the status-read and reference-classification gaps,
plus the extra retry for missing approval, untrusted authors, and both together.
All five disposable probes passed their paired controls, and 37 existing focused
regressions passed. The probes used synthetic data, temporary databases, and
disabled background daemons; they launched no workers or external requests.

## 2026-12-09 reviewer audit

**Completed in v0.30.5: report a timeout after its final retry
([#501](https://github.com/po4erk91/thread-keeper/issues/501)).**
Stopped workers now appear in failure history and are eligible for a notice
when retry chains are exhausted or disabled. Successful continuations and
self-managed recovery remain quiet; existing notification controls apply.

## 2026-12-08 reviewer audit

**Completed in v0.30.17: preserve approved access during timeout recovery
([#502](https://github.com/po4erk91/thread-keeper/issues/502)).**

This covers the recovery gap after
[#355's completed research privacy fix](https://github.com/po4erk91/thread-keeper/issues/355#issuecomment-7503806816).

People expecting a timed-out worker to continue its assignment can receive a
replacement that cannot finish or has broader tool access. Recovery restores
the task's role but rebuilds only part of its approved launch policy. The
documented read-only retry default correctly blocks durable writes, including
the completion record required by an approved writer's assignment.

A disposable probe used the real launch and authorization paths while
intercepting process creation. An approved maintenance writer recorded
completion, but its continuation received read-only memory access and the same
completion tool refused it. A research continuation regained memory-search
preapproval that its initial launch excluded. Its new identity also failed the
pending digest's owner check. This verifies launch configuration and local
authorization, not data export or a production incident. Eight existing focused
launch, ownership, and watchdog tests passed without covering this combined
recovery path.

Continuations now use the verified access, namespace and tool restrictions from
their approved launch. Pending handoffs transfer with fresh credentials, and the
old writer loses access. Missing, inconsistent or unverifiable authority stops
the retry before reservation. Existing tasks without a policy record cannot be
recovered this way. Timeout verdicts, retry limits and admission checks remain.
This extends the research boundary and task-grant work in #263, #366 and #385.

**Keep forgotten proposals from restoring erased text
([#503](https://github.com/po4erk91/thread-keeper/issues/503)).**

This extends the selective erasure already delivered in
[#104](https://github.com/po4erk91/thread-keeper/issues/104#issuecomment-7530664595).

People who forget a session can still find the same text waiting for memory
review. Approving that old proposal can restore it to active memory. The
proposal queue added by #385 is outside the current erasure plan, even when
the source conversation and its task are removed.

A disposable probe called the real proposal, forget, and approval tools. It
removed the synthetic source dialog and task, but the pending proposal kept
its full arguments. The dry-run report did not count proposals. Approval after
erasure succeeded and recreated the quote in verbatim memory. Six existing
focused erasure and proposal-review tests passed without covering this sequence.
The probe used a temporary database with background daemons disabled and
launched no worker or external request.

Extend the existing erasure plan to affected proposal arguments and results,
including decided records. Resolve their source through child/task provenance,
stop later approval from replaying erased proposals, and coordinate approvals
already applying and source children still running. Preserve unrelated work and
keep only bounded, content-free audit metadata where needed. Add the composed
proposal, erasure, approval, and restart case to #371's lifecycle evaluation,
with an unrelated-proposal control, and document the proposal-erasure boundary.

## 2026-12-07 reviewer audit

**Completed in v0.30.6: keep superseded Curator reports retired after cleanup
([#506](https://github.com/po4erk91/thread-keeper/issues/506), remaining work after
[#349](https://github.com/po4erk91/thread-keeper/issues/349#issuecomment-7475936661)).**

People who enable audit cleanup can keep obsolete memory snapshots
indefinitely. With age-only retention, advice replaced by a newer audit can
also return to the automatic queue after the newer audit is deleted. The
applier selects the newest endorsed pass, but leaves older batches marked
unapplied. Retention protects those batches, and deleting the newer pass loses
the evidence that kept the old reports out of the queue.

A disposable synthetic probe selected only the newer report, marked it
applied, and confirmed an empty queue. The two older reports and 4,800
characters of frozen batch text remained. With a one-day retention window and
count protection disabled, two later cleanup passes removed the newer pass;
both older reports then became selectable again. The probe did not exercise
the default count protection, launch a model worker, or send an external
request.

Supersession is now recorded separately from successful application and used
by both selection and cleanup, even after newer pass records expire. Obsolete
bodies follow the configured retention window while current pending work,
active workers, retryable passes, and recovery material stay protected.
A cross-path regression covers both retention policies, cleanup, and restart.

## 2026-12-06 reviewer audit

**Completed in v0.30.8: bound failed promoted-suggestion attempts
([#365 follow-up](https://github.com/po4erk91/thread-keeper/issues/365#issuecomment-7453256131)).**

People keeping improvement ideas in the legacy queue no longer pay for the
same unfinished change indefinitely while later ideas wait. An explicit abort
returns the suggestion to the reviewer after its child finishes. A suggestion
that stops without recording a pull request returns after the configured
finished-attempt limit. The saved return reason tells the reviewer whether to
file remaining work as an issue or dismiss it; returned suggestions must not
be promoted again. Successful work still requires a pull request before it is
marked applied. The focused abort, limit, and later-item progress regressions
pass on current main.

## 2026-12-05 reviewer audit

**Review current code before filing findings
([#507](https://github.com/po4erk91/thread-keeper/issues/507), remaining work after
[#128](https://github.com/po4erk91/thread-keeper/issues/128#issuecomment-7437700618)).**
Completed in v0.30.7; the original finding follows.
People relying on the roadmap audit can receive findings about code that has
already changed. The managed repository stays at its provisioning pin, and a
reviewer worktree starts there. The reviewer prompt asks for code/doc reads
before it asks for current-main preparation; that preparation is part of the
optional roadmap PR output. An audit that needs no docs branch can therefore
keep reading the old snapshot.

A paired disposable Git probe called the real worktree planning and creation
helpers. The resulting worktree read the old synthetic file; selecting the
existing remote-main ref made the control read the newer file. The probe
launched no model worker and made no external request. Prepare and verify the
isolated audit snapshot at the fetched configured base before any audit reads
or issue filing, including passes that need no documentation change. Report
preparation failures without silently using the old snapshot. Preserve the
provisioning pin, operator-owned checkout safety, and existing roadmap PR reuse.
Cover successful preparation and failure with a disposable Git fixture.

## 2026-12-04 roadmap status

This is the current status of the work below. Earlier dated audits retain the
findings and plans from those dates.

**Delivered since the previous status**

- **Deployment and access limits, documented in v0.30.4
  ([#491](https://github.com/po4erk91/thread-keeper/issues/491)).** The
  architecture distinguishes optional equal-trust sync from hosted multi-user
  access and describes the existing memory controls and their limits. The
  task-access follow-ups below remain open.

- **Task log access, released in v0.30.3
  ([#478](https://github.com/po4erk91/thread-keeper/issues/478)).** Log reads
  require a registered task and stay inside its task spool. Unknown or invalid
  task IDs and unsafe file or directory links are refused without changing
  permissions. The project-access and log-memory follow-ups below remain open.
- **Shared host settings, released in v0.30.8.** The background host now
  respects loop settings in the shared environment file even when the client
  that starts it has different values. One client's settings no longer replace
  the shared cadence for every session.
- **Schedule after a restart, released in v0.30.8.** The reviewer, Curator,
  and probe now wait until their saved pass is due after a host restart. A check that
  finds work is not due no longer adds a whole interval to that wait. The
  safety-thread supervision follow-up below was completed in v0.30.8.
- **Public text redaction, released in v0.30.8.** The GitHub wrapper now
  covers titles, body files, piped text, edits, reviews, and API text fields.
  The shell-startup gap in
  [#453](https://github.com/po4erk91/thread-keeper/issues/453) remains open:
  broader coverage inside the wrapper does not keep a login shell from
  replacing its command route.

**Completed in v0.30.2:** [#486](https://github.com/po4erk91/thread-keeper/issues/486)
keeps one memory subscription per connection and URI. Unsubscribe and connection
teardown now release the matching subscriptions.

**Safety-daemon supervision follow-up (completed in v0.30.8)
([#508](https://github.com/po4erk91/thread-keeper/issues/508), remaining work after
[#114](https://github.com/po4erk91/thread-keeper/issues/114#issuecomment-7020468533))**

People relying on memory limits and hung-worker recovery can lose those checks
if a safety daemon thread exits while the host stays alive. The existing
supervisor covers the registered learning loops, but its registry omits the
spawn-budget watchdog and memory guard, along with several other host starters.
Both safety starters still return on a stale `_started` flag without checking
whether their thread is alive.

A disposable probe confirmed that neither safety daemon was observed or asked
to restart. With the same stale flag and dead-thread condition, a registered
extract-daemon control requested a replacement. Thread creation was intercepted;
the probe launched no real daemon or worker and does not show a production outage.

Complete the existing supervision work by covering the safety daemons and
documenting any intentional exclusions from the host starter list. Preserve
each daemon's full enable conditions, keep disabled loops disabled, prevent
duplicate live threads, and keep status reads free of restart side effects.
Add registry-coverage and paired dead-thread restart checks.

**Research-worker adapter follow-up
([#511](https://github.com/po4erk91/thread-keeper/issues/511), remaining work after
[#263](https://github.com/po4erk91/thread-keeper/issues/263#issuecomment-6987695579))**

People who select Codex or Copilot for web research can give the researcher
broader file and tool access than requested. The authenticated digest handoff
is implemented, but the native worker launch does not enforce the same file
restriction on these routes.

A disposable probe captured commands from the real Evolve research launcher
and spawn path without starting a model or worker. Both requests excluded
`Bash`, `Edit`, and `Write`, and kept durable memory read-only. Codex enabled
web search with a `workspace-write` sandbox. Copilot approved all tools with
`--allow-all-tools` and did not apply the supplied tool list or build isolated
MCP configuration. This verifies command construction, not a successful attack.

Completed in v0.30.9: both research routes require a restricted Claude launch
with an explicit native tool set and isolated MCP access. Codex, Copilot,
Antigravity, and Claude builds without restricted mode are refused before task
reservation. The existing checked handoffs and implementation worker access
remain in place.

**Task output and access follow-ups**

- **Bound memory while returning worker output (done, #512, v0.30.10).**
  Completion results and task logs read bounded byte suffixes before decoding.
  Requests for all lines and oversized lines remain bounded, and omitted
  earlier output is marked. Safe file access and completion caching remain.
- **Keep task content within its project ([#513](https://github.com/po4erk91/thread-keeper/issues/513), remaining work after [#359](https://github.com/po4erk91/thread-keeper/issues/359#issuecomment-6974219317)).**
  A project session can still receive another project's task prompts through
  status tools and the status resource. A child with a saved read-only project
  grant can list other-project and unresolved prompts and read another
  project's task log. The paired synthetic probe's normal scope predicate
  returned only the allowed task. Apply the existing restrictions before
  returning task content or opening logs, including completion and failure
  details. Keep whole-system capacity counts free of private content.
- **Let read-only workers read cached status (done, v0.31.5,
  [#517](https://github.com/po4erk91/thread-keeper/issues/517), follow-up
  after [#348](https://github.com/po4erk91/thread-keeper/issues/348#issuecomment-6974248923)).**
  The status tool and resource read the existing GitHub budget cache without
  schema setup under read-only and proposal grants. Missing or older schemas
  report an unknown budget while preserving the child authorizer.

**Completed:** [#466](https://github.com/po4erk91/thread-keeper/issues/466)
recognizes explicit instructions to create a file in the target skill as
outputs. Missing bundled inputs and ambiguous or mixed references remain
checked in skill validation and the Curator manifest.

**Completed in v0.30.11:** [#518](https://github.com/po4erk91/thread-keeper/issues/518)
recognizes a narrow explicit sentence form for non-bundled illustrations and
application-root paths, while keeping ambiguous and mixed input references
visible in validation and Curator. Labelled example lists and prose around
hypothetical trees remain tracked in
[#615](https://github.com/po4erk91/thread-keeper/issues/615).

**Completed in v0.30.0:** [#469](https://github.com/po4erk91/thread-keeper/issues/469)
lets reviewers repair a lesson summary with an exact expected value. The body
and provenance are preserved, and a recovery pre-image is saved.

**Completed in v0.30.1:** [#483](https://github.com/po4erk91/thread-keeper/issues/483)
documents an [offline child MCP forwarding check](CHILD_MCP_DIAGNOSTICS.md).
People can compare a synthetic marker with an omitted-marker control without
recording private values or making a model request. Tests cover presence-only
output, unrelated synthetic secrets, and disposable probe cleanup. This closes
the project-owned diagnostic-guidance gap; no runtime environment dump was found.

**Remaining issue-backed work**

- **Keep approval-only queues on the normal schedule (completed in v0.30.12,
  [#519](https://github.com/po4erk91/thread-keeper/issues/519), follow-up work
  after [#365](https://github.com/po4erk91/thread-keeper/issues/365#issuecomment-6876984665)).**
  People who record work without approving implementation can make Evolve
  check GitHub every hour instead of waiting for the configured daily or weekly
  interval. A completed no-work check becomes a transient failure when its
  result includes missing-approval or untrusted-author diagnostics. A paired
  disposable SQLite probe confirmed the extra retry; changing only the
  classifier in a test bench restored the normal interval while preserving
  retries for actual failures. The pass now classifies the outcome separately
  from its display details, keeps both approval gates and diagnostics, and
  tests the saved cursor, next retry, and next scheduler wake.
- **Expire copied behavioral observations ([#455](https://github.com/po4erk91/thread-keeper/issues/455)).**
  People who enable conversation expiry can still have the same raw text kept
  in the behavioral-inference buffer. A synthetic probe deleted two expired
  source conversations, but both copied observations retained their quotes
  and context. Tie pending and processed copies to an explicit expiry policy,
  coordinate active validators, and retain only bounded metadata needed for
  safe deduplication and provenance. Document the collected fields and controls
  before considering any increase to the current context limit.
- **Keep public GitHub writes guarded ([#453](https://github.com/po4erk91/thread-keeper/issues/453)).**
  A login shell can replace the worker's PATH and skip the body scrubber even
  when the worker invokes plain `gh`. Keep redaction and request-budget checks
  effective through supported shell startup, and refuse publication when the
  guard is unavailable. A local fake GitHub executable confirmed the gap;
  the matching non-login control received a redacted synthetic body.
- **Plan the embedding upgrade ([#441](https://github.com/po4erk91/thread-keeper/issues/441)).**
  [PR #450](https://github.com/po4erk91/thread-keeper/pull/450) already widened
  main's fastembed range to `>=0.8,<0.10`; the dependency change ships in
  v0.27.0. Existing stores still need a verified migration and
  recovery plan because the installed runtime's major/minor version is part
  of the search-vector generation. Keep the remaining design work behind
  `needs-design`, check the staged-generation path from #337, and reconcile
  the Pillow audit exceptions, which still describe a 0.8-only pin. Their
  recorded review date of 2026-11-21 has passed.

**Host-setting recognition follow-up
([#523](https://github.com/po4erk91/thread-keeper/issues/523), remaining work
after [#390](https://github.com/po4erk91/thread-keeper/issues/390))**

The host-setting screen already reads skill text support files. Before this
follow-up its recognition rules missed guidance to add settings to, or edit, a
user's CLI configuration.
In a disposable synthetic skill, both procedures returned no category or
owner-review warning. Equivalent advice explicitly naming global configuration
produced `shell-global-config`, while read-only inspection stayed clean.

Completed in v0.30.13: the existing checks now recognize add/edit advice for
supported user-level CLI configuration paths. The existing consent, confirmed
condition, restoration and protected-source rules still apply; inspection,
project-local edits and guarded procedures stay clean.

**Brief freshness follow-up
([#524](https://github.com/po4erk91/thread-keeper/issues/524), remaining work
after [#345](https://github.com/po4erk91/thread-keeper/issues/345))**

Completed in v0.30.14: claim creation, evidence, supersession and tier changes
invalidate `memory://brief` as well as the existing dashboard and status views.
Notifications remain content-free and commit-aware; observation maintenance
and unrelated pass events do not refresh the brief.

**Shadow input-memory follow-up (done, #525, v0.30.15)**

Shadow review reads eligible conversation rows incrementally and closes the
read cursor on completion, early stop, or failure. Its rendered prompt limit
is separate from the allocation for each full message read before truncation.
The ingest-order cursor leaves the first excluded turn for the next pass.
The separate Curator resource-hashing fix remains complete in #437.

**Issue-dedup follow-up
([#527](https://github.com/po4erk91/thread-keeper/issues/527), completed in
v0.30.16 after [#103](https://github.com/po4erk91/thread-keeper/issues/103))**

The mechanical gate accepted the exact title of an existing open issue when
the proposed body contained different evidence. The duplicate was closed and
the evidence moved to the earlier tracker. The gate now checks normalized
title equality before body-token similarity across GitHub history, the local
ledger, and same-pass candidates, including closed `not_planned` issues. A
match records a duplicate skip without sending a create request.

A current-main probe reproduced the gap for open, completed, and rejected
issues, and for two candidates within one pass. Identical-content and
title-only-ledger controls were skipped. A normalized-title check in a test
bench prevented creation and recorded the skip while keeping an unrelated
title eligible. Issue #527 covers this fix; the history lookup and ledger
from #103 remain implemented.

The December research leads remain covered by existing work: separate evidence
and answer scores with token and latency measurements (#71, #347), persistent
poisoning and full-store forgetting checks (#338, #371), structured results and
protocol compatibility (#67, #344, #379, #405), and private live memory resources
with subscription cleanup (#345, #486). These leads do not require parallel
roadmap issues. The brief-invalidation follow-up above is complete in v0.30.14.
The earlier behavioral-inference suggestion
has its verified retention gap in #455; provider policy and inference-quality
work remain covered by #74 and #339.

**Capability follow-up (completed in v0.30.18,
[#528](https://github.com/po4erk91/thread-keeper/issues/528))**

Curator's phase tool sets and cold-host catalog were repaired in
[PR #452](https://github.com/po4erk91/thread-keeper/pull/452). The follow-up
checks Evolve and Curator assignment requirements against the effective child
catalog and applicable adapter grants before dispatch. Missing capabilities
are reported without widening access or consuming a Curator attempt. Restricted
research retains its handoff check and separation from privileged writes.

**Delivered work**

- **Find short memories by their subject, released in v0.28.0
  ([PR #471](https://github.com/po4erk91/thread-keeper/pull/471)).** Short notes
  and dialog turns can use bounded context in search while results keep their
  original wording. Existing stores activate it through the staged index
  migration. The fixed corpus measures recall, ranking, leakage, bytes,
  latency and size.
- **Enable verified guards for repeatedly broken rules, released in v0.29.0
  ([PR #472](https://github.com/po4erk91/thread-keeper/pull/472)).** Owners can
  review a precise rule and test allowed, denied and exception cases before
  enabling it for MCP server operations. One-call exceptions, stale-state
  reporting and versioned rollback keep owners in control. Native CLI hooks
  remain unsupported; creating a record does not change host settings.
- **Recorded ideas wait for implementation approval ([#462](https://github.com/po4erk91/thread-keeper/issues/462)), released in v0.27.2.**
  Automatic issue pickup now requires the `roadmap` label and author trust.
  Selecting one issue explicitly can bypass those two gates; skip labels
  still apply. Status separates missing approval from untrusted authors.
- **Task status uses the saved role ([#389](https://github.com/po4erk91/thread-keeper/issues/389)), released in v0.27.1.**
  Running work, useful completions, and failure notices use the role recorded
  for each task. Custom roles stay visible; older records without a role keep
  best-effort detection from their prompt.
- **Skill generation quality is implemented in v0.27.0.** Skill use is
  counted from Codex, Gemini/Antigravity and Copilot as well as Claude Code.
  Every skill write from a learning loop or a session agent passes the same
  gates: fixed template, no incident history or wikilinks, project scope,
  no duplicates by meaning, creation only after repetition, and patches only
  on evidence. Session-agent writes are proposals like background writes.
  Each use is marked helpful or harmful, the aging pass retires skills that
  keep getting corrected and holds an active-skill cap, `skill_validate`
  flags stale references, and canary candidates audit the reviewer. A
  with/without-skill value check is available through Caliper; it is off
  by default because each check costs one comparison.
- **Curator reviews can finish after a cold start
  ([PR #452](https://github.com/po4erk91/thread-keeper/pull/452)), released in
  v0.27.0.** Each phase has its required tool set within the parent's
  restrictions, and the host loads the full catalog before starting its loops.
  Batch sizing includes skill source/support files and full referenced lesson
  bodies. A report counts as complete only when its completion marker is on a
  separate final line; a marker inside unfinished prose cannot complete a batch
  or release a report for application. These fixes address the corresponding
  Curator tool-set gaps recorded in the October audits. The dispatch validation
  follow-up above is complete in v0.30.18 (#528).
- **Evidence for Curator skill changes is released in v0.27.0
  ([PR #443](https://github.com/po4erk91/thread-keeper/pull/443)).** When
  Caliper is configured, the verifier compares at least five task cases with
  and without a skill, with three attempts per case. A repair must pass every
  case with the exact replacement loaded; missing or mixed results do not
  authorize a change. Low-value rule-only skills can be retired only after
  the complete rule is preserved in a lesson, with a score, reason, and
  recovery reference in the deletion log. These checks are optional and do
  not replace format, mirror, protection, or recovery checks. See
  [Caliper setup and limits](CURATOR_CALIPER.md).
- **Bound Curator resource hashing ([#437](https://github.com/po4erk91/thread-keeper/issues/437))
  is implemented in v0.26.1.** Source and mirror integrity checks reuse one
  64 KiB buffer before worker admission and preserve existing digests. Read
  failures and observed file/tree changes report incomplete integrity rather
  than matching mirrors. Metadata still scales with the number of entries.
- **Portable installation ([#404](https://github.com/po4erk91/thread-keeper/issues/404))
  is implemented in v0.26.0.** Releases include a validated Agent Plugins 1.0
  bundle generated from shared setup metadata and lifecycle instructions.
  Adapter setup and filesystem skill mirroring remain supported.
- **Optional sync between one user's machines is implemented.** The earlier
  portability and federation entries below now reflect the existing adapters
  and sync service. Sync stays off until explicitly configured and migrated;
  it does not provide a hosted service for independent users. See the
  [sync design](sync.md) and [deployment runbook](sync-deployment.md).

- **Authenticated upstream skill publishers ([#403](https://github.com/po4erk91/thread-keeper/issues/403)).**
  Source lock v2 records an immutable commit and whole-directory digest.
  Locally chosen signer identities gate detached OMS verification before
  replacement and all-root mirroring. Unsigned sources require an explicit
  policy, legacy records pause for that choice, and status reports safe
  verification counts. Backups and local-edit protection remain in place.

- **Lesson integrity evidence for Curator ([#396](https://github.com/po4erk91/thread-keeper/issues/396)).**
  Audit schema 3 records lesson hashes, reviewed revisions, safe provenance,
  usage times, links, and duplicate candidates. Frozen batches and reports
  verify the same manifest; reports flag live lesson changes without copying
  lesson bodies or source paths. Legacy schema 1/2 remains readable.
- **Batch-scoped Curator audit slices ([#413](https://github.com/po4erk91/thread-keeper/issues/413))
  shipped in v0.23.0 through [PR #429](https://github.com/po4erk91/thread-keeper/pull/429).**
  Workers receive their assigned skill evidence, lesson-only batches receive
  a small no-skills slice, and retries reject changed slices. The issue is
  still open, but its implementation is present on main.
- **Safe finished-task checkout cleanup ([#431](https://github.com/po4erk91/thread-keeper/issues/431))
  is complete.** Cleanup previews size and preserves active, changed,
  unpublished, or uncertain work, with ownership records retained for retries.
  The 2026-10-29 entry below describes the original gap.

---

## 2026-10-28 curator scale audit

- **Done: batch-scoped Curator audit slices (#413).** The full audit manifest
  stays with the parent for coordination, while each worker receives only the
  skill records and related checks for its assigned batch. Lesson-only workers
  receive a small no-skills marker, and retries verify the same saved slice
  before use. Shipped in v0.23.0; the GitHub issue remains open.


---
## Spawned-child durable-memory access (#385)

✅ DONE. Public children default to read-only memory; proposal mode queues
supported writes for the proposal reviewer. Private Curator/Evolve launchers own
direct-write capabilities. Durable tools and storage enforce task-bound grants,
child/proposal content remains observed, and SQL candidate selection respects
the launch namespace. Schema v6 preserves existing memory scopes.

## 2026-10-30 reviewer audit

- **Keep task-log access inside the task spool (done, #478, v0.30.3).**
  Registered task IDs select only their captured logs; unsafe directory and
  file links are refused without changing permissions.
- **Bound memory used to inspect a task's output (done, #512, v0.30.10).**
  Completion and log-tail reads now use bounded byte suffixes. Long lines
  and whole-log requests stay finite, and replies disclose omitted output.
  Existing safe file access remains in place. Task retention (#42) continues
  to govern stored history separately from a single diagnostic read.
- **Done: check every Curator phase's required tools
  ([#528](https://github.com/po4erk91/thread-keeper/issues/528), follow-up to #353).**
  Curator's review, verification, and research workers receive the tools their
  jobs require within the parent's restrictions. Phase catalogs and cold-host
  startup were repaired in [PR #452](https://github.com/po4erk91/thread-keeper/pull/452),
  released in v0.27.0. The v0.30.18 dispatch checks refuse missing tools before
  reserving work, without consuming a Curator attempt. Research remains
  separate from memory mutation.

Disposable probes read only synthetic logs. Both filename escape forms reached
a sibling log and changed its directory from 0755 to 0700; an identifier-check
control refused them and preserved valid task reads. Returning a 20-byte tail
from an 8 MiB log used about 25.6 MB of Python allocations. Phase-contract
checks found one hidden research writer, nine hidden evaluator operations, and
six hidden verifier operations. An exact allowlist with the full profile
exposed each required set without adding other tools. These findings led to
the phase-catalog and dispatch fixes completed in PR #452 and #528. All 67
focused profile, spool, connection, Evolve, Curator, and status checks passed
with a disposable database and background daemons disabled.

The nine legacy suggestions map to the existing capability work (#353), mirror
convergence and root policy (#388), branch-development database guard below
(follow-up to #59), unavailable skills (#373), and lesson connection cleanup
(follow-up to #293). The last two mirror-retry suggestions are identical.
No external research digest was available.

## 2026-10-29 reviewer audit

- **Reclaim finished task checkouts safely ([#431](https://github.com/po4erk91/thread-keeper/issues/431)).** People running background repository
  tasks keep a full working copy and a temporary Git branch after every task.
  Existing task retention cleans flat log files but skips those checkouts.
  Add ownership-aware retention and dry-run size reporting, keep active tasks
  and unpublished or dirty work recoverable, and remove eligible checkouts
  through Git so its worktree records and temporary branches stay consistent.
- **Completed in v0.31.0: reuse fixed public research within one Curator pass
  ([#532](https://github.com/po4erk91/thread-keeper/issues/532), follow-up to
  [#355](https://github.com/po4erk91/thread-keeper/issues/355)).** Skill batches
  share one verified public digest and one retry budget. Each evaluation remains
  bound to its own batch, and unavailable evidence keeps the review advisory.
- **Completed in v0.31.1: close lesson-read connections promptly ([#533](https://github.com/po4erk91/thread-keeper/issues/533), remaining cleanup after [#293](https://github.com/po4erk91/thread-keeper/issues/293)).** Large lesson
  reviews leave one connection per read open until garbage collection. Give
  `lesson_get` and `lesson_list` explicit connection ownership on success,
  missing or invalidated lessons, empty listings, and errors. Preserve
  foreground consultation counters and maintenance-read neutrality. A
  disposable Curator-origin probe retained 40 connections with automatic
  collection paused; explicit collection released them, and closing after
  each read retained zero. This demonstrates delayed cleanup, not a permanent
  leak or a held write transaction.

Disposable probes confirmed the worktree and research gaps. The existing worktree, task-retention,
and Curator research checks passed all 10 focused tests. Branch-development
isolation is complete in #534, and Curator capability coverage is complete in
PR #452 and #528. Mirror-root policy remains open in #539.

A follow-up reviewed all five
legacy suggestions: source availability belongs to #373, mirror-root policy
belongs to #388, and connection cleanup is distinct from the neutral-read
telemetry already delivered by #402. No external research digest was available.

The follow-up's complete Curator phase-contract comparison found nine hidden
operations: `lesson_list`, `lesson_get`, `lesson_append`, `lesson_patch`,
`list_concepts`, `expand_concept`, `concept_manage`, `curator_merge_verdict`,
and `evolve_format`. Report persistence is already exposed. An exact parent
allowlist with the full profile exposed the required set without widening
that allowlist. The phase composition and child launch paths were later repaired
in PR #452, with dispatch validation added in #528. All 33 focused
profile, database-runtime, Evolve, and agent-status checks passed against a
disposable database with background daemons disabled.

## 2026-10-27 reviewer audit

- **Protect shared memory during branch development ([#534](https://github.com/po4erk91/thread-keeper/issues/534)).** ✅ DONE. Unmerged or modified source checkouts require an explicitly isolated disposable database before startup or maintenance can touch shared storage. Merged editable checkouts and installed releases remain supported.
- **Completed in v0.31.3: unavailable skill routing
  ([#538](https://github.com/po4erk91/thread-keeper/issues/538), remaining work
  after [#373](https://github.com/po4erk91/thread-keeper/issues/373)).**
  Validation marks a missing source unavailable and supports recovery and
  registry cleanup. Ordinary and fallback routing now exclude unavailable or
  unreadable sources, while owner listings show the recovery action. Routing
  checks remain observational.

The Curator capability gap recorded below is complete in PR #452 and #528;
mirror-root policy remains open in #539. Before the capability fixes, a
controlled profile check found `curator_report_write` present while five
required read, repair, concept, merge-verdict, and escalation tools were
filtered out. Mirror checks pass for matching persistent copies and add
`mirror_missing` when an empty workspace root is included; required consumer
failures must remain visible when optional roots are classified separately.

## 2026-10-26 reviewer audit

- **Done: Curator capability coverage after [#353](https://github.com/po4erk91/thread-keeper/issues/353).**
  Phase catalogs now include the required read, repair, concept, merge-verdict,
  and escalation operations within the parent's restrictions (PR #452,
  v0.27.0). Assignment checks before launch refuse unavailable server or adapter
  grants ([#528](https://github.com/po4erk91/thread-keeper/issues/528), v0.30.18).
- **Mirror root policy
  ([#539](https://github.com/po4erk91/thread-keeper/issues/539), needs design
  after [#388](https://github.com/po4erk91/thread-keeper/issues/388)).**
  Define required supported consumer mirrors
  separately from intentionally unmaterialized workspace roots. The current
  audit marks each active skill `mirror_missing` when any listed root is
  empty, even when persistent copies match. Keep per-skill failures for
  required consumers and summarize an optional-root gap once. Writes and
  audits must share that root policy.
- **Curator-neutral lesson reads (#402) are implemented in v0.20.0.** Only
  foreground lesson reads update consultation counters and access times.
  Focused tests cover both neutral Curator reads and counted foreground
  reads; the remaining capability gap above must not be confused with this
  completed telemetry change.

## 2026-10-24 reviewer audit

This pass reconciled current `main`, the full issue history, and the five
pending legacy Evolve suggestions. Both recorded gaps are now delivered:

- **Done in v0.23.0: batch-scoped Curator skill manifests (#413).** Workers
  receive verified slices for their assigned evidence. Lesson-only batches
  have an explicit no-skills marker, and retries reject changed slices. The
  full manifest remains with the parent. The GitHub issue is still open.
- **Done in v0.29.0: verified guard records for memory-insufficient lessons
  ([PR #472](https://github.com/po4erk91/thread-keeper/pull/472)).** Owners can
  review an exact rule, verify allow/deny/exception cases, and enable the guard
  for MCP operations with versioned rollback. Native CLI hooks remain
  unsupported; a registry entry alone does not install a host hook.

The task-selection hook suggestion is delivered in contract-test issue #399.
Curator-neutral lesson reads (#402) are implemented in v0.20.0. Durable
multi-batch state and task-bound report authority are already covered by completed issues #290
and #366, so those legacy suggestions were not re-filed. No external research
digest was available for this pass.

## 2026-10-21 reviewer audit

This pass reconciled current `main`, the complete open/closed issue history,
the pending legacy Evolve queue, and the 2026-10-20 research digest. Four
issue-backed items were identified:

- ✅ DONE (#402). **Curator-neutral lesson reads.** Live evaluator and
  verifier tasks with a server-issued Curator launch read complete lesson
  bodies without changing consultation counts or timestamps. Foreground and
  ordinary task reads still count, even with a maintenance-looking origin
  label. Repeated passes, multiple batches, and retries preserve the
  consultation telemetry used for decay and stale-lesson ranking.
- ✅ DONE (#403). **Authenticated source-tracked skill updates.** Immutable
  commit locks, whole-directory digests, detached OMS publisher verification,
  and explicit unsigned policy now gate upstream replacement and mirroring.
- **Portable Agent Plugins package (done, #404, v0.26.0).** Releases contain
  validated `plugin.json` and `mcp.json` manifests and a bootstrap skill,
  generated from canonical setup metadata and lifecycle guidance. CI checks
  published schemas, installer parity and installed wheel/sdist contents.
  Existing adapters and filesystem skill mirroring remain supported.
- **Progressive memory evidence links (done, #405).** `search` and
  `dialog_search` preserve their text fallback and return structured hits plus
  caller/project-bound `resource_link` blocks for notes, thread excerpts, and
  fixed dialog windows. Bounded read-only resolution rechecks live authority,
  erasure, scope, and retention; opaque links expire after five minutes.

The standards leads for durable Tasks, live memory-resource subscriptions,
and a portable read-only dashboard are already complete in #370, #345, and
#364. The core-memory doctor proposal was not re-filed because the mechanical
dedup gate linked it to the completed outcome-evaluation work in #347.
MCP Sampling is no longer a future integration target: the 2026-07-28 release
deprecated it in favor of direct provider integration, so ThreadKeeper's
provider/CLI spawn adapters remain the deliberate execution boundary.

The post-2026-10-14 open backlog is also now represented explicitly: spawned
child memory authority (#385), contextual index text for short memories (#387),
verified skill-mirror convergence (#388),
consent and rollback for learned host-wide mutations (#390), semantic
export/import (#395), lesson audit integrity (#396), installed task-gate
contract coverage (#399), and automation-owned Evolve autoland (#400).
Managed-skill mirror convergence (#388) now verifies every consumer before
success and has an idempotent reconciliation path. Curator launch-authority
isolation is complete in #366.

## Implemented after the audit

- **Installed task-gate contract coverage (#399).** Tests replay current Claude
  Code `Agent` and legacy `Task` events through the managed script, pin the
  generated matcher and mode behavior, and keep unsupported `Workflow` and
  unrelated tools silent.

- **Versioned semantic memory bundle (#395).** `tk-semantic-bundle` exports
  deterministic, hash-checked JSONL records for portable semantic memory while
  excluding raw dialog, task logs, and personal-memory records by default.
  Import is dry-run first and retains source IDs under a local namespace.

- **Done (#390): consent and rollback for learned host-wide mutations.**
  Background lesson and skill writes refuse unguarded host changes. Existing
  advice carries owner-review warnings through Curator and retrieval, protected
  records stay unchanged, and telemetry retains only categories/fingerprints.

## 2026-10-14 reviewer audit

This pass reconciled the full issue history, current implementation, legacy
Evolve suggestions, and the October research digest. The remaining work is:

- ✅ DONE (#380). **Privacy-safe action/outcome memory.** The offline-only
  prototype records bounded normalized actions, coarse outcomes, stable error
  fingerprints, sequence/recovery links, pointer provenance, authority, and
  expiry without raw arguments, output, transcript text, paths, or secrets.
  Its synthetic comparison gates usefulness, privacy leakage, storage, and
  false links against dialogue-only evidence; live ingestion remains absent.
- ✅ DONE (#381). **Hidden managed-skill fixtures.** Explicit fixture
  classification and hidden canonical/mirror storage keep seeds and probes
  out of ordinary discovery, routing, usage totals, and Curator health counts.
  Maintainers can opt into validation and test telemetry, migrate a reviewed
  candidate with a dry-run/hash guard, and retain classification in bundles
  and trash/restore. Existing names never trigger automatic reclassification.
- ✅ DONE (#382). **Skill validator coverage.** Curator audit and
  `skill_validate` now detect missing local Markdown-link and path-like
  inline-code resources, plus substantial repeated normalized paragraphs within
  one skill, while excluding URLs, commands, examples, and boilerplate.

General validity, supersession, and obsolete-evidence evaluation map to #371
and #372 on top of
the completed authority lifecycle in #338. The mechanical issue gate treated
the Evolve web-research data boundary as existing #355 work and the unified
runtime process inventory as part of #364, so this pass did not file parallel
issues. The remaining Evolve local-read boundary now has
[#545](https://github.com/po4erk91/thread-keeper/issues/545); #355's completed
fix applies to Curator; #545's Evolve restriction is complete in v0.31.6.
Legacy Curator report-write suggestions consolidate
into #366; Codex child identity forwarding and the Task/Agent/Workflow gate
are already present.

## 2026-10-10 reviewer audit

The resource-subscription (#345), privacy-safe tracing (#346), and
outcome-evaluation (#347) items are complete. The narrower audit follow-ups
are also delivered:

- ✅ DONE (#371). **Forgetting-aware store mutation evaluation.** The frozen
  replay exercises real correction, supersession, consolidation, source erasure,
  and restart paths, and penalizes obsolete evidence returned beside current
  evidence.
- **Done in v0.23.0: protected-lesson freshness flags (#372).** Source-linked
  verified, contradicted, or unsubstantiated states warn at retrieval without
  changing protected lesson text. Changed lesson or source revisions require
  another check.

The legacy task-gate suggestion was not re-filed because the setup matcher
already recognizes `Task`, `Agent`, and `Workflow`. The two source-missing
registry suggestions share one repair lifecycle and are consolidated in #373.

## Closed

- **Protected lesson freshness flags (#372).** Curator records verified,
  contradicted, or unsubstantiated claim checks without editing protected text.
  Reads and task-time lesson lists warn with the official source and check
  time. Reaudits update one claim record; changed lesson revisions or observed
  source revisions require a recheck. Content protection and approval rules
  remain in force.

- Validated host trace context (#386): modern MCP requests can continue a
  valid W3C host trace through the MCP operation, spawned work, retries, and
  child operations. Strict bounds keep optional trace state private, and older
  MCP clients continue to start local traces.

- **Official MCP conformance release gate (#379).** CI runs the pinned official
  requirement sets for `2025-11-25` and `2026-07-28` over a loopback-only
  Streamable HTTP view of the production stdio registry. Version-specific,
  justified expected-failure baselines are stale-checked; focused real-stdio
  coverage retains legacy initialization, `server/discover`, per-request
  `_meta`, and replay behavior.
- Source-missing skill reconciliation (#373): validation marks registry
  records without a readable source unavailable and non-compatible, preserves
  the prior lifecycle for restoration, and gives the Curator verifier a
  snapshotted registry-only cleanup path after an all-root/cache absence check.

- Curator child-authority isolation (#366): Curator pass/snapshot values are
  private per-child launch data instead of temporary server-process environment.
  Generic foreground and daemon spawns strip stale capability values, writes are
  bound to their task/pass/batch/role, and watchdog continuations restore only
  recorded launch context.

- MCP Tasks extension for headless spawned work (#370): clients that advertise
  `io.modelcontextprotocol/tasks` receive authorization-bound opaque handles
  for `spawn(visible=False)` and can poll `tasks/get` or cooperatively cancel
  with `tasks/cancel`; legacy clients retain the custom synchronous lifecycle.
- MCP server instructions (#354): MCP initialization now advertises concise,
  static lifecycle guidance from the same fragments as the setup-managed block.
  Hooks and managed instruction files remain compatibility reinforcement for
  clients that do not surface the protocol field.
- Role-scoped MCP tool profiles (#353): `core`, `coordination`,
  `memory-admin`, `learning-loops`, and compatibility `full` are applied before
  `tools/list`, with exact include/exclude validation, hidden-call rejection,
  parent-surface intersections for spawned children, and bounded deferred
  capability discovery.
 - Project namespaces and default-deny cross-project recall (#359): path-free
  repository fingerprints are stable across worktrees and moves; project,
  global, shared, and unresolved scopes now flow through memory, retrieval,
  resources, and learning inputs. Legacy rows without safe provenance are
  quarantined with a migration report, and deliberate cross-project searches
  carry provenance plus audit telemetry.

- Read-only MCP purity (#348): every `readOnlyHint=True` tool and static memory
  resource now runs in a query-only scope. Automatic discovery/polling cannot
  bootstrap sessions, presence/cursors, daemons, task reaping/linking, or RSS
  writes; cached status labels freshness, and explicit write tools perform task
  and agent-status reconciliation.
- Spawn as primary parallelism primitive (`spawn`, `tournament`, `tasks`,
  `task_logs`, `task_kill`).
- Privacy-safe OTLP workflow traces (#346): default-off bounded exporter links
  parent MCP launches, agent children, child MCP operations, watchdog
  continuations, and terminal task outcomes without exporting prompts, tool
  payloads, memory content, quotes, credentials, or private paths.
- Spawn launch-result contract: internal callers parse the public text response
  and treat a child as launched only when it has a task identifier, so returned
  admission failures cannot advance loop state, inflate telemetry, or retain
  child-only claims.
- Slim children by default: `NO_EMBEDDINGS=1`, no third-party MCP, ~500MB
  RSS instead of ~1.3GB.
- Search proxy in parent process — slim child performs semantic search
  via `search_via_parent`.
- Spawn budget daemon: RSS accounting of child processes every 10s,
  admission control by `SPAWN_BUDGET_MB` (default 3GB), tools
  `spawn_budget_status` / `spawn_budget_set`.
- Auto-review on `close_thread`: for rich threads (≥5 notes, ≥2
  insight/move) a review-child is spawned, reads the notes dump,
  materializes a skill via `skill_manage`, calls `mark_skill_materialized`.
- Shadow-review daemon: periodic slim-child, scans the diff of
  `dialog_messages`, decides on class-level learning across all sessions,
  idempotent via `events.kind='shadow_review_pass'`.
- Skills system: `skill_manage` (create/edit/patch/write_file/remove_file/
  delete), `skill_record`, `skill_list`, `curator_run` for archiving stale.
- Stable MCP Skills distribution (#336): MCP 2026-07-28 discovery advertises
  `io.modelcontextprotocol/skills`; deterministic `skills/list` / `skills/get`
  manifests and origin-qualified `skill://thread-keeper/...` resources expose
  canonical skill files with byte-size and SHA-256 integrity data. Filesystem
  mirrors remain the fallback for hosts without the extension; discovery/read
  remains delivery, never activation or approval.
- Learning-loop skill-create cap (#98): `skill_manage(action='create')`
  enforces `LEARNING_LOOP_SKILL_CREATE_LIMIT` per child session for
  `candidate_review`, `shadow_review`, and `background_review` origins, so a
  prompt-injected autonomous reviewer cannot mass-create skills in one pass;
  foreground skill creation is unaffected.
- `skill_watcher` daemon — tracks SKILL.md changes, bumps
  `last_patched_at`.
- `skill_usage` telemetry + backfill from historical jsonl.
- Curator false-positive skill pruning (#166): background-review skills with
  zero foreground consultations remain eligible after 14 days even when
  automated maintenance has increased their patch counts.
- Skill telemetry sanity (#168): passive `Skill` invocations increment raw and
  foreground use counters, `skill_list` records visibility, and curator
  inventory shows raw uses, foreground uses, views, and patches without
  counting its own automated inventory read as a consultation.
- Dialectic user model: `dialectic_claim` / `evidence` / `synthesis` /
  `review` / `supersede`, smoothed-ratio confidence, grouping by domain
  in brief.
- Hooks for Claude Code: SessionStart (`mp-brief.sh` — brief+context into
  system prompt), PostToolUse (`mp-status.sh` — markers of mutating
  calls), UserPromptSubmit (`inbox-check.sh`).
- Process health: orphan detection via ppid+heartbeat with zombie-aware parent
  liveness, `mp_health`, and guarded `mp_cleanup(dry_run, force)` / memory
  guard signal paths that re-check pid identity before killing.
- sqlite-vec HNSW: `notes_vec` / `dialog_vec` virtual tables on vec0,
  ~10x faster than Python-side cosine, fallback when vec0 is absent.
- FTS5 + semantic hybrid in `search` / `dialog_search`.
- Reproducible embedding snapshots (#120): both backends use immutable Hugging
  Face revisions by default, the revision is part of the searchable vector
  generation, and CI pre-fetches the pinned snapshot before running semantic
  tests offline. An intentional model/revision upgrade requires
  `tk-migrate-embeddings --all`.
- ✅ DONE (#337): Model upgrades use a durable active-generation pointer and a
  separate resumable staging generation. Full coverage validation and a fixed
  old→new/new→old replay gate precede an atomic activation; CLI/dashboard
  reports expose active, staging, coverage, validation, and rollback state.
  Newly derived lessons, skills, notes, and dialectic claims retain writer
  model/provider/revision plus source pointers without copying transcript text.
- `extract_recent` + review/accept/reject ledger — regex candidates with
  manual approval (mem0-style without LLM on this side).
- ingest fix — Skill-tool-only messages are no longer skipped.
- Per-file ingest cursor safety (#89): capped ingest passes now preserve the
  previous file cursor until the transcript is fully drained, and same-second
  appends are detected by comparing file size as well as integer mtime. Re-reading
  remains idempotent through `dialog_messages.uuid` dedup.
- Issue-backed evolve loop: Evolve reviewer audits thread-keeper for safety,
  leaks, cost, reliability, optimizations, and current agent/MCP ideas, then
  creates/updates roadmap issues; Evolve applier drains one trusted, approved
  `roadmap`-labelled issue at a time behind an author-authenticated visible GitHub issue claim comment and
  PR, advances past
  unstartable issues, and falls back to Curator reports and legacy
  `evolve_format` suggestions when no issue is startable.
- Auto-update self-restart safety gate (#19): restarts after a daily git/pip
  self-update now require install/setup success plus a subprocess
  `threadkeeper.server` import smoke check. Failures are recorded on
  `auto_update_pass` with `restart=suppressed`, and the current process stays
  alive on its already-loaded code.
- Auto-update setup consent gate (#87): post-update setup now defaults to
  `THREADKEEPER_AUTO_UPDATE_SETUP=check`, a dry-run that records unchanged vs
  pending CLI config rewrites without re-adding removed MCP entries, hooks, or
  managed instruction blocks. `apply` is explicit standing consent for the old
  full setup writer, and `skip` disables the setup subprocess.
- Evolve roadmap issue pagination (#81): reviewer dedup and applier pickup use
  paginated, oldest-first GitHub REST issue reads instead of a newest-first
  50-item window. The applier selects approved `roadmap` issues FIFO by
  issue number locally; if its generous candidate window ever truncates, it logs
  exactly how many open issues were not considered.
- Issue implementation approval (#462): automatic pickup requires the `roadmap`
  label and author trust. Ordinary issues remain idle without relabeling. Exact
  selection overrides approval and trust for one issue; skip labels still win.
  Status separates missing approval from author trust and skip-label reasons.
- Evolve reviewer issue dedup gate (#103): reviewer-created GitHub issues now
  go through `evolve_issue_create(...)`, which checks open and closed issues via
  `state=all` (including closed `not_planned` issues), records filed
  fingerprints in `evolve_issues`, skips matching ledger/GitHub/same-pass
  duplicates, and records duplicate skips as telemetry.
- Evolve reviewer backlog governor (#115, #304): before the privileged,
  issue-creating audit phase, the parent counts only open, not-yet-applied
  issues carrying the deliberate `roadmap` label. Unlabelled issues do not use
  the cap; skip-labelled and untrusted-author roadmap issues still count because
  those gates only stop autonomous pickup. At
  `THREADKEEPER_EVOLVE_REVIEW_BACKLOG_MAX` (default 25; `0` disables it), the
  audit is withheld and `evolve_review_pass` records
  `backlog_saturated open=<n> cap=<max>`; read-only research remains eligible.
- Evolve roadmap automation git safety (#43): before a privileged reviewer
  audit or code/PR applier child can spawn, the parent rejects tracked-file WIP
  with `skipped_dirty_worktree` (untracked scratch files do not block), refuses
  overlapping reviewer/applier git writers in the shared checkout, and prompts
  children to fetch the configured branch and branch from its fresh
  `origin/<branch>` tip instead of arbitrary current `HEAD` (the immutable
  managed-checkout pin bounds provisioning only).
- Evolve managed-checkout interrupted-merge recovery: a killed conflict-repair
  child no longer blocks the entire backlog whether its exact PR remains open
  or was merged elsewhere. The parent first excludes live git writers, requires
  the default managed checkout plus an applier-owned branch, archives the
  tracked diff under `evolve-recovery/`, aborts open-PR merges for a clean retry,
  and discards already-merged leftovers as stale before returning to the fetched
  pinned base. Explicit operator checkouts and uncertain/closed-unmerged PR states
  remain fail-closed.
- Evolve managed-checkout lifecycle (#128): the disposable clone now refreshes
  to its configured base before each code pass, without touching explicit
  checkouts. Clone/venv provisioning has a bounded
  lock, a configurable free-disk reserve, visible footprint telemetry, and an
  explicit managed-venv prune tool.
- Evolve managed-clone execution integrity (#132): auto-provisioning accepts
  only HTTPS `github.com` URLs, checks out and verifies a release-pinned commit
  before `pip install -e` or tests, and ignores runtime reloads of the source,
  branch, or pin. The remote-code-execution boundary and shared-host opt-out
  are documented.
- Evolve reviewer roadmap-doc PR dedup (#54): before spawning the privileged
  audit child, the parent checks open PRs for automation-owned changes touching
  `docs/ROADMAP.md`; the prompt tells the reviewer to append/skip when one
  exists, and otherwise to reuse the deterministic daily
  `docs/roadmap-audit-YYYY-MM-DD` branch instead of opening overlapping PRs.
- Shared GitHub API budget/backoff across roadmap automation (#38): GitHub-
  consuming roadmap surfaces now share a SQLite `github_rate_budget` ledger.
  Parent-side applier reads/writes and the PATH `gh` wrapper used by privileged
  reviewer/applier children honor the same per-account cooldown before making
  requests. Included REST headers record remaining/reset values, primary 403s
  cool down until reset (bounded), secondary-rate-limit/`Retry-After` responses
  use bounded exponential backoff, and `agent_status` / `tk-agent-status` plus
  `evolve_apply_status()` expose the current remaining count or cooldown window.
- Evolve applier skip-label gate (#50): autonomous roadmap issue pickup now
  refuses labels in `THREADKEEPER_EVOLVE_APPLY_SKIP_LABELS` (default
  `blocked,needs-design,wontfix,question,discussion,help wanted`), reports
  exact-mode skips as `skipped: label X`, and surfaces skip telemetry in
  `evolve_apply_status()` / `mp_dashboard()`.
- Portable MCP App dashboard (#364): `open_dashboard` binds a sandboxed,
  display-only `ui://thread-keeper/dashboard` resource to the existing status
  domain. Its privacy-filtered, read-only snapshot is portable to App-capable
  Windows/Linux/macOS hosts; the macOS menu-bar app remains optional and
  non-App hosts retain their text/JSON fallback.
- Evolve applier applied-marker reconciliation (#51): when an open issue has a
  `roadmap_issue_applied` marker, the selector now checks the recorded PR state.
  Open or merged PRs keep the issue out of the queue; a closed-unmerged PR
  records `roadmap_issue_requeued`, supersedes the stale marker, and sends the
  issue back through the existing retry backoff/dead-letter gates.
- Config typo visibility (#88): startup and hot-config reload now warn on
  unknown `THREADKEEPER_*` process-env keys while preserving pydantic's
  `extra="ignore"` behavior, and `spawn_status()` surfaces unsupported spawn
  CLI / unused model-key warnings beside the fallback resolution table.
- DB retention/compaction (#45): a default-off retention daemon now prunes
  opted-in aged `dialog_messages` with `dialog_fts`/`dialog_vec` mirrors,
  completed `tasks`, handled/ephemeral `signals`, old `events`, and old
  `probe_results`; optional WAL checkpoint and VACUUM maintenance are wired,
  and `mp_dashboard()` reports DB size plus high-volume row counts.
- Durable Curator/Evolve workflow retention (#349): terminal Curator batches,
  manifests, reports, snapshots, and consumed Evolve research digests now have
  shared age/count retention. Active/retryable work and unapplied endorsed
  reports are protected; expired bodies compact to hashes plus bounded summaries
  before no-follow, root-contained file cleanup. Preview and dashboard output
  show candidates, bytes, oldest terminal pass, and the last outcome.
- Data-lifecycle backup/restore safety (#102): `tk-backup create` uses
  SQLite `VACUUM INTO` to produce an integrity-checked single-file snapshot of
  the live WAL store while writer loops continue, and `tk-backup restore --yes`
  verifies the snapshot, atomically swaps the DB, and clears stale
  `-wal`/`-shm` sidecars after the user stops thread-keeper.
- Opt-in encrypted storage profile (#360): `threadkeeper[encrypted]` adds a
  fail-closed SQLCipher profile whose generated database key lives only in the
  operating-system secret store. `tk-storage` initializes, checks, rekeys, and
  migrates stores; profile-aware backup/restore keeps SQLCipher snapshots and
  staging files encrypted, while ordinary SQLite remains the default.
- Privacy selective erasure (#104): `forget(selector, dry_run=True)` and the
  `tk-forget` console command provide dry-run-first targeted deletion for one
  session/cid/thread/dialog UUID or bounded operational objective. Applying removes dialog rows plus FTS/vector
  sidecars, notes, verbatim, dialectic observations/evidence/claims, extract
  candidates, task rows/spool files, signals, and session sidecars, while
  surfacing lessons/skills that cite the purged source for manual re-review.
- Memory authority lifecycle (#338): new durable dialog, dialectic, lesson,
  and skill artifacts receive immutable write-time authority plus
  principal/channel provenance. Explicit derivations keep the least-authority
  root, repeated observations from one principal cannot satisfy the
  consequential-action gate, and `forget` recursively invalidates descendants
  so they disappear from retrieval and cannot authorize later actions.
- Pre-ingest privacy denylist (#145): configured project/CWD paths and globs
  now drop matching adapter messages before redaction, embedding, or any dialog
  write. The per-file ingest watermark still advances past skipped messages;
  `mp_dashboard()` displays the active patterns and cumulative skipped count.
  This prevention control complements secret redaction (#37), retention (#45),
  and selective erasure (#104) for data stored before the denylist was enabled.
- Cross-CLI ingest production verification (issue #1): the contract test in
  `scripts/tk_verify_ingest.py` gained a read-only `--live` mode that scores
  the three acceptance criteria — all CLI slots have production rows, shadow-
  review spans >1 adapter in one window, and the learning loop fires on
  non-Claude sessions — into a `PASS`/`PARTIAL`/`FAIL` verdict
  (`threadkeeper/verify_ingest.py`). Turns the ad-hoc, one-off manual check
  into a single reproducible command. Antigravity (`agy`) transcripts are
  ingested since #20; agy stays an optional source that counts as non-Claude
  evidence rather than a required slot.
- Dialog transcript secret redaction (#37): live ingest now scrubs common
  credential-shaped values before writing transcript content to
  `dialog_messages`, `dialog_fts`, embeddings, or FTS backfill. The default-on
  `THREADKEEPER_REDACT_DIALOG_SECRETS` knob can be disabled only for rare local
  debugging where raw transcript fidelity intentionally wins over durable
  secret protection.
- Child-log status redaction: bounded success and failure excerpts are scrubbed
  before they enter status snapshots or notification payloads; owner-only raw
  task logs remain available through `task_logs` for local diagnosis. Loop-event
  summaries follow the same status boundary in v0.31.14
  ([#563](https://github.com/po4erk91/thread-keeper/issues/563)).
- PyPI release authorization gate (#57): merge-to-main release readiness now
  runs with `contents: read` only, validates version/changelog metadata, and
  stops before tag creation or workflow dispatch. Publishing is decoupled from
  auto-tagging: `publish.yml` requires a GitHub-verified signed annotated `v*`
  tag, matching release metadata, and the protected `pypi` environment before
  the Trusted Publisher upload job can run. Later amended (v0.16.3): the
  signed-tag-only rule stalled releases entirely under PR-driven development,
  so auto-tagging returned with the human gate moved to the protected `pypi`
  environment approval — `release-tag.yml` tags green `main` builds and
  dispatches `publish.yml`, which admits bot tags only on merged `main`
  commits via that explicit dispatch and still pauses for a required reviewer
  before upload; signed tags remain the manual override.
- Unified fcntl single-flight for spawning daemons (#53): the local
  check-running-then-spawn mutex now lives in `helpers.single_flight_lock()`.
  Shadow review, evolve reviewer, probe daemon, candidate reviewer, curator,
  evolve applier, auto-update, skill-update, and menu-bar autolaunch all use the
  same non-blocking lock helper where they need a process-wide dispatch guard;
  running-child table checks remain as the second layer for stale-pid cleanup
  and status visibility.
- Reserve-before-spawn admission and dialectic leases (#58): `spawn()` now
  performs RSS/token/cost admission and inserts the estimated `tasks` row inside
  one `BEGIN IMMEDIATE` transaction before `Popen`, rolling the reservation back
  if launch fails. `dialectic_validator` now uses the shared single-flight lock,
  claims the exact observation batch before constructing the prompt, releases
  claims on spawn errors, and relies on the existing stale-claim lease requeue
  after parent crashes.
- SQLite schema versioning (#59): `get_db()` now gates baseline schema setup
  and legacy column migrations on `PRAGMA user_version`, runs v0 upgrades under
  a `BEGIN IMMEDIATE` writer transaction, re-checks the version after waiting
  for another migrator, and records `CURRENT_SCHEMA_VERSION` on success.
  Duplicate-column `ALTER TABLE` errors remain the only swallowed migration
  no-op; other migration `OperationalError`s are logged and raised.
- Pickup claim TTL + auto-spawn release (#96): self-initiated pickup claims now
  mirror the roadmap issue 24h lease. `pickup_candidates` treats stale thread
  claims as eligible again, `claim_pickup` reaps stale leases before claiming,
  and auto-spawn pickup prompts finish by calling `release_pickup`; spawned
  children are allowed to release the parent claim through their `tasks`
  parent/child link.

---

## Open

**More IDE / agent adapters — Cursor, Windsurf, JetBrains, Zed, etc.**
Current registry supports Claude Code / Claude Desktop /
Codex CLI + desktop / Antigravity CLI `agy` / Copilot /
VS Code / Hermes. The MCP ecosystem is wider:

- **Cursor** — AI-first VS Code fork, has its own MCP config at
  `~/.cursor/mcp.json`. Schema close to VS Code's but a separate file.
- **Windsurf** — Codeium's editor, MCP support via
  `~/.codeium/windsurf/mcp_config.json` (subject to change between
  versions).
- **JetBrains** (WebStorm / IntelliJ / PyCharm / etc.) — MCP plugin
  available; config typically per-IDE in the plugin's settings XML or
  a sidecar JSON.
- **Zed** — native MCP host, config in `~/.config/zed/settings.json`
  under `experimental.mcp_servers`.
- **Continue** — uses `~/.continue/config.json`.
- **Aider** — no native MCP yet (file-based config + CLI flags);
  revisit when MCP support ships.

Each adapter follows the existing pattern (`threadkeeper/adapters/<name>.py`
implementing `CLIAdapter`). Mechanically straightforward; the work is
chasing each tool's config conventions and keeping up with their
schema churn. Scope: S per adapter, ongoing. Triage by user demand —
don't pre-build adapters for tools no one runs.

**Hosted multi-user deployment (former Phase 4 ACL).** The current product
keeps a local store for one user, supports project-scoped memory within that
store, and can sync trusted machines belonging to that user. A service for
independent users remains an open design question. Agree user authentication,
tenant isolation, sharing rules, abuse limits, and operational ownership
before choosing a hosted topology or estimating delivery. The sync bearer
token authenticates equal-trust peers; it does not identify separate users.
No hosted rollout is selected here.

**Client portability (former Phase 1).** Implemented through `CLIAdapter`,
normalized transcript messages, and shared lifecycle guidance across the
registered clients. Transcript ingestion still depends on each client's
available history format; registration alone does not imply ingest support.
Since v0.37.0, people using Hermes can find their conversations from other
supported clients. Setup prints the Hermes connection entry for them to add
to their configuration.
Additional adapters remain demand-led work in the item above. The old
Claude-only premise is no longer a reason to defer portability.

**Additional memory tiers (former Phase 2).** Briefs, core memory, and
search already provide working context and recall. The completed memory-quality
harness ([#71](https://github.com/po4erk91/thread-keeper/issues/71),
[#347](https://github.com/po4erk91/thread-keeper/issues/347)) measures retrieval,
required abstention, context size, latency, and final-answer quality. Use
representative labeled cases to identify a specific shortfall before selecting
another tier. This remains a design question; no prototype is selected.

**Extraction-model choice (former Phase 3).** Candidate collection and review
already have background loops. Both are off by default and can be enabled
separately. The accept/reject ledger and the completed decision-quality harness
([#72](https://github.com/po4erk91/thread-keeper/issues/72)) support evaluation.
Use recent, representative labeled cases before deciding whether to tighten
current heuristics or replace them with a model. No replacement model is selected.

**Rule-enforcement escalation.** ✅ DONE (#228). Repeatedly re-broken
class-level rules are tracked as `memory-insufficient`, and the learning loop
can recommend escalation from passive guidance to an active hook guard.

**ACL (former Phase 4).** User identity and sharing remain part of the hosted
multi-user design question above. Project namespaces already scope local
memory; they do not provide separate hosted-user accounts.

**Cross-machine sync (former Phase 5).** Implemented as an opt-in peer mesh
for one user's trusted machines, with offline writes, deterministic conflict
resolution, and deletion tombstones. Since v0.37.0, lessons also sync between
those machines. Setup requires the explicit sync
migration, a separate identity for each writable replica, and an encrypted
private network or separate TLS. Released in v0.36.1, each machine reviews
only the conversations it imported itself, so receiving a synced conversation
does not start another review ([#600](https://github.com/po4erk91/thread-keeper/pull/600)).
On an already syncing database, older unreviewed conversations and pending
observations are not reviewed automatically after the upgrade; newly imported
conversations are. The [sync design](sync.md) explains these limits and the
remaining counter-merge and transport work. Migration backup and version-check
safety remains tracked in [#601](https://github.com/po4erk91/thread-keeper/issues/601).
The [deployment runbook](sync-deployment.md) covers operation and verification.
This capability is separate from hosted multi-user access control.

**Hot-config reload.** ✅ DONE (#2, #133). Every host can reload the universal
ThreadKeeper `.env` file, including an explicit `THREADKEEPER_ENV_FILE`.
Supported CLI settings are an additional input; currently only Claude's user
settings have a parsed environment block. Process and higher-priority settings
keep precedence. Newly enabled daemons start and existing loops pick up
changed schedules. Host hooks remain controlled by the host; managed-checkout
source settings require a restart. Manual trigger: `config_reload()`;
diagnostics: `config_watch_status()`; disable with
`THREADKEEPER_CONFIG_WATCH_INTERVAL_S=0`. An explicit
`THREADKEEPER_CONFIG_WATCH_PATH` retains the single-file override behavior.

**Telemetry dashboard.** ✅ DONE. `mp_dashboard(window_days)` is the
aggregate the point views (`shadow_review_status`, `spawn_budget_status`,
`mp_health`) lacked: store sizes, per-loop fire counts (window vs 30d +
last-fire age), 24h spend/tokens/mutation counts, and outcomes
(skills materialized, tier promotions,
candidate accept-vs-reject rate). Read-only, degrades gracefully on
partial schemas. The first live run surfaced the "Shadow-review proof"
item below (shadow fires ≫ skills materialized). Possible follow-up:
periodic dump-to-file for historical trend lines (currently a
point-in-time snapshot). Scope of follow-up: S.
  - **Telemetry blind spots closed (#61). ✅ DONE.** The loop list was a
    hand-maintained tuple that omitted `dialectic_mine`, `dialectic_validate`,
    `evolve_apply`, and `thread_janitor` (two spawn *paid* children) — it now
    derives from `agent_status._LOOP_DEFS` so the two surfaces can't drift.
    Outcomes now also count knowledge-store mutations (`lesson_append` /
    `lesson_remove` / `curator_report_applied` / `roadmap_issue_applied` /
    `evolve_applied` / `dialectic_claim` / `dialectic_supersede`), and a
    `curator_net_change` line makes a daemon silently pruning the lessons
    store a visible number. The remaining destructive-curator snapshot/restore
    and per-action telemetry gap is now closed by #40.

**Shadow-review production telemetry.** ✅ DONE (#6). `shadow_review_status()`
now carries a per-loop production-validation rollup for the 24h / 7d windows:
fire count, outcome mix (no_window / too_short / spawned / deferred / error),
the MATERIALIZED-vs-SKIP hit rate of spawned evaluator children (read from each
child's captured log tail), durable skill writes attributable to
`write_origin='shadow_review'`, and total Claude-spawn time spent — so "is this
loop earning its Opus minutes or just emitting SKIPs?" is now a number, not a
guess. Pure aggregator `shadow_telemetry()`; `snapshot_path` dumps a markdown
table for human review; ephemeral/aged-out child logs count as `unknown` so the
hit-rate denominator stays honest. The token/$ half of spawn cost is covered by
the per-spawn accounting and daily budget in #25.

**Shadow-review proof in production.** ✅ ANSWERED (~16d of live data,
read via `mp_dashboard` + an evidence dive). Verdict: **complementary,
not duplicate — but it was over-firing.** Numbers: 1423 passes, 773
(54%) actually spawned an evaluator (NOT cheap skips), ~120 spawns/day
and climbing. Its real product is **`lessons.md` (1054 sections),
not skills** — it stopped creating skill files 15 days in; the headline
"5 skills materialized" undercounts its output ~200× because it writes
to a different store than auto-review. Scope difference (from code):
auto-review fires once per rich CLOSED thread reading curated notes;
shadow fires on a timer over ALL sessions' raw dialog and feeds the
CLI-agnostic lessons store. It is also the only safety net when the
agent never closes a thread. Decision taken: keep it, but cut the churn
— `SHADOW_REVIEW_INTERVAL_S` 900→3600, `WINDOW_S` 900→3600 (kept equal
so no dialog falls between ticks), `MIN_CHARS` 500→1500 so marginal
windows don't spawn a child just to emit SKIP. 4× fewer children, lessons
store is already saturating so recall loss is negligible.

Resolved (was "surfaced-but-deferred"): `tasks.return_code` recorded
NULL even after children ended (0 of 944 ended tasks had a code), so the
dashboard couldn't measure spawn→outcome conversion. The original
diagnosis (slim children racing the poll) was incomplete — it affected
*every* ended task, including pid>0 headless ones. Real cause: the
`tasks` table outlives the MCP process that launched a child, so the
cross-session reaper is almost never the spawning parent and
`os.waitpid` raises `ChildProcessError` (exit code unknowable for a
process you didn't spawn). Fix shipped: headless children run under a
thin stdlib recorder (`threadkeeper/_spawn_wrap.py`) that persists
`return_code` from inside the child's own lifecycle — no waitpid race,
no dependency on the launching session staying alive. It forwards
termination signals so `task_kill` still works; the parent reaper stays
as a fallback. The visible/Terminal path records via a `--record` shell
line.

**Documentation.** README / ARCHITECTURE / this file — update now.
Going forward: keep in sync when the set of tools or daemons changes. The
[draft MCP standards watchlist](ARCHITECTURE.md#draft-mcp-standards-watchlist)
tracks overlapping proposal areas without adopting their unstable wire formats.
Scope: ongoing.

**Curator policy tuning.** ✅ DONE — now a three-day deep audit rather than the
old telemetry-only archive heuristic. A deterministic parent phase inventories
every tracked/materialized skill and validates CLI compatibility, resources,
links, mirrors, exact duplicates, and semantic candidates. The evaluator reads
each assigned skill in full and has no web tools. External lookup requires explicit
`THREADKEEPER_CURATOR_WEB_RESEARCH=1` consent and runs in a separate Claude-only
researcher with fixed public compatibility queries, no local-memory or
repository reads, and one parent-authorized handoff writer. Foreground, private,
and unclassified inventory stays offline with `HUMAN_REVIEW`; only aggregate
reason counts are recorded. The evaluator records numbered KEEP / REPAIR /
UPDATE / MERGE / SPLIT / DEPRECATE / DELETE / CROSS_LINK / HUMAN_REVIEW verdicts
and revalidates after applying changes.
`REPORT-<isodate>.md` and `AUDIT-<isodate>.json` provide the audit trail.
`[PROTECTED]` entries are refused server-side unless the explicit, snapshot-
scoped foreground-skill authority is enabled:
`lesson_append` stamps `origin=<THREADKEEPER_WRITE_ORIGIN>` into each lesson
section, legacy/unknown-origin lessons fail closed, skill deletion refuses
foreground/unknown provenance, and non-foreground children cannot escalate with
`force`. The pass is single-flight across processes (a non-blocking
`fcntl.flock` pidfile plus a running-children check). The "dry-run mode with
a dump of what would be archived" this item asked for already exists: set
`THREADKEEPER_CURATOR_DESTRUCTIVE=0` for advisory REPORT-only.

Completed follow-ups: the recovery/UX path outside snapshots has a recoverable
lesson-removal trash flow (#52), and candidate-reviewer dispatch now uses a
bounded payload so a full queue cannot hit `E2BIG` (#24). The Curator inventory
side was completed in #105.
Scope: S–M.

✅ DONE: Curator multi-batch completion is now durable. A SQLite pass manifest
records the inventory fingerprint, expected batches, individual dispatch/task
state, final report provenance, and advisory apply state. An inventory is
endorsed only after every expected child succeeds with its matching final
report; failed, timed-out, and resource-refused batches remain visible and are
the only ones retried. `CURATOR_MAX_CONCURRENT_BATCHES` (default 1) bounds a
pass's live fan-out before the normal atomic spawn-budget admission. Advisory
application enumerates all complete, unapplied reports from one endorsed pass
in batch order. Incomplete passes are reconciled at `CURATOR_BATCH_POLL_S`
(default 60) rather than waiting a full audit interval, and Curator status
exposes expected/running/failed/complete/unapplied counts.

✅ DONE (#106): destructive Curator passes now have a server-side shared
admission ceiling before `lesson_remove` or `skill_manage(action='delete')`
can mutate. `CURATOR_MAX_DESTRUCTIVE_PER_PASS` defaults to 10, is keyed by the
spawned pass ID across all batches/processes, and records admitted/refused rows
so `mp_dashboard` surfaces `curator_destructive_cap status=HIT` instead of a
silent prune storm. Foreground deletes and advisory passes are unaffected.

✅ DONE (#105): destructive Curator passes no longer dump the entire
lessons/skills/concepts inventory into one child prompt. The pass now renders
bounded inventory batches, records `entries` / `batches` / `batch_entries` /
`max_batch_chars` in the `curator_pass` event, and keeps the dry-run preview
char-capped with explicit omitted-entry counts. Claude spawn also has a 96 KiB
prompt-argv guard that falls back to the private stdin spool instead of risking
Linux `E2BIG`.

✅ DONE (#91): lesson-store append/remove/restore mutations now serialize on a
blocking `lessons.md.lock` flock around the file creation/read/mutate/write
critical section. This closes the cross-loop last-writer-wins race between
foreground `lesson_append`, shadow-review, candidate-reviewer, auto-review, and
curator children; the curator's own single-flight remains only its dispatch
guard.

✅ DONE (#35): Curator hashes the stable lessons / lesson_usage / skills /
concepts inventory before spawning. Manual repeat requests record an
`unchanged_inventory` no-op when the hash matches the last endorsed pass.
Scheduled reviews compare lesson and skill contents with the last endorsed
audit and skip model calls when nothing needs review. The dispatch lock
and running-child guard coalesce concurrent foreground wake-ups before they
re-read the inventory. `curator_review_status()` surfaces the last endorsed
`inventory_sha256` plus the current hash for quiescence checks.

✅ DONE (#298): Curator inventory reads now fail closed. Lessons, skill
telemetry, skill files, and concepts each return an explicit completeness
result, so a read/parse/audit/query failure records
`inventory_error source=<source> error=<type>` and stops before fingerprint
endorsement, report authorization, snapshot creation, or child dispatch.
Successfully read empty stores still reach the normal threshold decision; the
previous endorsed fingerprint remains visible through Curator and agent status.

✅ DONE (#99): curator and candidate_reviewer now honor their recorded pass
high-water before spawning. A recent `curator_pass` or
`candidate_review_pass` makes fresh MCP-server restarts and non-forced direct
checks return `not_due` without launching another destructive/expensive child;
`force=True` still bypasses the interval.

✅ DONE (#100): protected memory is enforced server-side, not only in curator
prompt text. New lesson sections carry `origin=<THREADKEEPER_WRITE_ORIGIN>`;
`lesson_remove` keys protection on that origin and treats missing/legacy/unknown
provenance as protected; `skill_manage(action='delete')` refuses foreground or
unknown-origin skills; and `force=True` is effective only for foreground
writers, so curator/spawned children cannot hard-delete protected memory.

Lesson-store decay/eviction scoring is also in place (#27): `lesson_list` /
`lesson_get` update `lesson_usage` counters, and curator dry runs include a
ranked `STALE LESSONS` advisory section using
`access_frequency × exp(-days_since_access / tau)`. The decay list excludes
foreground/user, pinned, and validated lessons and is not an automatic deletion
path.

**Concepts store lifecycle.** ✅ DONE (#75). The `concepts` table was
write-only / grow-only: no remove/consolidate/confidence tool, auto-registered
entries piling up, and `last_evidence_at` frozen at registration so the
Curator's concept-prune rubric and the brief's concept ordering both degenerated
to registration-age. Fixed end-to-end: `register_concept` /
`accept_candidate(kind='concept')` now dedup on write — a re-surfaced equivalent
invariant (description cosine ≥ 0.85, normalized-string fallback when embeddings
are off) corroborates the existing row (bumps `last_evidence_at`, raises
confidence to `max(existing, incoming)`) instead of inserting a near-duplicate;
the brief orders concepts by `COALESCE(last_evidence_at, registered_at)`; and a
new `concept_manage` tool (`remove` / `consolidate` / `set_confidence`) makes the
Curator's `CONSOLIDATE_CONCEPT` / `PRUNE_CONCEPT` / confidence-review rubric
applyable — wired into the Curator's destructive toolset and the curator-report
applier (the old "NEVER mutate concepts" punt is gone). Concepts are all
system-generated, so `concept_manage` needs no `force` guard. Shares the
recency/corroboration treatment proposed for the saturating lessons store (#27).

**Extraction precision: historical finding and current evaluation.** An early
audit recorded 107 decisions with one acceptance. Reading the 106 rejects found
the dominant noise (66/107, all on the H1 user_want heuristic) was
thread-keeper's OWN spawned-child sessions (curator/panel/research
agents) whose system prompts re-entered the dialog and got re-extracted.
The prompt-prefix noise list only caught known openers; arbitrary task
framing ("You are auditing…", "You are analyzing whether…", "Use the
Write tool to…") slipped through. Fix: extract_recent now also excludes
any session whose cid is a `tasks.spawned_cid` (reusing the
`ingest._is_spawned_child_session` provenance link) — kills the whole
class regardless of wording. ✅ DONE (#36) extends that boundary into a
shared recursive lineage filter for shadow-review, extract, dialectic mining,
dialectic-validator cleanup, and passive skill-use foreground promotion:
native Agent/Workflow `agent-*` parent cids and descendants reached through
`tasks.parent_cid -> tasks.spawned_cid` are excluded even when their prompt has
no daemon spawn marker. The historical ledger does not establish today's
error rate. The completed decision-quality harness
([#72](https://github.com/po4erk91/thread-keeper/issues/72)) supports a fresh
labeled evaluation of the remaining heuristics, including H2 `long_insight`
and H3 `example_regularity`. Any rule or model change should follow that
evidence; it is not selected implementation work. Candidate review and the
proposal checks remain the path to durable memory.

---

## Open — 2026-06-14 audit (issue-backed)

A multi-dimensional self-audit (security/privacy, daemon cost & leaks,
learning-loop reliability, and current MCP/memory research) surfaced the
following concrete gaps. Each is tracked as a GitHub issue; the evolve
applier drains them. Listed here so the roadmap reflects the live backlog.

**Security & privilege hardening.** Tracked gaps:
- ✅ DONE (#21). The default local store is hardened on POSIX startup/DB open:
  `~/.threadkeeper` is `0700`; `db.sqlite`, SQLite `-wal`/`-shm` sidecars,
  `.env`, and curator `REPORT-*.md` files are `0600`; headless spawn logs are
  created `0600`.
- ✅ DONE (#143). Curator advisory reports are provenance-gated before the
  destructive-memory applier can consume them: the parent records each
  authorized report destination in a `curator_pass` event, the matching
  spawned Curator records the final content SHA-256 in
  `curator_report_provenance`, and the applier rechecks that path/hash both
  before spawning and before it marks the report applied. Forged, swapped, or
  replayed `REPORT-*.md` files are refused.
- ✅ DONE (#289). Curator web research and durable-memory mutation now run in
  separate children. The web-enabled researcher can write only a bounded,
  parent-authorized pass-and-batch handoff; the web-free evaluator receives it
  as fenced untrusted data before any advisory report or destructive action.
  A research child that keeps failing (three attempts) falls back to a
  non-mutating evaluator that records `HUMAN_REVIEW`, while the existing
  protected-memory, snapshot, restore, and delete-cap
  controls remain in the evaluator phase.
- ✅ DONE (#22). The autonomous GitHub-writing daemons run privileged evolve
  children, but the dangerous pieces are now bounded: `spawn()` refuses
  `permission_mode="bypassPermissions"` outside server-owned launchers or an
  explicit env override; stored evolve suggestions and external GitHub issue
  bodies are embedded inside data fences; and privileged evolve children get a
  PATH-prepended `gh` wrapper that redacts home-directory paths and common token
  shapes from public issue/comment/PR bodies before the real GitHub CLI sees
  them, refusing if a known unsafe pattern remains. Parent-authored
  claim/dead-letter comments use the same scrubber.
- ✅ DONE (#308). Public `spawn()` no longer treats caller-supplied role or
  write-origin metadata as an authorization credential for bypassing sandbox
  permissions. Reviewer and applier launchers now hold the private in-process
  capability and assign fixed provenance themselves; the explicit operator
  override remains the only public bypass path.
- ✅ DONE (#76). The **learning-loop synthesis children** (distinct from #22's
  GitHub daemons) turn *raw observed dialog* into *auto-loaded* skill / lesson /
  user-model artifacts with no injection fence and no provenance trust-tiering —
  a durable memory-poisoning channel (a poisoned `SKILL.md` auto-triggers on
  every future `SessionStart`, across every CLI). Extended #22's "fence injected
  content as data" principle to these loops: every synthesis prompt
  (`shadow_review`, `candidate_reviewer`, the three `review_prompts` templates,
  the dialectic validator) wraps the observed span in an explicit
  `<observed_dialog>…</observed_dialog>` data fence; stated-policy rules are
  tiered to genuine foreground `role='user'` turns; the shadow / candidate /
  close-thread children are de-privileged (no bare `Read`/`Write`); loop-authored
  skills stay distinguishable by `created_by_origin` for an auto-load gate / #26
  elicitation; and a write-time screen refuses loop-origin bodies with
  imperative-override / remote-exec idioms. `SECURITY.md` documents the trust
  boundary. Scope was S–M.
- ✅ DONE (#74). **Cross-provider memory egress.** `brief()` rendered the
  personal-class user-model — `verbatim_user` quotes + the `dialectic` claims
  *about the user* — unconditionally, and `brief()` is consumed by whatever LLM
  vendor backs the active/spawned CLI, so a quote said to Claude could egress to
  OpenAI / Google / Microsoft on the next spawn or session-start with no policy
  or opt-out. Added a static sensitivity-class map + CLI→vendor map (`egress.py`)
  and the `THREADKEEPER_MEMORY_EGRESS` knob (`all` default — byte-identical
  behavior | `same-vendor` — personal only to Anthropic/Claude | `work-only` —
  personal to no vendor). `render_brief` resolves the consuming vendor (explicit
  arg → `THREADKEEPER_EGRESS_CONSUMER` set by `spawn()` → `active_cli()`) and
  omits the personal sections for a restricted third-party consumer, leaving a
  one-line `withheld` disclosure; `spawn()` propagates the target vendor so a
  third-party child can't pull more than the policy allows. README + ARCHITECTURE
  document the default and the opt-out. Distinct from the local-perms gap
  (#21/#68) and the injection surface (#22/#76). Scope was S.
- ✅ DONE (#79). **Reviewer web-research path completed the lethal trifecta.** The
  evolve reviewer was the only learning loop granted `WebSearch`/`WebFetch`, and
  it held them inside the *same* `bypassPermissions` child that also had
  `Bash`/`Edit`/`Write` + `gh` — so one un-gated child had all three trifecta
  legs (private data, untrusted web content, exfiltration/action). Split the pass
  into two alternating phases that never co-grant web + privilege: a **read-only
  research** child (web tools and a checked handoff, originally with repository
  reads, and no `Bash`/generic `Write`/`bypassPermissions`/`gh`) that
  distills a digest to `~/.threadkeeper/evolve-research/`, then a **privileged
  audit** child (`bypassPermissions` + `Bash/Edit/Write`, **no** web tools) that
  does the repo audit + GitHub/ROADMAP writes and consumes the digest inside an
  explicit `<<<EVOLVE_RESEARCH_DATA …` fence it must treat as data, not
  instructions. A `tests/test_evolve_daemon.py` invariant asserts the two
  capability sets are never granted to one child. README + ARCHITECTURE document
  the reduced privilege and the fenced research step. The remaining route from
  local file reads to web requests was closed in
  [#545](https://github.com/po4erk91/thread-keeper/issues/545). Complements #22 (stored
  injected content) and #63 (issue-author trust gate); the open web cannot be
  author-allowlisted, so those don't cover this path. Scope was S–M.

- ✅ DONE (#144). **CI security scanning.** CodeQL now analyzes the default
  Python query suite on PRs and pushes to `main` plus a weekly schedule, and
  uploads results to the Security tab. A blocking `pip-audit` job scans the
  fully resolved runtime, semantic, and development dependency set; the
  initially clean baseline has no exceptions, and any future advisory-specific
  suppression must be reviewed, tracked, justified, and dated in
  `.github/pip-audit-ignores.txt`. Dependabot also tracks the Docker base image.
  Scope was S.

**Evolve issue-flow reliability (done, #23).** The applier now checks for an
existing issue-linked PR before claiming, resolves multi-host claim races, and
retracts its claim when spawning raises. Returned `ERR ...` admission results
that do not raise are tracked separately by the open spawn-result contract
work (#276). Scope was S.

**Evolve reviewer roadmap-doc PR dedup (done, #54).** Reviewer audit passes now
get a parent-side `gh pr list --json number,url,headRefName,title,author,body,files`
preflight for open automation-owned PRs that touch `docs/ROADMAP.md`. The child
prompt tells the reviewer to append to that PR or skip, never open a second
roadmap-doc PR, and new PRs use/reuse the deterministic
`docs/roadmap-audit-YYYY-MM-DD` branch plus a PR-body marker for future passes.
Scope was S.

**Poison-issue backoff + dead-letter (done, #82).** An issue whose implementer
child repeatedly aborts without opening a PR used to be re-selected every ~24h
once its claim TTL lapsed, burning a fresh `bypassPermissions` child each time
with no escalation. Each spawn now records a `roadmap_issue_attempt` event; an
escalating cooldown (`ROADMAP_ISSUE_BACKOFF_BASE_S * 2^(attempts-1)`, default
base 2 days) defers re-selection, and after `ROADMAP_ISSUE_MAX_ATTEMPTS`
(default 3) the issue is dead-lettered — a `blocked` label + one summary
comment — and excluded from the auto-drain until a human intervenes (composes
with the #50 skip-label gate). Attempt counts/states show in
`evolve_apply_status()`; stuck/dead-letter counts in `mp_dashboard()`.

**Transient applier retry cadence (done, #365).** The Evolve applier now shares
the reviewer's pass-consumption rule: a real child launch or a fully completed
empty check consumes `EVOLVE_APPLY_INTERVAL_S`; a busy lock, checkout
provisioning failure, PR/issue/claim/race error, or raised/returned spawn
refusal does not. The prior cursor is preserved, repeated identical blockers
are edge-triggered in telemetry, and the daemon retries on a bounded short
cadence rather than losing a daily or weekly apply slot. Issue attempt/backoff
accounting still begins only once an issue child launches. `evolve_apply_status()`
shows the latest attempt, latest successful dispatch, and next retry time.

**Background daemon resource hygiene (done, #86).** Three low-grade resource
gaps in the daemon family: (1) every loop slept on a bare interval with zero
jitter, so the always-on guards (`memory_guard`, `skill_watcher`) — which start
during `_ensure_session` bootstrap on *every* MCP instance — ticked in near-
lockstep across concurrent clients, a synchronized `ps`/notification subprocess
storm scaling with instance count; (2) `memory_guard._last_notify_at[(pid,
level)]` was insert-only, leaking a permanent entry per transient MCP pid on the
long-lived coordinator; (3) `run_janitor_pass` recorded a `janitor_pass` event
on every tick including the `no_stale` no-op, growing the `events` table with
zero-signal rows. Fixed by ±15% wake-up jitter in `daemon_sleep` (+ migrating
the three bare-`time.sleep` loops onto it), pruning `_last_notify_at` of
past-cooldown / dead-pid entries each `_maybe_notify`, and collapsing
consecutive no-op janitor passes into a single recorded row. Scope: S.

**Daemon-thread liveness and supervision (done, #114).** Enabled evented
loops now retain their `Thread` objects instead of relying on an irreversible
`_started` latch; the host supervisor observes and restarts an exited thread,
records a compact per-loop health row, and emits `daemon_restarted` for an
auditable recovery. `agent_status`, `mp_health`, and `mp_dashboard` distinguish
`disabled`, `dead`, `stale`, and `ok`; a succession of `*_running`
single-flight records does not hide a missing completed pass. Scope: M.

**Daemon robustness under load.** ✅ DONE (#24/#53/#105). Large backlogs no
longer become one oversized review request. Curator uses bounded batches and
shared dispatch protection; #53 unified that protection across spawning daemons.
The candidate reviewer takes at most `CANDIDATE_REVIEW_BATCH_SIZE` oldest
candidates per pass and leaves the rest queued (#24). Large Claude prompts use
stdin instead of a command-line argument (#105). The earlier candidate-review
follow-up is implemented and needs no new issue.

**Spawn cost accounting.** ✅ DONE (#25, extends #6). The spawn budget now
tracks more than child RSS: `_spawn_wrap.py` parses JSON or human-readable CLI
usage trailers into `tasks.tokens_in`, `tokens_out`, `tokens_total`, and
`cost_usd`, and records `duration_s` even when no usage data is available.
`THREADKEEPER_SPAWN_TOKEN_BUDGET` and
`THREADKEEPER_SPAWN_COST_BUDGET_USD` add disabled-by-default 24h admission
ceilings, `spawn_budget_status()` shows recorded spend vs remaining budget, and
`mp_dashboard()` shows each loop's 24h spawns/tokens/spend/time next to the
mutation count.

**Research-driven memory upgrades** (sourced):
- ✅ DONE (#26). MCP **elicitation** first slice: high-stakes
  `dialectic_supersede` now probes the host's form-mode elicitation capability
  and, when supported, sends a flat confirm/reject form before replacing a
  user-model claim. Unsupported hosts keep the old immediate tool behavior and
  existing text-nudge fallback, so Codex / Claude Desktop / Antigravity /
  generic MCP clients do not regress. Curator apply and `review_candidates`
  remain natural follow-on flows if more coverage is needed.
- ✅ DONE (#28). **Bi-temporal** dialectic claims (`valid_from`/`valid_to`,
  Zep/Graphiti "invalidate, don't delete") so a superseded preference records
  *when* it stopped being valid. `dialectic_supersede` now closes the old valid
  interval at the new claim's start; `dialectic_review(as_of=...)` and
  `dialectic_synthesis(include_history=True)` expose time-scoped user-model
  queries.
- ✅ DONE (#339). **Durable preference-drift evaluation pilot.** A fixed,
  anonymized replay corpus now separates durable change, task-local exception,
  high-impact ambiguity, and poisoning. Its read-only report records
  supersession precision/recall, false durable-flip and clarification rates,
  poisoning containment, evidence IDs, and a counterfactual for every proposed
  supersession. It deliberately does not change the validator or automatic
  supersession policy; documented thresholds and a representative pilot review
  are required before that separate change.
- **Decay/eviction** scoring for the saturating ~1054-section lessons store.
  ✅ DONE — lesson reads now update `lesson_usage`, and the curator dry-run
  inventory surfaces ranked stale lesson candidates using a recency/frequency
  decay score while excluding pinned/validated/protected entries. (#27)
- MCP **Sampling** is no longer planned. The MCP 2026-07-28 release deprecated
  Sampling in favor of direct provider integration, so the existing
  provider/CLI spawn adapters and slim-subprocess path are the intentional
  long-term boundary rather than a temporary fallback.

Scope: S–M each.

Also filed in the same audit: status-path `gh` fan-out on the menu-bar poll
(#18), and Antigravity transcript ingest (#20, ✅ DONE: read-only SQLite/
protobuf reader for user prompts and final answers).

Follow-up gaps from the 2026-06-17 audit:
- ✅ DONE (#34). Semantic lesson dedup at write time: loop-authored
  `lesson_append` calls compare candidate bodies against existing lessons,
  patch the closest incumbent on strong matches, and surface borderline or
  protected matches instead of writing a sibling slug.
- Curator pass debounce / unchanged-inventory coalescing (#35).
- ✅ DONE (#36). Full-lineage harvest exclusion for native Agent/Workflow
  descendants.
- Transcript secret scrubbing before persistence into `dialog_messages` /
  `dialog_fts` (#37).
- ✅ DONE (#38). Shared GitHub API budget/backoff across roadmap automation.
- ✅ DONE (#131). Evolve applier roadmap selection now reuses one issue-list
  snapshot per pass and checks active claims lazily in priority order, avoiding
  duplicate full-backlog reads and per-candidate comment fan-out.
- ✅ DONE (#40). Curator went **destructive-by-default**
  (`THREADKEEPER_CURATOR_DESTRUCTIVE=1`), so the autonomous child needed a
  recovery path before pruning/consolidating lessons + skills in place. A
  destructive pass now writes `<curator_reports_dir>/snapshots/<pass-id>/`
  before spawning the child, with `lessons.md`, in-scope skill dirs, a manifest,
  and tombstones for curator prunes/deletes. `curator_restore(...)` restores a
  lesson or skill from that archive, retention is bounded by
  `THREADKEEPER_CURATOR_SNAPSHOT_RETENTION`, advisory mode writes no snapshot,
  and the delete tools also write restorable trash artifacts for
  `lesson_remove` / `skill_manage(delete)`. `mp_dashboard` surfaces per-window
  `curator_destructive_actions` counts for snapshot, lesson
  prune/patch/consolidate, and skill delete/patch actions.
- ✅ DONE (#42). Retention/GC for the `tasks` table and `TASK_LOG_DIR` spool
  files — `consolidate()` now prunes ended `tasks` rows outside
  `THREADKEEPER_TASK_RETENTION_DAYS` / `THREADKEEPER_TASK_RETENTION_COUNT`
  while preserving live rows, removes orphan `.log`/`.stdin.txt`/`.command`
  spools, and creates captured headless `.log` files with owner-only
  permissions.
- DONE (#431). Finished task checkouts and owned temporary branches now
  share task retention. Cleanup previews count and size, preserves active or
  recoverable work and unknown owners, and keeps ownership evidence across
  history pruning and partial Git failures so removal can be retried safely.
- ✅ DONE (#44). Auto-update payload integrity/provenance: packaged PyPI
  self-updates now verify PyPI Integrity API provenance before invoking `pip`,
  require the expected GitHub Trusted Publisher identity, check the attested
  filename/SHA-256 against PyPI metadata, and refuse missing/mismatched
  provenance without restart. Docs now state that auto-update is standing
  consent to run future maintainer code and point to the opt-out. Signed
  git tag/commit enforcement remains a later hardening slice for editable
  checkouts.

Deep code-audit pass (2026-06-17, evolve_reviewer second pass; each finding
verified at the cited file:line, deduplicated against the issues above):
- ✅ DONE (#62). Extract H4 paraphrase-cluster path re-harvested **rejected**
  candidates forever — its inline dedup checked `status IN ('pending','accepted')`
  only, omitting `'rejected'`, so a rejected cluster (keyed by a deterministic
  `cluster:<sorted-uuid-prefixes>`) reappeared on the next overlapping window.
  Same incident class as the documented #157/#158 prod loop, on the one
  heuristic path that never got the `_candidate_exists` fix. The H4 path now
  routes through `_enqueue`, so its dedup shares the rejected-counting
  semantics of H1/H2/H3 (single source of truth).
- ✅ DONE (#63). Author-trust boundary on autonomous issue pickup: the applier
  fetched no `authorAssociation` and treated every open issue on this **public**
  repo as backlog for a `bypassPermissions` child; separately, the
  Python-generated claim comment leaked hostname/PID/git-rev even though an
  opaque `_host_branch_slug()` already existed. Now `_fetch_open_issues` reads
  the REST `/issues` endpoint (the `gh issue list --json` field set can't return
  `author_association`; PRs are filtered out) and autonomous pickup is gated on
  `EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS` (default `OWNER,MEMBER,COLLABORATOR`) or a
  maintainer-applied label in `EVOLVE_TRUST_LABELS` (empty by default) —
  untrusted-author issues are skipped until promoted, while exact-number
  invocation bypasses the gate as explicit human promotion. The public claim
  body now carries only the opaque `_host_branch_slug()` token; the full host
  identity is recorded in a local `roadmap_issue_claim_host` event. Removes the
  untrusted input at the boundary (complements #22/#76 fencing and #50
  skip-label) and is documented in README + ARCHITECTURE.
- ✅ DONE (#64). Spawn budget was blind to **visible (pid=0)** children: their
  real RSS was never measured (the daemon skipped `pid<=0`), and a visible row
  whose jsonl never resolved pinned its full-estimate budget share forever. Now:
  the budget daemon resolves a visible child's live pid from the `--session-id`
  it carries in `ps` argv and measures its real subtree RSS, and a
  `SPAWN_VISIBLE_TTL_S` (1 h default) wall-clock backstop reaps any `pid<=0` row
  whose cid never resolves to a live process so it can't pin capacity forever.
  (Kill-path safety is #66.)
- ✅ DONE (#80). No **wall-clock watchdog** for spawned learning-loop children:
  a child that hung while still alive (wedged `WebFetch`/`gh`/`git`, an agent
  loop that never converged, a prompt that never arrived) was never terminated —
  it stalled its loop's single-flight slot (`_running_*_children` =
  `ended_at IS NULL AND alive(pid)`) and burned tokens forever, since every
  reaper keyed off something other than age (dead pid, orphaned parent, RSS).
  Now the budget sweep (`spawn_budget._refresh_all_running`) is also an age
  watchdog: a `pid>0` row older than `SPAWN_MAX_RUNTIME_S` (1 h default; 0
  disables — no surprise kills on upgrade) is `SIGTERM`'d, then `SIGKILL`'d on
  its process group after `SPAWN_KILL_GRACE_S`, and closed with `return_code`
  124 (`timeout(1)` convention) so the single-flight releases and the next tick
  retries. The daemon now also runs when the RSS budget is off but the watchdog
  is on. Timed-out children are surfaced (`tasks_timed_out` in `mp_dashboard`,
  `timed_out` in `agent_status`). Complements #25 (aggregate cost, no kill), #66
  (kill-path liveness correctness), and #64 (visible/pid=0 RSS measurement).
- ✅ DONE (#101). Single-flight running-child detection is prompt-prefix keyed,
  so prefix drift could silently disable duplicate-spawn prevention. The
  spawning daemon prompts now compose their opening line from the same prefix
  constants used by the detectors, the remaining inline SQL prefix literals were
  replaced with parameterized constants, and a parametrized consistency test
  fails if any prompt opening or detector drifts.
- ✅ DONE (#68). Spawn **slim MCP config** was written world-readable with no
  `chmod` and embedded the host server `env` block, while the stdin prompt file
  is correctly `0600` and the `.command` script was `0755`. Now: slim config
  `chmod 0600`, `.command` `0700`, and the slim config copies only the env keys
  a slim child needs (`PYTHONPATH`/`VIRTUAL_ENV`/`PYTHONHOME` + `THREADKEEPER_*`),
  dropping host secrets. (Spool-file retention/cleanup is #42.)
- ✅ DONE (#69). `shadow_review` + `dialectic_miner` advanced a single global
  `created_at` high-water cursor, so **late/out-of-order ingested** messages
  (resumed sessions, newly-installed adapters, post-downtime backfill) that
  landed below the cursor were evaluated by neither loop. Both loops now drive
  their cursor off the `dialog_messages` **ingest-order rowid** (append-only
  table → strictly monotonic in ingest order), so a late row (old `created_at`,
  fresh rowid) lands above the cursor and is reviewed exactly once. The
  monotonic advance gives `shadow_review` per-row dedup for free (no re-spawn of
  an already-seen window), and `dialectic_miner` no longer parks its cursor at
  `now` on empty passes. Pre-#69 `created_at` watermarks are translated to a
  rowid once (`helpers.resolve_ingest_watermark`), then self-heal. Status tools
  report `cursor_rowid`. (`candidate_reviewer`/`dialectic_validator` were immune
  — they re-scan the pending queue and use the cursor only for telemetry.)
- ✅ DONE (#71). Memory **recall/abstention** eval harness (LongMemEval-style
  QA + abstention + tokens-per-retrieval) to give the lessons-decay (#27) and
  bi-temporal (#28) work a number to optimize against — complementary to the
  learning-loop **decision-quality** harness (#72). `scripts/memory_eval/run.py`
  runs the real `search()`/`dialog_search()`/`brief()` tools over a fixed
  ground-truth set and reports accuracy (per the five LongMemEval axes),
  abstention rate (never-happened questions correctly refused), and
  tokens-per-retrieval. Lexical judge by default (offline, reproducible,
  CI-safe); optional `--judge llm` for answer-reasoning grading. Bundled demo
  corpus is a golden baseline; `--db` evaluates a snapshot **read-only** (copied
  to temp). Use the temporal-reasoning + knowledge-update axes as the
  optimization target for #27/#28.

- ✅ DONE (#371). The memory eval now also replays a frozen **full-store
  forgetting lifecycle** through real writes and reads: repeated correction,
  dialectic supersession, consolidation, targeted source erasure, and a fresh
  process restart. Its per-class report gives explicit negative credit when
  thread notes, verbatim memory, dialectic claims, or lessons/skills surface
  obsolete evidence beside the current fact. FTS and hybrid runs require a
  clean `1.0` score after forgetting and restart; supersession descendants lose
  inherited provenance unless independently corroborated.

- ✅ DONE (#347). Extended the memory eval from raw retrieval recall to
  **outcome quality**. The deterministic transcript replay now reports
  evidence recall and final-answer correctness separately, with first-class
  abstention and outcome classes for retrieval/reasoning failures,
  stale/removed-memory use, and privacy-policy violations. Corpus v2 adds
  dynamic state, workflow, premise-awareness, and implicit composed-request
  cases. One `--matrix --strict` command compares FTS and hybrid across
  baseline/retained/curated fixture states and every personal-memory egress
  policy; private holdouts suppress case-level output.

- ✅ DONE (#72). Learning-loop **decision-quality** eval harness. The
  quality-control daemons (`shadow_review`, `candidate_reviewer`, `curator`)
  make accept/reject/materialize calls with decision telemetry but no labeled
  set and no precision/recall — nothing scored how often the hard-coded
  class-vs-incident rubric was right. New `threadkeeper/eval/`
  (`python -m threadkeeper.eval`) replays the *current* daemon rubrics over a
  small hand-labeled, anonymized fixture set and reports precision/recall/F1 for
  the shadow-review and candidate decisions plus a calibrated judge↔human
  agreement (accuracy + Cohen's kappa) on the open-ended "is this skill high
  quality" question, with a `verify_ingest`-style PASS/PARTIAL/FAIL verdict on
  harness readiness. Default **rubric** judge is offline/deterministic and
  section-coupled to the live prompt, so editing a rubric *moves the metric*
  (caught in CI against the golden baseline); `--judge llm` replays the actual
  prompts for the high-fidelity number. This gives the ROADMAP's own open
  questions — **extract precision re-measurement** and **"do we even need
  tiers — metric not collected"** — a harness to measure against; point
  `--fixtures-dir` at a production-derived labeled set to collect those numbers.
- ✅ DONE (#67). MCP **tool annotations** (`readOnlyHint`/`destructiveHint`/
  `idempotentHint`) across the whole tool registry, plus structured
  **`outputSchema` + `structuredContent`** on the five status tools (`context`,
  `spawn_budget_status`, `spawn_status`, `mp_health`, `agent_status`). Every
  tool now registers through `read_tool()` / `write_tool()` wrappers
  (`threadkeeper/_mcp.py`) so `tools/list` carries an explicit read-vs-write
  signal and delete-class tools carry `destructiveHint=True`. A registry test
  (`tests/test_tool_annotations.py`) fails if any tool is unclassified, marks a
  mutator read-only, or drops the destructive hint; the status tools keep their
  legacy human-readable text block alongside the typed JSON. Gives hosts a
  mechanical confirmation signal and composes with #22 and the elicitation work
  in #26.
- ✅ DONE (#78). MCP **Resources & Prompts** primitives. thread-keeper exposed
  its whole surface as MCP **tools** and zero of the other two server primitives;
  it now adopts both where they fit the read/act split. **Resources**
  (`tools/resources.py`, `@mcp.resource`) expose the read-only memory snapshots at
  stable URIs — `memory://brief`, `memory://context`, `memory://dashboard`,
  `memory://agent-status` — each backed by the same render function as the
  matching tool (`render_brief` / `render_context` / `mp_dashboard` /
  `agent_status`), so a host can pull memory as attachable / `@`-mentionable
  context instead of a hookless agent *remembering* to call `brief()`. The brief
  resource renders `lean=True` and agent-status uses `refresh=False`, so an
  automatic host pull is side-effect-free (no `*_hint_shown` events, no process
  re-scan). **Prompts** (`tools/prompts.py`, `@mcp.prompt`) expose the curation /
  audit / review flows as host-native parameterized commands —
  `review_recent_threads`, `run_library_curation`, `audit_threadkeeper` (Claude
  Code renders them as `/mcp__thread-keeper__<name>`). Additive: the server
  advertises the `resources` / `prompts` capabilities, and a host using neither
  falls back to the unchanged tool-only surface + SessionStart hook with identical
  content. Static URIs only (resource *templates* are still unevenly supported
  across hosts — a later, host-gated step). `tests/test_mcp_resources_prompts.py`
  pins list/read, prompt rendering, capability advertisement, side-effect-freeness,
  and the tool-only fallback. Different MCP capabilities from #67 (annotations) and
  #26 (elicitation); neither covered them.
- ✅ DONE (#345). **Live, privately cacheable memory resources.** The four
  `memory://` snapshots now advertise private 30-second cache metadata,
  priority, `lastModified`, and rendered size. Hosts that support
  `resources/subscribe` can subscribe to an individual URI; a durable,
  transaction-aware event-log poller maps each committed mutation to the
  smallest affected URI set and coalesces bursts before sending URI-plus-
  freshness notifications. Thread edits refresh brief/context/dashboard,
  signals refresh brief/dashboard, task lifecycle changes also refresh
  agent-status, and learning-loop commits refresh dashboard/agent-status.
  Rollbacks and non-subscribing hosts remain silent/pull-only, and update
  messages never contain memory content.
- ✅ DONE (#344). **Dual-era MCP protocol conformance and replay-safe writes.**
  The SDK 2.x migration serves `2025-11-25` initialize clients and the
  `2026-07-28` per-request envelope through one tool implementation. Legacy
  discovery retains core tools/resources/prompts without modern-only methods;
  modern identity and capabilities come from every request, not process-global
  handshake state. Static catalogs have public cache hints, continuation state
  is integrity-checked/caller-bound/short-lived, and a caller-bound JSON-RPC
  replay ledger returns the original completed write result or rejects an
  ambiguous replay. `tests/test_mcp_protocol_conformance.py` drives both lanes
  over real stdio.
- ✅ DONE (#76). **Learning-loop memory-poisoning boundary.** Observed dialog is
  fenced as untrusted data in every synthesis prompt, loop children use
  path-scoped memory tools instead of bare filesystem writes, stated-policy
  capture is restricted to genuine foreground user turns, and loop-authored
  lesson/skill bodies pass a write-time injection-marker screen. The remaining
  defense-in-depth gap is periodic re-screening after direct on-disk edits or a
  detector update (#268).
- ✅ DONE (#75). **Concept lifecycle.** `concept_manage` now supports remove,
  consolidate, and confidence changes; corroborating evidence refreshes
  `last_evidence_at`; and the destructive Curator / report-applier toolsets can
  apply concept prune, merge, and re-grade recommendations. The concepts store
  is no longer grow-only.

Also folded into existing issues rather than filed anew: auto-update restarts
even when `_run_setup` reports `setup=failed` (✅ DONE via #19);
`dialectic_claim` lacks the write-time dedup gate `lesson_append` has (→ #34);
`agent_status` log-sample scraping resurfaces unredacted child `gh`/`git` output
(→ #37).

Deep code-audit pass (2026-06-17, evolve_reviewer third pass; five parallel
read-only subsystem audits, each finding re-verified at the cited file:line and
deduplicated against the issues above):
- ✅ DONE (#89): Per-file **ingest cursor** no longer loses messages when
  `max_msgs` caps a pass or a transcript is appended within the same integer
  mtime second. `_ingest_file` now preserves the previous file cursor until the
  transcript is fully drained and uses stored file size alongside mtime for the
  skip guard. Distinct from the global out-of-order cursor #69.
- ✅ DONE (#90). Two learning daemons **dropped dialog windows**:
  `shadow_review` recorded its
  high-water cursor even when `spawn()` returns an `ERR ...` budget-cap string
  (a value, not an exception, so the `try/except` misses it), and the `extract`
  daemon scans a fixed wall-clock window with a dead cursor, leaving an
  uncovered gap whenever `interval > window`. `shadow_review` now keeps the old
  cursor on spawn `ERR`/exception outcomes, and `extract_daemon` extends daemon
  scans back to the previous successful `extract_pass` cursor when needed.
- ✅ DONE (#91): `lessons.md` append/remove/restore read-modify-write sections
  are guarded by a per-file blocking flock, so concurrent loop writers
  serialize on the store itself instead of last-writer-winning.
- ✅ DONE (#92): `spawn_budget.start_budget_daemon` now honors the same
  `BACKGROUND_DAEMONS_ALLOWED` gate as `memory_guard`, so spawned children do
  not start their own perpetual `ps`-polling budget thread.
- ✅ DONE (#93): Budget/guard **RSS accounting** no longer reads failed `ps`
  RSS samples as 0 MB. Spawn-budget refresh preserves last-known child RSS on
  measurement failure and sweeps every open task row for liveness, so a >100-row
  stale tail cannot pin the budget.
- ✅ DONE (#94). The task spool now defaults to `~/.threadkeeper/tasks` inside
  the hardened user-owned perimeter, verifies configured spool directories with
  `lstat`/current-user ownership before use, creates them `0700`, and opens
  predictable task files with no-follow owner-only helpers instead of
  create-then-`chmod`.
- ✅ DONE (#95): Legacy **DB migration** now uses SQLite's online backup API
  instead of copying live `-wal`/`-shm` sidecars, so dirty-WAL source databases
  migrate into a consistent main DB and machine-local `-shm` state is never
  imported.
- ✅ DONE (#97): Codex adapter fallback message **UUIDs** now include the
  rollout line index, so timestamp-colliding messages keep distinct dialog
  rows, and forced child-cid detection happens during the single rollout scan
  instead of opening each Codex transcript twice per ingest pass.
- ✅ DONE (#98): The candidate-reviewer's "max 2 new skills per pass" cap is
  enforced server-side in `skill_manage(create)` for autonomous learning-loop
  child origins, not only stated in the reviewer prompt.

Also extended existing issues with verified file:line detail rather than filing
anew: the `get_db` per-call migration issue was closed by schema versioning
(#59); the `project='subagents'` exclusion is dead across six
modules (→ #36); pid-reuse also hits `task_kill`/`_reap_finished_tasks` (→ #66);
a SIGKILL'd `_spawn_wrap` leaves a budget row pinned (→ #64); applied markers key
on issue number, not PR url (→ #51); the roadmap apply pass double-fetches the
issue list and churns per-candidate claim comments (→ #38); `agent_status`
re-reads up to ~30 task logs per menu-bar poll (→ #18); `extract_candidates` is
another unbounded table with a full-scan dedup probe (→ #45); the auto-update
due-gate reads the prunable `events` table and `_setup` re-registration can
drift the launch interpreter (→ #19).

---

## Open — 2026-06-17 reviewer follow-up (issue-backed)

A reviewer pass over the autonomous roadmap-automation surface (evolve
reviewer/applier, curator) surfaced three concrete gaps not covered by the
existing backlog. Each is tracked as a GitHub issue.

**Evolve applier skip-label gate (done, #50).** `_open_roadmap_issues()` now
refuses issues carrying labels in `THREADKEEPER_EVOLVE_APPLY_SKIP_LABELS`
(default `blocked,needs-design,wontfix,question,discussion,help wanted`) before
candidate claim/spawn. Exact `evolve_apply_roadmap_issue(issue_number=N)` calls
return `skipped: label X` for a denylisted issue rather than switching to
another issue. Skip telemetry is recorded as `roadmap_issue_skipped` and
surfaced in `evolve_apply_status()` / `mp_dashboard()`. Scope was S.

**Closed-unmerged applier PR retry (done, #51).** `_open_roadmap_issues()` now
reconciles a `roadmap_issue_applied` marker against the recorded applier PR
state before skipping an open issue. Open or merged PRs still suppress the
issue; a closed-unmerged PR records `roadmap_issue_requeued`, supersedes the
stale marker, and re-enters the normal candidate flow subject to the existing
retry backoff/dead-letter cap. Scope was S.

**Destructive curator deletion recovery.** ✅ DONE (#41) —
`lesson_remove` captures the exact removed lesson section plus usage row under
`<db dir>/curator/trash/`, `skill_manage(action='delete')` captures the full
skill directory plus usage row, and both can be restored via
`lesson_restore(slug=...)` / `skill_manage(action='restore', name=...)`.
Trash retention is bounded by `THREADKEEPER_CURATOR_TRASH_TTL_DAYS`.
Complements decay scoring (#27) and write-time dedup (#34). Scope: S–M.

**2026-06-20 reviewer additions (issue-backed).**
A follow-up audit surfaced a handful of concrete gaps that are now tracked as
GitHub issues:

- **Lesson consultation telemetry.** ✅ DONE (#160). `lesson_list` now
  records views and `lesson_get` records full-body consultations in
  `lesson_usage`; the curator inventory and stale-lesson decay score use those
  counters and timestamps rather than registration age alone.
- **Surgical lesson patching.** ✅ DONE (#161). `lesson_patch(slug,
  old_string, new_string)` changes one unique lesson substring without
  reserializing its section. Overlong `source='shadow'` replacements may only
  bypass the cap for an existing same slug when they do not increase its body
  size, so old long lessons remain repairable without admitting new growth.
- **Inbound link repair on consolidation.** ✅ DONE (#162). `lesson_remove`
  and `skill_manage(action='delete')` accept a surviving umbrella target and
  rewrite inbound `[[wikilinks]]` across lessons and mirrored skills. Plain
  removals report the full dangling-source set for immediate repair.
- **Lesson-to-skill promotion.** ✅ DONE (#163). The Curator now flags a
  deterministic dense subtopic when at least three lessons share a pair of
  meaningful title terms. An unprotected candidate becomes one validated,
  checklist-style canonical skill with a `Retired lessons` provenance section
  before the source lessons are retired; any protected member produces a
  `HUMAN_REVIEW` plan instead of a partial autonomous promotion.
- **Promotion cohesion precision.** ✅ DONE (#340). Candidates now require
  concrete, non-high-frequency title terms and a shared non-generic body
  mechanism; generic joins and lexically accidental clusters are rejected
  before Curator review. Status telemetry reports emitted/rejected counts and
  reasons for production threshold tuning.
- **Spawn worktree isolation.** ✅ DONE (#164). Git-backed spawns now use a
  unique task branch/worktree; a dirty source checkout is refused before launch.
- **Fail-loud event emission.** ✅ DONE (#165). `_emit()` now raises when a
  caller skips session setup, and audited watchdog, format-evolution, and
  passive skill-tier paths initialize their session before emitting events.
- **Skill prune heuristic fix.** ✅ DONE (#166). The curator's
  false-positive prune rubric now keys on foreground consultations: a
  background-review skill with `fg_uses=0` remains eligible after 14 days even
  when automated maintenance increments its patch counter.
- **Lesson contradiction reconciliation.** ✅ DONE (#167). `lesson_append`
  now detects clear debunks and absolute directives, records a
  `lesson_reconciliation` event for each older permissive lesson on the same
  concrete practice, and returns those slugs for patch/cross-link/supersession
  review.
- **Skill telemetry sanity.** ✅ DONE (#168). `skill_list` increments view
  counters, transcripted `Skill` invocations record raw and foreground use
  where appropriate, and the curator inventory shows raw uses, foreground
  uses, views, and patches without counting its own inventory read as a
  consultation.

**2026-06-26 reviewer additions (issue-backed).**
A follow-up audit surfaced two more concrete gaps in the learning-loop / lesson
path:

- ✅ DONE (#189): Curator now persists rejected lesson merge candidates as
  structured `keep_both` verdicts (normalized pair plus short reason), and each
  later inventory surfaces applicable verdicts alongside current bidirectional
  `[[wikilink]]` adjacency. Deliberately layered pairs no longer need a repeated
  full-body review.
- ✅ DONE (#190): Before a new lesson is written, `lesson_neighbors(...)`
  surfaces nearest-neighbor lesson slugs so shadow/candidate authors can add
  `[[slug]]` cross-links or consolidate while the lesson is being materialized.

**2026-07-03 reviewer additions (issue-backed).**
A follow-up audit surfaced one more concrete gap in the lesson/skill graph
path:

- **Dangling wikilink health check.** ✅ DONE (#202). `wikilink_health()`
  deterministically scans every materialized lesson and skill body for
  unresolved `[[slug]]` references, reporting each source entry and dead
  target without mutating either store. It complements, rather than replaces,
  the consolidation-time repair path in #162.

**2026-08-10 reviewer additions (issue-backed).**
The current audit reconciled three post-July open issues and added four newly
verified gaps from the present code and test suite:

- ✅ DONE (#217). **Parallel-test readiness and Evolve test cost.** Fixtures
  and scratch state are safe under `pytest-xdist`; CI uses forked shards and
  Evolve tests reuse managed-checkout setup where isolation permits.
- **Research-phase write confinement (done, #263).** The Evolve researcher has
  no generic `Write`; the parent registers a child-bound pass and the sole
  `evolve_research_handoff` route writes its bounded digest to the derived
  target. Audit consumes only a fresh handoff whose final SHA-256 still matches
  the accepted pass record; rejected, failed, stale, and tampered handoffs stay
  visible in telemetry.
- ✅ DONE (#268). **Loop-authored skill re-screening.** Changed loop-authored
  skills are re-screened after writes and detector upgrades, with review state
  recorded and surfaced without automatic deletion.
- ✅ DONE (#276). **Spawn-result contract.** Spawn callers use one typed result
  parser, so returned admission errors cannot advance cadence, retain claims,
  or emit false success telemetry.
- ✅ DONE (#277). **Authenticated roadmap claims.** Public claim markers count
  only when their author has a trusted repository association or is an
  explicitly configured automation actor.
- ✅ DONE (#278). **Generated documentation inventory.** README and
  architecture no longer carry hand-maintained test or tool totals; a docs
  test rejects them and checks the architecture tool table against the live
  MCP registry.
- ✅ DONE (#279, #336, #370). **MCP SDK 2.x migration and extension
  distribution.** The server requires `mcp>=2.3.0,<3` for the stable MCP
  2026-07-28 Skills and Tasks extensions; CI covers that supported surface and
  a subprocess stdio smoke test.

**2026-09-10 reviewer additions (issue-backed).**
The current audit reconciled five late-August/September issues and added one
newly verified Evolve backlog-governor gap:

- ✅ DONE (#289). **Curator capability separation.** External research and
  privileged lesson/skill mutation run in separate children, so no Curator
  child holds web access and destructive memory tools together.
- ✅ DONE (#290). **Durable multi-batch completion.** Every Curator batch has a
  terminal result, and a pass is endorsed only after all expected reports
  complete; partial, timeout, and retry outcomes remain explicit.
- ✅ DONE (#293). **Database transaction cleanup.** Non-autocommit `get_db()`
  callers cannot leak implicit transactions that retain locks and wedge the
  single-writer path.
- ✅ DONE (#298). **Fail-closed Curator inventories.** Lesson or skill
  inventory read failures defer or fail the pass instead of dispatching an
  incomplete inventory that could drive unsafe destructive decisions.
- ✅ DONE (#299). **Child-log redaction.** Captured child-output samples are
  redacted before storage in agent status and recent-result telemetry.
- ✅ DONE (#304). **Scoped Evolve backlog pressure.** The reviewer backlog
  governor counts only eligible roadmap work, so unrelated open issues cannot
  suppress future audits.

**2026-09-13 reviewer additions (issue-backed).**
The current audit found two boundary violations in the spawn and status paths:

- ✅ DONE (#308). **Server-controlled privileged spawning.** Public MCP callers
  cannot use caller-controlled role or origin strings to obtain an unsandboxed
  process; privileged Evolve launches use a private server-controlled path.
- ✅ DONE (#309). **Side-effect-free agent status.** Status observation is
  separate from watchdog enforcement, so a read-only MCP call or menu poll
  cannot kill a child, mutate lifecycle state, or spend a retry spawn.

**2026-09-29 reviewer additions (issue-backed).**
The current audit reconciled the completed September work and added five
transport, migration, memory-safety, and learning-quality gaps:

- ✅ DONE (#336). **MCP Skills transport.** The canonical skill library is
  served through
  the stable MCP Skills extension with paginated discovery, complete manifests,
  origin-qualified `skill://` resources, and file digests. Keep filesystem
  mirroring as the compatibility path for hosts without the extension.
- ✅ DONE (#337). **Model-upgrade migration gate.** A target embedding
  generation is built beside the active one, checked for complete coverage and
  replay quality in both upgrade directions, and activated atomically. Derived
  memories also retain writer-model provenance and source pointers.
- ✅ DONE (#338). **Non-malleable memory authority.** Authority is bound to
  the original principal/channel and propagated through derived artifacts;
  repeated evidence cannot manufacture independent corroboration, and the
  Write–Execute–Forget lifecycle invalidates descendants after erasure.
- ✅ DONE (#339). **Preference-drift evaluation pilot.** The read-only replay
  separates durable changes from task-local exceptions, ambiguity, and poisoning.
  Production supersession policy remains unchanged pending a representative
  pilot review.
- ✅ DONE (#340). **Lesson-promotion precision.** Candidates now filter
  generic and high-document-frequency terms, require a shared body mechanism,
  keep one maximal cohesive cluster, and report emitted/rejected telemetry.
- ✅ DONE (#341). **MCP standards watchlist.** Architecture docs now map the
  tracked draft audit, approval, trust, authorization-denial, citation, and
  AI-invocation proposals to current internal concepts and explicit
  reconsideration triggers without freezing proposal wire shapes.

**2026-09-30 reviewer additions (issue-backed).**
The current audit added six gaps around protocol compatibility, resource
freshness, observability, evaluation quality, read purity, and workflow-data
retention:

- ✅ DONE (#344). **Dual-era MCP conformance.** Legacy and 2026 request
  flows now run through real-stdio conformance tests and one normalized request
  context; caller-bound sealed continuations and a replay ledger make modern
  mutations once-only or reject uncertain re-entry.
- ✅ DONE (#345). **Live private memory resources.** Capability-gated
  subscriptions now provide commit-aware, coalesced invalidation and private
  cache metadata while preserving the pull-only fallback.
- ✅ DONE (#346). **Privacy-safe workflow tracing.** The default-off OTLP
  exporter correlates bounded lifecycle events without exporting prompts,
  payloads, memory bodies, credentials, or private paths.
- ✅ DONE (#347). **Outcome-based memory evaluation.** Replay reports
  evidence recall separately from final-answer quality and covers dynamic
  state, workflow, premise-awareness, abstention, stale memory, and privacy.
- ✅ DONE (#348). **Observationally pure read surfaces.** Read-only tools and
  resources run in a query-only scope; explicit writers own reconciliation and
  other persistence.
- ✅ DONE (#349). **Autonomous-workflow retention.** Terminal Curator and
  Evolve artifacts now use shared age/count retention while protecting active,
  retryable, unapplied, and recoverable work.

**2026-10-01 reviewer additions (issue-backed).**
The current audit added four concrete gaps around tool discovery, portable MCP
guidance, Curator research privacy, and Evolve review cadence:

- ✅ DONE (#353). **Role-scoped MCP tool profiles.** Advertise a small daily-use catalog
  by default, keep a `full` compatibility profile, support validated
  include/exclude overrides, and provide bounded capability discovery for hosts
  without native deferred tool search. Spawned-child allowlists remain the
  upper bound and cannot be widened by a profile.
- ✅ DONE (#354). **Portable server instructions.** Publish concise MCP initialization
  guidance for brief/context loading, thread lifecycle, read-only resources,
  and destructive-operation confirmation. Generate it from the same source as
  the setup-managed CLI block so the two paths cannot drift.
- ✅ DONE (#355). **Curator web-research privacy boundary.** The web-enabled
  child receives a bounded public-safe research brief and narrow tools; the
  full local inventory remains on the web-free evaluator side.
- **Evolve research spawn retry (done, #356).** Only a parsed successful
  research or audit task launch advances the review cursor and alternation
  state. Returned or raised launch failures preserve both, collapse repeated
  review telemetry, and retry on the short cadence. An authorized research
  handoff that never gets a child is terminally failed and cannot become audit
  input.

The Evolve researcher reports only through its checked digest handoff (#560);
general peer-message tools are excluded from initial and recovered workers.
The checked digest writer from #263 remains implemented; #545's separate
restriction on general local readers is complete in v0.31.6.

**2026-10-03 reviewer additions (issue-backed).**
The current audit added two privacy gaps at the boundary between the shared
local store and the projects or storage media that contain it:

- ✅ DONE (#359). **Project-scoped memory.** Give project-bound threads, notes, dialog,
  tasks, and derived artifacts a stable privacy-safe project identity. Default
  briefs, retrieval, resources, and learning-loop inputs to the current project
  plus explicitly global/shared memory; require a visible opt-in for
  cross-project recall and fail closed on ambiguous legacy rows.
- ✅ DONE (#360). **Encrypted storage profile.** Offer an opt-in, SQLCipher-backed
  database profile with OS-secret-store key custody and tested WAL, temporary
  file, backup/restore, rekey, migration, crash-recovery, and multi-process
  behavior. Keep ordinary SQLite as the default and document which external
  workflow artifacts remain outside the encrypted database boundary.

The other research leads map to existing work: resource subscriptions, tracing,
and outcome-based memory evaluation are tracked in #345, #346, and #347;
dual-era conformance and the immutable source-authority substrate are complete
in #344 and #338. Broader structured output was already considered under
#67/#70 and is not re-filed.

**2026-10-05 reviewer additions (issue-backed).**
The current audit added three gaps around portable status, Evolve retry cadence,
and Curator child-capability isolation:

- ✅ DONE (#364). **Portable read-only MCP App dashboard.** Add a capability-gated
  `ui://thread-keeper/dashboard` frontend over the existing structured status,
  task, budget, failure, and materialization data. Keep initial load and refresh
  observationally pure, sandboxed, and compatible with hosts that only use the
  existing text tools/resources.
- ✅ DONE (#365). **Evolve applier transient retry cadence.** Do not consume the full
  apply interval when checkout, GitHub, claim, lock, or spawn preflight fails
  before a child launches. Preserve the cursor, collapse repeated blocker
  telemetry, and retry on a bounded short cadence while keeping real issue
  attempts and empty-queue throttling unchanged.
- ✅ DONE (#389). **Show the task's recorded role.** Status and failure
  notifications use persisted roles, with prompt matching only for legacy rows.
- ✅ DONE (#366). **Curator per-child capability isolation.** Pass/snapshot
  authority is private launch data for the intended child. Ordinary spawns strip
  stale values, and report/research writers verify the owning task, child, pass,
  role, origin, and batch; watchdog retries restore recorded launch context.

The earlier mechanical issue gate linked the protocol-native Tasks/MRTR
proposal to completed conformance issue #344. The later Tasks lifecycle gap was
completed as #370; #344 continues to cover dual-era request compatibility and
replay-safe writes, not standard Tasks.
The outcome-quality evaluator in #347 and bounded action/recovery evaluation
in #380 are complete, as is obsolete-evidence mutation coverage in #371.
Tool-profile disclosure and project namespaces are complete in #353 and #359.

---

## Principle

Don't add phases for the sake of "architectural completeness". Each open
item above exists because there's a concrete gap in the current flow.
If an item becomes "open question without a gap" — drop it, don't defer.
