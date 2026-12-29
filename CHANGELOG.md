# Changelog

All notable changes to this project are documented in this file.
Format loosely follows [Keep a Changelog](https://keepachangelog.com/);
version bumps follow semver per the policy in
[CONTRIBUTING.md → Releases](CONTRIBUTING.md#releases).

## [Unreleased]

## v0.37.1 — 2026-12-29

### Fixed

- Background workers now run Python tests against the task checkout even when the MCP server uses a separate installation.

## v0.37.0 — 2026-12-23

### Added

- Lessons now sync between your machines, and Hermes agent conversations are
  searchable from every client.
- With sync on, lessons now reach your other machines like threads and notes
  do. `lessons.md` stays an ordinary file: edits made by other programs are
  picked up too. The first exchange merges the files that differ and keeps the
  replaced texts recoverable. See "Lessons" in `docs/sync.md`.
- Hermes agent conversations are imported, so `dialog_search` in any client
  finds them. `THREADKEEPER_HERMES_DIALOG_SOURCES` picks the sessions stored
  whole, `THREADKEEPER_HERMES_SUMMARY_SOURCES` the ones stored as an outcome
  only (Kanban tasks, scheduled jobs), and
  `THREADKEEPER_HERMES_SUMMARY_MIN_CHARS` skips trivial outcomes. Setup prints
  the MCP entry for `~/.hermes/config.yaml` instead of editing the file.

### Changed

- The MCP SDK is held below 2.4, whose task handling is not supported yet.

## v0.36.1 — 2026-12-18

### Fixed

- With sync on, each machine now reviews only the conversations it
  imported itself. Before, every machine reviewed the same synced
  conversations again, multiplying the model time spent on them.
- The dialectic validator works on a synced database again. It had stopped
  there: it could not read the observation ids sync uses.
- A machine no longer returns another machine's validator batch to the queue.
- A validator batch that timed out is no longer started a second time by the
  watchdog.

### Changed

- On a database that already syncs, conversations imported before this
  update and not yet reviewed, and the backlog of pending dialectic
  observations, are not reviewed automatically. Everything imported after
  the update is.
- `tk-sync-migrate --apply` refuses a `--db` path that is not the configured
  database.
- Upgrading machines that sync with each other needs the exchange stopped
  first. See "Upgrading a syncing pair" in `docs/sync.md`.

## v0.36.0 — 2026-12-16

### Added

- On macOS, you can now switch schedules on and off, see which model Auto chose and set daily limits for new agents.
- Settings now show when two agents share a schedule, when work starts
  on an event and which limits make a watchdog active.

### Fixed

- The settings editor recognises 10-minute intervals and supported
  `xhigh` effort. Saved manual choices stay available when Auto takes over.
  Settings that need attention have a separate, expandable list.
- You can turn off memory-based stops while keeping warnings enabled.
- The macOS installer now includes its version marker before signing the
  app, so the installed copy passes the macOS signature check.
- Pausing background work stops the active host. Changes to import and
  monitoring schedules now reach the running service.

### Documentation

- Start with a short example and follow links to detailed guides. Release
  checks compare the README with the release notes and the schedule guide
  with the app defaults.

## v0.35.1 — 2026-12-16

### Fixed

- On macOS, testing Thread Keeper with an isolated database now leaves your
  menu-bar app and login item in place. A test copy could previously take over
  and show an empty agent history.

## v0.35.0 — 2026-12-16

### Added

- People who run background agents can now compare each role's daily and
  weekly token use with its results. The reviewer checks its own work too.
  The report separates accepted work, later use and merged fixes.

### Fixed

- Claude workers now report totals from the final response. Earlier counts
  could reflect a single step. Older records stay marked as unverified.
  Codex workers use the usage trailer to avoid counting numbers in tool output.

## v0.34.0 — 2026-12-16

### Changed

- Every Evolve audit now checks system failures, token use, memory growth,
  security and work passed between agents. Missing reports appear as failures.
- Approved issues are handled by category, impact and age. Existing approval,
  trust and retry rules still apply.
- Skill checks now count toward the same daily limits as background workers.
  Budget status includes Caliper usage and shows missing counts separately.
  Automatic GitHub activity still requires setup.

## v0.33.0 — 2026-12-16

### Changed

- ThreadKeeper now checks new and updated skills on real past requests by
  default. It publishes only when the skill improves the answers. Caliper
  uses the existing Codex or Claude Code login. Setup shows which account
  type is available or how to sign in. The check sends selected requests
  and skill text to that model and uses the account's quota.
- Curator's optional review of installed skills uses the same clients.
  The separate Caliper login and Docker image are no longer needed.

## v0.32.0 — 2026-12-16

### Added

- Users can require a skill to improve answers on real past requests before
  it enters their library. The check compares answers with and without the
  skill. A tie, a lower score or an incomplete check keeps the current
  version in place.

## v0.31.17 — 2026-12-16

### Fixed

- Shadow Observer skips reviews when there is no new user message.
  It sends up to eight matching skills with each review, reducing the
  amount of text sent to the model. Duplicate checks still cover the
  full skill library.

## v0.31.16 — 2026-12-16

### Fixed

- Scheduled Curator reviews now spend model quota only on new or changed
  lessons and eligible skills, including edits to supporting files. When
  nothing needs review, Curator starts no research or review sessions.
- Stop Curator passes from spending child sessions on pinned skills and on
  protected skills nobody has used, such as an installed third-party skill pack.
- Pause a Curator pass for 30 minutes when a child hits a provider usage limit,
  without using the batch's retry attempt, instead of failing every remaining
  batch until the limit resets.

## v0.31.15 — 2026-12-16

### Fixed

- Keep repository audits available when public research lacks credentials or
  isolated launch support, and retry research after the next review interval.

## v0.31.14 — 2026-12-16

### Fixed

- Protect credentials and private home paths in background loop diagnostics
  shown in status feeds, while keeping stored diagnostics available for inspection.

## v0.31.13 — 2026-12-16

### Fixed

- Keep public Evolve research findings in the checked digest handoff until
  the web-free audit can review them, including after worker recovery.

## v0.31.12 — 2026-12-15

### Fixed

- Keep attached memory fresh for modern MCP listeners, including changes made
  by another process, without requiring a legacy subscription.

## v0.31.11 — 2026-12-15

### Fixed

- Release Evolve and Curator polling connections promptly, including on early
  exits and errors, so repeated background checks do not retain them.

## v0.31.10 — 2026-12-15

### Fixed

- Start sessions faster on large histories. The brief looks up events for
  each quoted thread and checks only recent messages for active conversations.
  The first launch builds a new index on existing databases.
- Keep proposal reviews on schedule after a restart or an early wake-up.
  The reviewer waits only for the time left until the next review is due.

## v0.31.9 — 2026-12-14

### Fixed

- Stop the background ingester from re-reading every stored vector on each
  tick. On a store with a few hundred thousand messages that check took
  seconds, ran every three seconds, and starved other writers. Rows waiting
  for a vector are now found through an index, and the search for lost vectors
  examines a fixed number of rows per tick.
- Do not store a vector computed from text that was edited while it was being
  encoded; the row stays queued instead.
- Embed concepts received from a peer when the active generation is contextual.
- Mirror valid embeddings into the vector index even when they sit behind
  embeddings the index rejects.
- Keep search consistent after a sync. A row received from a peer replaced the
  local one wholesale, which left the old text in the full-text indexes; rows
  are now updated in place. Stores already affected are checked once before
  the next merge and only the indexes that disagree with their tables are
  rebuilt.
- Do not let a sync overwrite a local edit made while a changeset is being
  merged. The whole changeset is one write transaction taken before the first
  comparison; it is applied completely or not at all.
- Keep the local vector of a row whose text a merge did not change, and stop
  using the vector of the old text as soon as a merge changes it.
- Answer a push with `503` when the database is busy instead of hanging or
  applying part of a changeset; the peer retries on its next tick.
- Stop a version upgrade from marking every replicated row as a fresh local
  edit, which made the next sync resend whole tables and could overwrite
  edits made on another machine.
- Do not record the same delete again when a push is repeated.
- Make an idle sync cheap. Each reconcile read every replicated row and
  rebuilt a full-text index on both machines even when there was nothing to
  exchange. Changes are now read through an index on origin and timestamp, so
  the cost follows what has to be sent; an idle reconcile is one request and
  writes nothing.
- Do not lose a row written while a changeset is being read: the changes and
  the version vector sent with them now come from one snapshot.
- Report a sync that keeps failing. Failures were logged at debug level only;
  the first failure of a kind is now a warning, repeated at most every 15
  minutes, and recovery is logged once.
- Keep working down the local vector queue from the reconcile tick when the
  peer is unreachable or refuses a push.
- Keep the tool list responsive while a large skill library is being read.
  A host without its own skills folder receives the library over MCP; reading
  and hashing every skill file ran on the server's event loop, so a host that
  asked for resources and tools together waited for the whole library before
  it got its tools, and could give up with a tool-listing error. The library
  is now read in a worker thread.

### Added

- `tk-vector-maintain --db PATH` finishes local vector maintenance on one
  database file offline, for nodes where no background process runs.
- `THREADKEEPER_SYNC_TIMEOUT_S` (default 30) sets how long the client waits
  for one peer request.

## v0.31.8 — 2026-12-13

### Fixed

- Keep worker counts, memory totals, and loop activity accurate when the status
  view omits older worker details. The view shows how many rows are omitted.

## v0.31.7 — 2026-12-13

### Fixed

- Prevent overlapping local reviewer calls from publishing duplicate roadmap issues. Competing calls can retry after the first finishes.

## v0.31.6 — 2026-12-13

### Fixed

- Keep local files and private memory out of Evolve public research while preserving its checked handoff. Research now requires a Claude API key and a CLI with bare mode.

## v0.31.5 — 2026-12-13

### Fixed

- Let read-only and proposal workers read cached agent status without changing database tables. An unavailable GitHub budget cache is shown as unknown.

## v0.31.4 — 2026-12-13

### Fixed

- Verify managed skill copies with bounded content memory, including large assets, while reporting incomplete or changing files as failures.

## v0.31.3 — 2026-12-12

### Fixed

- Keep unavailable or unreadable skills out of review suggestions until their sources are restored and validated. Skill listings show the recovery action.

## v0.31.2 — 2026-12-12

### Fixed

- Protect shared memory from unmerged or modified source checkouts before startup or maintenance can change it. Development runs must explicitly select isolated test data.

## v0.31.1 — 2026-12-12

### Fixed

- Release database connections promptly after lesson lookups and listings, including failed and empty reads.

## v0.31.0 — 2026-12-12

### Added

- Reuse one verified public research digest across skill batches in a Curator pass, reducing repeated searches while keeping each review separately authorized.

## v0.30.18 — 2026-12-12

### Fixed

- Refuse Evolve and Curator workers that lack tools required for their assigned work before reserving capacity.

## v0.30.17 — 2026-12-12

### Fixed

- Let approved workers continue after a timeout with their original access and pending handoff, while refusing recovery when the saved authority cannot be verified.

## v0.30.16 — 2026-12-11

### Fixed

- Prevent repeated improvement issues when the same title returns with different evidence.

## v0.30.15 — 2026-12-11

### Fixed

- Reduce memory used when Shadow review processes a large conversation backlog, while preserving review progress.

## v0.30.14 — 2026-12-11

### Fixed

- Refresh subscribed briefs when remembered preferences or their evidence change, so clients can stop using retired claims.

## v0.30.13 — 2026-12-11

### Fixed

- Warn when learned advice adds or edits settings in supported user-level CLI configuration files. Existing consent and restoration safeguards apply.

## v0.30.12 — 2026-12-11

- **Fixed: unapproved work stays on the configured schedule.** A completed
  check with only unapproved or untrusted issues no longer schedules an hourly
  retry. Approval and trust details remain visible.

## v0.30.11 — 2026-12-11

- **Fixed: skill reviews avoid false missing-file warnings.** Explicitly
  illustrative, non-bundled paths and application-root files are distinguished
  from missing skill inputs. Ambiguous and mixed references remain visible.

## v0.30.10 — 2026-12-10

- **Fixed: large worker logs use bounded memory when viewed.** Completion
  results and log tails read a limited suffix and show when earlier output
  was omitted.

## v0.30.9 — 2026-12-10

- **Fixed: research workers keep their approved access.** Evolve and Curator
  use a restricted Claude launch with only the required tools and checked
  handoff. Other adapters are refused before a worker is reserved.

## v0.30.8 — 2026-12-10

- **Fixed: safety checks recover when their thread exits.** The shared host
  observes and restarts enabled spawn watchdog and memory guard threads, and
  their health appears in status without starting work from a status read.

- **Added: memory proposals are decided automatically.** Writes proposed by
  background and session agents waited for `memory_proposal_decide`, which
  nobody ran, so the queue only grew. A new proposal-reviewer loop
  (`THREADKEEPER_PROPOSAL_REVIEW_INTERVAL_S`, default 900; 0 = off) hands
  pending proposals, with the evidence they cite, to an independent verifier
  child that can only record `memory_proposal_verdict`. The server then
  applies each verdict through the original tool and its gates, at the
  proposer's authority and in the proposal's own project. Queue-closing
  `reject_candidate` proposals are applied without a verifier. A proposal
  skipped twice, or left half-applied by a dead process, is closed as failed.
  New tool `proposal_review_run(force, dry_run)`; new role
  `proposal_verifier`.
- **Fixed: user-model proposals cite a message that exists.** The validator
  showed its child only the first 20 characters of a message id, so most
  proposed claims and evidence named a source that could not be found and
  would have been refused. The whole id is shown now, and a pending proposal
  whose cut id starts exactly one stored message gets the whole id.
- **Fixed: Curator promotions no longer wait for an evaluation that is not
  set up.** The verifier was told to test every promotion and skill repair
  with the behaviour evaluation. Without `THREADKEEPER_CURATOR_CALIPER_DIR`
  that evaluation cannot run, so each pass left the change waiting for it.
  The verifier now decides from the full text and the cited sources, and is
  not given the evaluation tool.
- **Changed: the lesson index lists only lessons in use.** The index is loaded
  into every session and grew with every lesson (about 51 000 characters for
  760 lessons). It now lists a lesson while it is new (30 days), pinned, or
  was opened within `THREADKEEPER_LESSON_INDEX_IDLE_DAYS` (60). The other
  lessons stay in the store, the header says how many, `lesson_list` finds
  them, and opening one puts it back. Every lesson stays listed until the
  recorded opens cover the window; 0 keeps the old behaviour.
- **Fixed: a skill is no longer listed twice in a session.** The server
  published the skill library over MCP to hosts that already read it from
  their own skills folder, so Claude Code showed every skill a second time as
  `thread-keeper:<name>`. A server launched by Claude Code, Codex or
  Antigravity now publishes no skills over MCP; other hosts still get them.
- **Fixed: the reviewer can file new issues again.** The issue gate compared
  a whole new issue text with title-only ledger rows, so most new work was
  refused as a duplicate of an unrelated old issue and ended only in the
  roadmap document. Ledger rows are now matched title to title, and the audit
  files remaining work as an issue because the applier reads open issues only.
- **Fixed: a promoted suggestion the applier cannot land goes back to the
  reviewer.** The applier child can only open a pull request for a brief
  change, so a suggestion that was already implemented or needed other code
  was dispatched again on every turn and held the queue. It now returns to the
  reviewer with the reason and becomes an issue or is dismissed.
- **Fixed: the daemon host takes loop settings from the shared env-file, not
  from the client that started it.** The host inherited the whole environment
  of the session that spawned it, so one client's env block could silently
  replace the cadence set in `~/.threadkeeper/.env` for every loop. A knob the
  env-file sets now wins in the host, and the host no longer mirrors a
  client's env-block file.
- **Fixed: a host restart no longer delays the reviewer, curator, or probe by
  a whole interval.** After a not-due check these loops slept one full
  interval, so a weekly review could run up to a week late after each
  restart. They now sleep only until the pass falls due.
- **Fixed: the user model learns from dialog that has no project.** The
  dialectic miner and validator read their input with the recall filter, which
  hides every row ingest could not tie to a repository, so almost no user
  reply reached the model. Both now read every scope, like the extract and
  shadow loops.
- **Fixed: a finished validator batch is closed by the host.** A validator
  child may not mark observations processed, so each batch was requeued three
  times and then dropped. A clean exit now marks the batch processed and a
  failed task requeues it.
- **Fixed: probe answers reach the grader from every CLI.** The answer file
  sat outside the directory a sandboxed child may write, so a probe routed to
  such a CLI was never graded and ran again on every pass. The file now lives
  in the background workspace.
- **Fixed: stale Curator reports no longer block the applier.** The applier
  replayed the oldest endorsed pass first and applied nothing from it. Only
  the newest endorsed pass is eligible now, and Curator reports take turns
  with promoted suggestions.
- **Changed: the brief counts every pending memory proposal.** It showed
  skill proposals only, so lesson proposals from background agents waited
  unseen. The line is now `memory_proposals pending=N` with skills, lessons
  and other writes, limited to what the session may review.
- **Changed: CI and release workflows pin every action to a commit.** The
  workflows referred to actions by tag or branch, which their owners can
  move. Each reference is now a full commit SHA with the version in a
  comment.
- **Fixed: more secret shapes are masked before transcripts are stored.**
  Private key blocks, JSON web tokens, and passwords inside URLs used to be
  kept as written in the searchable dialog store.
- **Fixed: the sync server answers malformed requests and drops silent
  connections.** A client that opened a connection and sent nothing held a
  server thread forever, and a bad `Content-Length`, a non-ASCII
  `Authorization` header, or a malformed change ended in a server error
  instead of an answer.
- **Fixed: auto-update installs exactly the release it verified.** The
  update check read a release's provenance and then ran an unpinned
  `pip install --upgrade`, which could fetch a newer release or another
  file. The update now installs the verified version by its checked SHA-256
  digests and then that version's dependencies.
- **Fixed: messages from other sessions are shown as data, not as
  instructions.** The inbox hook placed peer messages directly in the
  model's context and told it to handle them before the user's request, so a
  child that had read an untrusted page could steer a foreground session.
  Messages now arrive inside a marked block that a message cannot close.
  Run `thread-keeper-setup` to install the updated hook.
- **Changed: a client can no longer pre-approve arbitrary tools for a spawned
  child.** `spawn()` used to pass a caller's tool list straight to the child,
  so one call could start a child that ran shell commands with no permission
  check. A client may now pre-approve only thread-keeper tools and `Read`,
  `Glob`, `Grep`; other requests are refused, and the child can still ask
  for them under its permission mode. Set
  `THREADKEEPER_SPAWN_PREAPPROVED_TOOLS` to allow more. Background loops are
  unaffected.
- **Fixed: storing a transcript message no longer scans the whole dialog
  table.** The search index is kept current by a per-row lookup that could
  not use an index, so each stored message cost about two seconds on a large
  store while the database write lock was held. Notes and other memory writes
  timed out with "database is locked". Two indexes make the lookup direct.
  They are added on the next start, without a schema version change, so
  already-running sessions keep working.
- **Fixed: transcript ingest no longer blocks every other memory write for
  minutes.** For each skill use in a transcript, ingest checked whether the
  session belonged to a spawned child while it held the database write lock.
  The check reads whole transcripts and took seconds per skill use, so notes
  and other writes timed out with "database is locked". The check now runs
  once per session before the write begins.
- **Fixed: a spawn request can no longer run shell commands through its
  permission mode.** The mode was copied unquoted into the script a visible
  child starts from. `spawn()` now accepts only the modes the Claude CLI
  knows and refuses anything else before a file is written.
- **Fixed: a sync peer can no longer read tables outside the replicated
  set.** Column names in a peer's rows were placed into SQL as sent. A
  changeset naming a column its table lacks is now refused as a whole.
- **Fixed: the `gh` wrapper scrubs every place a child publishes text.**
  Titles, the short `-F` body-file flag, piped bodies, flags placed before
  the subcommand, `pr comment`, `pr edit`, `pr review`, `issue edit`, and
  `gh api` fields used to reach GitHub unscrubbed.

## v0.30.7 — 2026-12-10

- **Fixed: roadmap audits review current code.** Before a reviewer starts, it
  fetches and verifies the configured base in its isolated worktree. A failed
  preparation stops the audit, while the verified provisioning checkout stays pinned.

## v0.30.6 — 2026-12-10

- **Fixed: replaced Curator advice stays retired after cleanup (#506).** Older
  reports no longer return to the queue when newer audits expire. Their frozen
  bodies can age out while pending work and recovery material stay protected.

## v0.30.5 — 2026-12-09

- **Fixed: stopped workers now appear in failure history.** When a worker
  times out and its retries are exhausted or disabled, its role and reason
  are shown and it can trigger a failure notice. Successful continuations and
  recovery managed by the worker's own loop stay quiet.

## v0.30.4 — 2026-12-04

- **Clarified deployment and memory access limits (#491).** The architecture
  now explains optional sync across trusted machines, existing local memory
  controls, and the remaining limits on hosted users and task access.

## v0.30.3 — 2026-11-25

- **Fixed: task log reads stay inside the registered task spool (#478).**
  Invalid or unknown task IDs and unsafe directory or file links are refused
  without changing permissions. Registered captured logs remain available.

## v0.30.2 — 2026-11-24

- **Fixed: memory updates stop after unsubscribe or disconnect (#486).**
  Repeated subscriptions on one connection no longer produce duplicate updates.
  Other clients and resource subscriptions continue independently.

## v0.30.1 — 2026-11-22

- **Documented: check child setup without recording credentials (#483).**
  The offline diagnostic recipe compares a synthetic marker with an absent
  control and reports only presence and a fixed result code. It explains the
  forwarding list, safe variable additions, and disposable probe cleanup.

## v0.30.0 — 2026-11-16

- **Added: repair a lesson summary safely (#469).** A reviewer can correct
  outdated list advice while keeping the lesson body and history. The edit
  checks the current lesson and saves a recovery copy before writing.

## [Unreleased]

- **Fixed: a new session brings a dead daemon host back.** A session's server
  started a host only when it opened its session, on its first write.
  Sessions that only read never did, so after the host stopped one machine
  ran without background loops for seven hours. Each server now checks for a
  live host when it starts, in a background thread so the MCP handshake is
  not delayed.
- **Changed: a roadmap applier runs the full suite once.** A local full run
  takes about 30 minutes, and the instruction to re-run it until green used
  up the child's one-hour budget before it could open a PR. The applier now
  runs focused tests while it works, the full suite once at the end, and only
  the failed tests after that. CI still runs the whole suite before merge.
- **Fixed: the lock diagnostics name the real holder.** The host log called
  every connection inside a transaction a write holder, including the ones
  that were only waiting for the lock or had failed to write, so the victims
  hid the cause (eight "holders" at once). A holder now has to have changed
  rows; the others are counted as waiting. Failed writes in the claim, notify
  and ingest bookkeeping now roll back instead of leaving the transaction open.
- **Fixed: memory cleanup no longer kills running agents.** Orphan cleanup
  matched any process whose command line contained `threadkeeper.server`. A
  spawn wrapper carries that text in its agent's MCP config, so once its host
  exited the wrapper looked like an orphaned server and was stopped, taking
  the agent with it. The test suite triggered this too: its tool sweep ran
  `agent_memory_cleanup()` for real against the machine's processes, which
  killed evolve appliers that were running the suite. Only a process that runs
  `-m threadkeeper.server` itself now counts, and the sweep calls every tool
  with `dry_run=True`.
- **Fixed: a child-death alert shows the CLI's message, not raw JSON.** A
  Claude CLI run ends with a JSON result line, and the alert body was that
  line as is. It now shows the message inside it, for example "You've hit
  your 5-hour limit · resets 8:10pm".
- **Fixed: no "evolve_review loop failed" alert while an applier works.**
  The reviewer cannot refresh the shared checkout while an applier is using
  it. That is a normal wait, so the pass now records `repo_busy` and retries
  on the short cadence instead of raising a failure notification.
- **Fixed: a dead-lettered issue gets its `blocked` label.** The repository
  had no `blocked` label, so adding it failed every time while the comment
  still said it was applied. The applier now creates the label when it is
  missing, and the comment states what really happened.
- **Fixed: background loops come back right after an auto-update.** The
  daemon host used to exit after an update, but it is also the process that
  respawns a missing host, so the loops stopped until some new session
  started one (32 to 47 minutes in recent days). The host now restarts itself
  in place with the same pid, so its running child agents keep their parent.
- **Fixed: a timed-out child is reported as a timeout and continued.** The
  spawn watchdog now records the timeout before it stops the child. Before,
  the child's own exit recorder wrote first, so a one-hour kill looked like an
  ordinary crash with code -15, no timeout event was written and the
  configured continuation never started. The recorder now keeps the timeout
  code, and a child is not killed until the verdict is saved.
- **Fixed: a working daemon host is no longer killed as wedged.** The
  wedge check read only sessions labelled `daemon-host`, but a host whose
  first background loop opened its session first was labelled with the
  default client. Its fresh heartbeat was invisible, so the check killed a
  healthy host every 10 to 17 minutes and could leave a machine without
  background loops for hours. The check now reads the heartbeat of the pid in
  `host.pid`, and the host sets its label before it starts any loop.
- **Fixed: learning loops now see your dialog.** Most transcripts are stored
  `unresolved` because ingest can tie only a few of them to a repository, and
  the extract, shadow and candidate-review loops used the recall filter, so
  they saw almost nothing. They now read every scope inside the server
  process; spawned children keep their namespace cap. Whatever the loops
  derive keeps the scope of the dialog it came from, or becomes a global
  skill or lesson, so recall isolation between projects is unchanged.
- **Fixed: the candidate reviewer can resolve its queue.** Its child has
  `propose` access, and `accept_candidate` / `reject_candidate` used to be
  denied. Both are proposals now. The loop applies the reviewer's rejections
  itself at the start of the next pass; acceptances, skills and lessons wait
  for `memory_proposal_decide`. Candidates with a proposal in flight, or a
  declined acceptance, are not shown again. Canary checks ignore rejections
  and count `accept_candidate` on a canary id as a failure.
- **Fixed: the shadow window has a character budget.** One window carries at
  most `THREADKEEPER_SHADOW_REVIEW_MAX_CHARS` (300,000) rendered characters,
  and the cursor stops at the last included turn. A backlog no longer builds
  a prompt that a CLI rejects.
- **Added: two skill write gates.** A new skill or `references/` file that
  restates a stored lesson is refused
  (`THREADKEEPER_SKILL_LESSON_OVERLAP_THRESHOLD`, override with
  `new_despite=<lesson-slug>`). A new `references/` file needs a pointer in
  SKILL.md; a patch that only adds such pointers needs no evidence and does
  not count toward the patch cap.

## v0.29.0 — 2026-11-13

- **Added: verified guards for repeatedly broken rules.** Owners can review
  a precise rule, prove allowed and denied cases, and enable it for this
  server’s operations. One-call exceptions, clear stale-state reporting and
  versioned rollback help owners keep control. Proposals do not change client
  settings, and native CLI tools are explicitly outside this protection.

## v0.28.0 — 2026-11-13

- **Added: find short memories by their subject.** Notes and dialog turns can
  use bounded context in both lexical and semantic search, while results keep
  their original wording. Existing stores use the resumable index migration,
  with validation before activation and an atomic rollback.
- **Fixed: apply recall restrictions before ranking.** Project access, erased
  or invalidated records, dialog expiry and provider restrictions cannot be
  bypassed by a contextual search or its dialog fallback.

## v0.27.3 — 2026-11-13

- **Fixed: skill authors no longer see false missing-file warnings.** An
  explicit instruction to create a file in the skill being authored is treated
  as an output. Missing inputs and unclear references are still reported.

## v0.27.2 — 2026-11-13

- **Fixed: recorded ideas no longer start work automatically.** Evolve now
  requires the `roadmap` label and author trust before starting an issue.
  People can still select one issue explicitly, and skip labels remain in force.
  Status shows issues waiting for approval and untrusted authors separately.

## v0.27.1 — 2026-11-13

- **Fixed: task status shows the recorded role.** Running work, useful
  completions, and failure notifications now use the task's saved role.
  Custom roles stay visible, and older tasks without a role still use
  best-effort prompt matching.

## v0.27.0 — 2026-11-12

- **Added: skill use counted from every CLI.** Codex, Gemini/Antigravity and
  Copilot sessions now count when a tool reads a skill's `SKILL.md` or the
  user types `$name`. Sessions spawned by thread-keeper and bulk reads of
  more than 10 skills do not count. A one-time backfill counts existing
  history. Every use is one row in a new ledger, so rereading a transcript
  never double-counts.
- **Added: quality gates for every skill write.** Learning-loop writers and
  session agents pass the same checks: a fixed template (Use when, Not for,
  Steps, Check, one-line Why), no `[[wikilinks]]`, no incident history (IDs,
  dates, incident counts, version stories, user quotes, personal paths), no
  project examples in a shared skill, no near-duplicate of an installed skill
  by meaning, creation only after the task repeats across sessions, and
  patches only with evidence. Loop writers are refused; session agents get
  warnings for history noise and can keep a deliberate template exception
  with `force=True`. `THREADKEEPER_SKILL_QUALITY_GATES=0` turns this off.
- **Changed: session-agent skill writes are proposals.** Like background
  writes, they wait in the proposal queue until `memory_proposal_decide`
  accepts them (`THREADKEEPER_SESSION_SKILL_WRITES=direct` restores direct
  writes). An accepted proposal now keeps its proposer's origin, so a
  background reviewer's skill stays curatable and its gates still apply.
- **Changed: learning-loop writers see the whole skill catalog** (name and
  description of every local and plugin skill) and share one set of rules:
  patch only the same task and trigger, patch only on evidence, create only
  on repetition, generalize first, skip what the model already knows.
- **Added: helpful and harmful counts per skill.** A use the user corrects in
  the next turns counts as harmful. `skill_list`, `skill_validate` and the
  Curator inventory show both counts. The aging pass retires a used skill
  when corrections outnumber clean uses, and keeps the primary skills root
  under `THREADKEEPER_SKILL_ACTIVE_CAP` (100).
- **Added: staleness and quality findings in `skill_validate`**: missing
  paths, unknown thread-keeper tools, missing commands, version pins,
  history noise, wikilinks, split candidates, project examples, and
  duplicates by meaning.
- **Added: canary audit for the candidate reviewer.** Every Nth pass carries
  known-bad candidates; a reviewer that proposes them twice in a row pauses.
- **Added: optional value check for new skills.** With
  `THREADKEEPER_SKILL_VALUE_CHECK=1` and Caliper configured, Curator removes a
  new learning-loop skill that makes no measurable difference.
- **Fixed: Curator reviews keep their required tools after a cold start.**
  Background reviews can read their assigned lessons and save their reports.
  The host prepares the complete tool catalog before starting its loops, and
  each Curator phase has the tools it needs within the parent's restrictions.
- **Fixed: incomplete Curator audits stay incomplete.** A report must end
  with its completion marker on a separate final line. Mentioning the marker
  in an unfinished report cannot complete a batch or release it for application.
  Batches also account for source/support files and full lesson bodies,
  including promotion-cluster references, so short checklist entries cannot
  hide an oversized review assignment.
- **Added: evidence for Curator skill repairs and removals.** With Caliper
  configured, the verifier builds cases from why the skill was created or
  added. If that reason is unknown, the verifier infers a use case from the
  skill. It tests at least five cases, including three mutually exclusive
  alternatives, with and without the skill. Missing or mixed results do not
  authorize a change.
- **Added: user usefulness scores and a log for rule-only skill retirements.**
  Curator explains each score. When a low-value standalone skill is retired,
  its rule remains in a lesson and its score, reason, and recovery reference
  are recorded.

## v0.26.1 — 2026-11-08

- **Fixed: bounded Curator resource integrity checks (#437).** Large skill
  assets no longer load in full when background audits compare installed
  copies. Hashing reuses one 64 KiB buffer and keeps existing digests. Failed
  reads and observed file changes report incomplete integrity instead of
  claiming that copies match. Failure findings exclude private paths and
  resource contents.

## v0.26.0 — 2026-11-07

- **Added: portable Agent Plugins installation (#404).** People using a
  compatible host can load ThreadKeeper's memory server and starter skill
  together from one release bundle. The bundle and existing installer share
  server metadata and lifecycle guidance. Releases include the bundle in
  Python packages and as a separate zip; CI checks published schemas,
  installer parity and clean package installation. Existing setup adapters,
  hooks and learned-skill mirrors remain supported. See
  [installation choices](docs/INSTALLATION.md) for host requirements,
  upgrades and removal.

## v0.25.0 — 2026-11-06

- **Added: authenticated source-tracked skill updates (#403).** People who
  track upstream skills can choose a trusted publisher before updates reach
  their installed skill folders. Updates retain an immutable GitHub commit
  and a whole-directory digest. Detached OMS signatures must cover the full
  skill and match the locally configured signer. Unsigned sources need an
  explicit policy; older source records pause until that choice is made.
  Refused updates leave installed copies unchanged, and successful updates
  retain backups, local-edit protection, and all-root mirroring. Status records
  verification outcomes without private paths or credentials. Signed sources
  require the optional `skill-signing` extra; see
  [source trust and recovery](docs/SKILL_SOURCES.md).

## v0.24.0 — 2026-11-06

- **Added: lesson integrity evidence in Curator audits (#396).** Operators
  can see which lesson revision was reviewed and whether it changed during
  the pass. Versioned manifests record hashes, safe provenance, usage times,
  links, and duplicate candidates without copying lesson text or source paths.
  Frozen batches and final reports verify the same saved evidence. Earlier
  skill-only manifests keep their existing behavior; unknown versions report
  a clear error.

## v0.23.0 — 2026-11-05

- **Added: hidden managed-skill fixtures (#381).** Maintainers can keep test
  seeds and probes without showing them as normal guidance or counting them
  in production usage and Curator health totals. Listing, validation, and test
  telemetry support explicit fixture inclusion. Legacy entries require a
  reviewed migration preview and matching file hash; names never classify
  guidance automatically. Mirrors, semantic bundles, and trash/restore retain
  the classification.

- **Fixed: a test or eval run can no longer leave a live daemon host
  behind.** A thread-keeper process whose database lives under the system
  temp directory or `/tmp` no longer spawns a detached host. Such a host
  dropped the daemon gates, read `~/.threadkeeper/.env`, and ran every
  background loop against the throwaway database. One ran for four days,
  taking roadmap issues in parallel with the real host and spending model
  budget on reviews.

- **Added: safe cleanup for finished task checkouts (#431).** Task retention
  can reclaim clean, expired checkouts and their owned temporary branches once
  their commits are saved elsewhere. Preview reports size and reasons for
  keeping work. Active tasks, changed files, unpublished commits, and uncertain
  ownership stay protected. Cleanup can resume after history pruning or a
  partial failure, with separate results for checkouts and branches.

- **Added: factual freshness checks for protected lessons (#372).** Curator can
  record whether an exact claim is verified, contradicted, or unsubstantiated
  against an official source without editing the lesson. Lesson reads and
  task-time lists warn when a claim needs attention. Repeated audits update one
  record, and changed lesson or observed source revisions require a recheck.
  Existing content protection and approval rules still apply.

- **Added: Curator workers receive small, verified audit slices (#413).** The
  parent keeps the full pass audit for coordination and provenance, while each
  worker receives only its assigned skills and the related checks. Lesson-only
  batches receive an explicit no-skills document. Retries reuse the saved
  slice and stop when its contents or binding no longer match.

- **Added: search results link to the exact memory evidence (#405).** Search tools
  keep their current text and also return structured hits with private,
  short-lived links to notes, thread excerpts, and bounded dialog windows.
  Linked reads recheck access, invalidation, erasure, and retention without
  changing stored memory. Hosts that ignore links keep the existing text.

- **Added: connected trace views for supported MCP hosts (#386).** A valid
  host trace now remains connected to the MCP request, spawned work, retries,
  and child operations. Invalid or unsupported trace parents start a local trace
  without interrupting the user's request. Optional trace state is tightly
  checked, carries only a small safe baggage set, and stays out of user content.

- **Fixed: Curator audits cannot make lessons look recently consulted (#402).**
  Only live evaluator and verifier tasks with a server-issued Curator launch
  record read lessons without changing usage counts or access timestamps.
  Ordinary task reads still count, even with a maintenance origin label.
  Repeated audits, multiple batches, and retries preserve the consultation
  history used to rank stale lessons.

- **Added: learned changes to host settings need consent and rollback (#390).**
  Background writers cannot save unconditional host proxy resets or similar
  changes to credentials, global settings, startup services, permissions, or
  packages. Existing unsafe advice shows an owner-review warning; protected
  records stay unchanged until the owner repairs them. Lesson and skill writes,
  Curator review, retrieval, and external skill-edit monitoring use the same
  check. Review telemetry stores only categories and content fingerprints.

- **Added: explicit spawned-child memory capabilities (#385).** Public children
  default to read-only access. Proposal mode queues supported memory changes for
  foreground review; only private Curator/Evolve launchers grant direct writes.
  Tool and storage checks reject spoofed origins and missing grants. Generated
  memory keeps observed authority, and SQL/FTS/vector candidate selection is
  capped to the launch namespace. Existing memory scopes are preserved.

- **Fixed: Evolve autoland changes only automation-owned pull requests (#400).**
  The sweep now requires a same-repository generated branch or an explicit
  ownership marker before it can repair, update, ready, or merge a pull
  request. Manual and fork pull requests remain read-only.

- **Added: official MCP conformance release gates (#379).** CI now runs pinned
  `2025-11-25` and `2026-07-28` requirement sets through a loopback-only
  Streamable HTTP view of the production MCP registry. Version-specific,
  justified expected-failure baselines fail on both regressions and stale
  entries; focused real-stdio compatibility tests remain in place.

- **Tested: the installed Claude Code task gate (#399).** Contract tests pin
  the generated matcher and managed script, replay current `Agent` and legacy
  `Task` payloads, and cover blocking, advisory, disabled, exempt, and unrelated
  tool behavior. Removed the `Workflow` branch and matcher entry because its
  script/name input does not match the prompt-based guard; architecture docs
  name the tested payload fields and unsupported hosts.

- **Added: versioned semantic memory bundles (#395).** `tk-semantic-bundle`
  exports inspectable, deterministic JSONL records with hashes, source
  namespaces, provenance, authority, temporal, and deletion metadata. Its
  default export excludes raw dialog, task logs, and personal memory; import
  validates before a dry-run conflict report or explicit apply.

- **Fixed: managed skill writes now verify every mirror before success (#388).**
  Each mirror uses a staged tree replacement followed by a complete relative
  file-set and SHA-256 check. Failures retry three times and return redacted,
  per-consumer diagnostics instead of a false success; canonical copies and
  trash artifacts remain recoverable through `skill_manage(action='reconcile')`.

- **Added: source-missing skill reconciliation (#373).** Validation now marks
  registry records without a readable source unavailable and non-compatible,
  preserves their lifecycle for a later source restore, and gives Curator a
  snapshotted, verifier-only cleanup path for confirmed registry-only orphans.

- **Added: Curator skill audits detect missing inline resources and repeated
  prose (#382).** Markdown links and conservative path-like inline-code spans
  now report missing local resources without treating URLs, absolute paths,
  shell fragments, headings, frontmatter, or fenced examples as files. The
  audit also reports normalized paragraphs of at least 160 characters that
  occur three or more times within one skill.

- **Fixed: the Evolve applier finishes one pull request before it starts the
  next task.** While any applier PR is open, no new roadmap issue, Curator
  report, or evolve suggestion starts. The applier works on the oldest open PR
  until it lands: a red PR is first updated onto the newest base, and if it
  stays red a fix child reads the failing logs and pushes a fix to the same
  branch; a green draft is marked ready. After three repair or fix children a
  PR waits for a human, and a full stall is reported as a failure. Before
  this, PRs with a red check waited forever while new tasks kept opening more
  of them.

- **Fixed: notification causes remain available when macOS hides previews.**
  The menu-bar app keeps a bounded local history with selectable details and
  imports its own retained delivered notifications. `--notification-history`
  reads that history as JSON without starting status polling. The daemon saves
  sanitized notification payloads with their source before dispatch, so an
  error can be traced independently of a banner or the selected log channel.

- **Fixed: independent MCP clients no longer collide on reused request IDs.**
  Modern write replay keys are scoped to each stdio connection and preserve
  numeric/string ID types. Identical client software metadata no longer causes
  a new agent's write to be rejected or replay an unrelated earlier result.
  Same-connection replay checks and caller-bound continuation checks remain.

- **Fixed: model routing stays within its prepared inputs.** Claude router
  children can discover and call their writer without shell or skill research.
  Captured headless Claude launches stream progress to the task log rather
  than staying silent until the final result.
  Dated successful router executions now resolve older model-access failures
  in the decision input without treating access as proof of task quality.
  Failed attempts retain parsed quota/error text. Running passes reconcile
  every 30 seconds so fallback dispatch does not wait for the hourly due check.

- **Added: model routing fetches official prices automatically.** OpenAI API
  and Codex credit rates, Anthropic rates and alias rules, Copilot rates, and
  Antigravity quota terms refresh with a 24-hour cache. Decisions receive
  source URLs, fetch times, explicit stale/unavailable status, input/output
  token coverage and reported model IDs. Cost comparisons distinguish API
  prices, credits and subscription quotas; effort uses observed consumption
  and task quality rather than an invented fixed surcharge.

- **Changed: model routing compares previous task results, cost and efficiency.**
  Every pass reassesses models and effort per role. The digest now includes
  saved final answers with task context, failed and alternative-model runs,
  recorded costs and missing-data coverage. A clean process exit or an
  existing assignment no longer stands in for task quality.
  Router children receive a dedicated profile exposing their route-write
  tool; a missing parent permission prevents a doomed child launch.

## v0.22.0 — 2026-10-24

- **Added: privacy-safe offline action/outcome evaluation (#380).** Bounded
  recovery records retain normalized action names, opaque references, coarse
  outcomes, stable error fingerprints, authority/provenance, expiry, and
  ordered recovery links, never raw arguments, tool output, transcript text,
  paths, or secrets. The memory-quality report compares recovery usefulness,
  privacy leakage, storage, and false causal links against dialogue-only
  evidence. Live ingestion remains disabled; targeted forgetting removes
  source/objective records and invalidates derived lessons.

## v0.21.0 — 2026-10-23

- **Added: the brief shows which lessons this session consulted (#332).**
  A `consulted_lessons` section lists each lesson listed or read since the
  session started, with its view and use counts and the last full recall.

- **Added: a worktree safety warning when other sessions are live (#335).**
  With live peers, the brief's `worktree_safety` section tells the agent to
  confirm it has its own git worktree before staging, committing or pushing.

- **Durable preference-drift evaluation pilot (#339).** Added a fixed,
  anonymized replay corpus and a read-only report for durable change,
  task-local exception, high-impact ambiguity, and poisoning. The report
  includes supersession precision/recall, false durable-flip and clarification
  rates, poisoning containment, cited evidence IDs, and counterfactuals. It
  does not alter the production supersession policy.

- **Added: every session sees all lesson titles.** Each lesson write refreshes
  `~/.threadkeeper/lesson-index.md`, a sorted list of lesson titles, and the
  managed instructions import it, so Claude Code loads it with `CLAUDE.md`.
  Before, lessons reached a session only when the agent called `lesson_list`
  itself. On 160 real user prompts, an agent that saw only the index opened
  65-70% of the lessons judges marked relevant, and 51-59% of its picks were
  relevant. Injecting the lessons closest to each prompt by embedding reached
  25% recall at 12% precision, so prompt-time injection was not added.
  `thread-keeper-setup` writes the index on install.

- **Fixed: the session brief reaches the model again.** Claude Code replaces
  hook output over 10 000 characters with a 2 KB preview and a file path. The
  lean brief had grown past that, so new sessions saw only the first part of
  the core rules. `tk-brief.sh` now caps the injection at 9 000 characters,
  cut at a line break, with a pointer to `brief()` for the rest.

- **Fixed: Curator child authority is no longer ambient process state (#366).**
  Pass and snapshot values are attached only to a private, task-bound Curator
  launch. Ordinary spawns strip inherited values, report/research writes verify
  their task, child, pass, batch, role, and origin, and watchdog retries restore
  only recorded Curator launch data.

## v0.20.0 — 2026-10-22

- **Fixed: the lesson instructions only name tools agents can call.** The
  memory-admin profile now includes `lesson_neighbors` and `lesson_patch`, and
  Codex auto-approves the read-only `lesson_neighbors`.

- **Fixed: skill aging no longer archives skills people still use.** A skill
  now has to stay stale for a while before it is archived (`stale_since`),
  renewed use brings a stale skill back, `/name` slash commands of known
  skills and foreground views count as activity, re-creating or restoring an
  archived skill starts a fresh lifecycle, aging only runs in destructive
  passes, and the root sync backs up a leftover copy before removing it.

- **Fixed: lesson gates hold up at store scale.** Encoding the whole store in
  one request always hit the embedding host's 3-second timeout, so the semantic
  gate and `lesson_list(query)` silently fell back. Lesson vectors now persist
  in `lesson_vectors`, missing ones are encoded in chunks within a time budget,
  and progress survives a timeout. Also: a same-slug rewrite is never merged
  into a different lesson, the verifier writes verified umbrellas without the
  gate, dedup never edits pinned or validated lessons, a loop child cannot skip
  the gates with a foreground `source`, `new_despite` takes several neighbours,
  a loop rewrite of a human lesson keeps its source so the backfill leaves it
  protected, and lexical ranking works in any script and favours lessons that
  cover the query.

- **Fixed: the Curator verifier is scoped and works on every CLI.** Review
  found that the verify phase never reached a Codex child's MCP server, that a
  long pass aged its report authorizations out of a 200-event window, that a
  research-failed batch could still reach the verifier, that the verifier could
  touch any non-pinned entry, and that the evaluator could still edit protected
  or pinned skills. The phase and a new batch env are forwarded to child MCP
  servers; authorization lookups are exact; each batch records its evaluation
  mode; the verifier may only change names its proposals mention; skill writes
  get the same curator limits as lessons; the Evolve report applier can no
  longer remove anything; promotion clusters never count pinned lessons;
  curator identity reaches children under one lock; and verifier reports age
  out with their pass.

- **Fixed: long lesson slugs lost their origin.** `iter_lessons` parsed only
  the first 200 characters of a BEGIN marker, so a lesson with a very long slug
  read as having no origin and was wrongly treated as protected.

- **Changed: lesson-only Curator batches skip web research.** The researcher
  only covers fixed, skill-related public topics, yet every batch launched
  one. Batches without skills now go straight to the evaluator.

- **Fixed: junk skills no longer spread or come back.** The root sync mirrored
  a primary skill without validating it, and re-imported a deleted or archived
  skill from any older copy left in another CLI root. It now validates before
  mirroring, removes stale leftovers of a removed skill (a copy written after
  the removal still counts as a new install), and a regression test pins every
  skill root used in tests inside the test home. Learning-loop writes may no
  longer grow a SKILL.md past 20 000 characters; detail goes to `references/`.

- **Fixed: unused loop-created skills now age out.** `curator_run` was never
  called and only looked at one early origin, so no skill ever went stale.
  Every new Curator pass now runs it for every learning-loop origin, counts
  only use (not views or maintenance patches) as activity, and removes an
  archived skill's mirrors so a sync cannot bring it back.

- **Added: `lesson_list(query=...)` ranks lessons by relevance.** A session
  used to see only the newest lessons (20 by default), so almost the whole
  store was invisible whatever the task. With a query the listing is ranked
  semantically (token overlap without embeddings) and shows each lesson's
  summary; the managed instructions now pass the opening request.

- **Changed: agents, not people, settle Curator decisions.** Nothing is routed
  to `HUMAN_REVIEW` any more. The evaluator applies only in-place edits to
  unprotected entries and lists every removal, consolidation, merge, split,
  promotion and protected-entry change in a `VERIFY_PROPOSALS` block. A new
  verifier phase re-reads the evidence, tries to refute each proposal, and
  applies the survivors inside the pass snapshot, writing a provenanced
  `VERIFY-*` report. Server-side, the evaluator can no longer remove anything
  or change a protected entry, and only the verifier may change foreground or
  legacy entries; pinned entries stay keep-only and are marked `[PINNED]`.
  Insufficient evidence is now `DEFER` for a later pass.
  Because every delete is now verified, the per-pass delete cap
  (`THREADKEEPER_CURATOR_MAX_DESTRUCTIVE_PER_PASS`) defaults to 30 instead of 10.

- **Fixed: maintenance reads no longer count as usage.** `skill_list` bumped
  `view_count` and revived stale state on every row at each call, and curator
  children reading lessons supplied most lesson "uses". Listing skills is now
  telemetry-free and only foreground lesson reads are counted, so staleness and
  retention scores reflect real consultation.

- **Fixed: every lesson write passes the duplicate gates.** Foreground
  `lesson_append` calls skipped the slug and semantic gates, and the lexical
  contradiction check matched most lessons and switched the gates off for loop
  writers too. Now all writers are gated; a foreground author overrides a
  refusal only with `new_despite=<neighbour-slug>`, a debunk of a near-duplicate
  must patch that lesson, refusals are logged as `lesson_refused`, and the
  write-only `lesson_reconciliation` events are no longer emitted. Lesson
  vectors are cached per process. Replacements keep the creator's origin, and
  each new Curator pass backfills legacy or mislabeled origin markers.

- **Fixed: project namespaces reach databases already at schema v5, and
  legacy memory stays recallable.** Namespaces were added under the existing
  v5 schema, so a database that was already at v5 skipped their migration and
  every scoped query failed on the missing `project_id` column. Such databases
  now get the columns and a one-time backfill on their next start. Legacy rows
  without reliable provenance become `global` instead of `unresolved`, so a
  user's rules, threads and history stay in every brief; new memory is scoped.

- **Fixed: the daemon host no longer inherits a child's identity.** When a
  curator or model-router child's MCP server happened to spawn the host, the
  host kept that child's pass id, egress consumer and conversation id. The
  curator then restored the stale pass id after every batch, so later children
  of every loop inherited it, and all host-spawned children named the dead
  child as their parent. The host now drops per-child identity variables and
  gets its own conversation id on every spawn.

- **Added: model router for `auto` roles.** A new weekly loop reviews spawn
  telemetry for every role whose CLI is set to `auto` and picks its CLI, model
  and effort, with a reason per decision. The router runs on Claude Opus at
  `max` effort and reruns on `gpt-6.1-sol` at `xhigh` when that run fails.
  New tools: `model_route_write`, `model_router_run`, `model_router_status`.
  **Behaviour change:** roles already set to `SPAWN__LOOP__<ROLE>=auto` are
  routed once the router records a decision (the first pass runs soon after
  upgrade). Set `THREADKEEPER_MODEL_ROUTER_INTERVAL_S=0` to keep the old
  meaning (follow the active CLI).

- **Fixed: tables added after schema v5 now reach existing databases.**
  Durable Curator passes, staged embedding upgrades, and memory authority added
  tables to the baseline schema without a version bump. Databases already at v5
  never received them, so the host's initial transcript ingest crashed on every
  start with `no such table: memory_authority`. Every bootstrap now replays the
  idempotent baseline schema, and a test keeps every baseline statement
  `CREATE ... IF NOT EXISTS`.

- **Fixed: an interrupted conflict repair with unstaged edits no longer
  blocks Evolve apply.** When a conflict-repair child was killed after staging
  a resolution and then editing the same file again, merge recovery used
  `git merge --abort`, which refuses to drop those edits. Every scheduled pass
  then stopped with `open_pr_merge_abort_failed`. Recovery now resets the
  orphaned merge to `HEAD` after archiving the full tracked diff, which
  already includes those edits.

- **Added: durable MCP Tasks handles for headless spawned work (#370).**
  Clients that advertise `io.modelcontextprotocol/tasks` receive an opaque,
  authorization-bound handle for eligible `spawn(visible=False)` calls and can
  poll `tasks/get` or cooperatively request cancellation with `tasks/cancel`.
  Existing clients retain the synchronous spawn response.

- **Transient Evolve-applier retries no longer consume an apply interval
  (#365).** A child launch or a completed empty check advances the cursor;
  no-child provisioning, GitHub, claim/race, lock, and spawn-refusal outcomes
  preserve it, emit edge-triggered telemetry, and retry on a bounded short
  cadence. Apply status now reports the latest attempt, latest successful
  dispatch, and a pending retry time.

- **Opt-in SQLCipher storage profile (#360).** `threadkeeper[encrypted]` adds
  an OS-secret-store-backed encrypted database mode without changing the
  default SQLite installation. `tk-storage` initializes, validates, rekeys,
  recovers interrupted rekeys, and migrates stores; profile-aware backup and
  restore keep encrypted snapshots encrypted.

- **MCP lifecycle instructions (#354).** Server initialization now publishes
  concise, static guidance for loading brief/context, maintaining thread
  lifecycle, choosing read-only resources, and confirming destructive
  maintenance. Setup-managed instruction files render the same lifecycle
  fragments, while hooks and managed files remain compatibility reinforcement
  for clients that do not surface server instructions.

- **Role-scoped MCP tool profiles and deferred discovery (#353).** Servers
  apply `core`, `coordination`, `memory-admin`, `learning-loops`, or `full`
  before advertising tools. Exact include/exclude overrides fail closed, child
  profiles cannot widen their parent surface, and `capability_search` supplies
  bounded read-only metadata for hidden tool families. New setup registrations
  start at `core`; existing unconfigured registrations retain `full`.

- **Project namespaces and default-deny cross-project recall (#359).** Memory
  now carries an explicit project/global/shared scope and a path-free Git
  namespace. Briefs, retrieval, resources, and learning inputs stay within the
  current project unless global/shared memory is explicit; cross-project search
  is opt-in, provenance-marked, and audited. Ambiguous legacy rows are
  quarantined from automatic recall with per-table migration accounting.

## v0.19.1 — 2026-10-14

### Fixed

- **Evolve research launch failures no longer consume the review interval
  (#356).** The shared launcher finalizer advances the review cursor and phase
  only after a parsed task launch. Returned or raised research/audit failures
  preserve both, retry on the transient cadence, and collapse repeated review
  telemetry. A research handoff authorized before a failed launch is terminally
  marked and cannot be consumed by a later audit.

- **Added: privacy-bounded Curator web research (#355).** Curator evaluators
  retain their local audit coverage but have no web tools. External lookup is
  disabled by default; explicit operator consent starts a separate Claude-only
  researcher with fixed public compatibility queries, no local memory or
  repository reads, and one parent-authorized handoff writer. Foreground,
  private, and unclassified entries use the offline `HUMAN_REVIEW` path.

- **Added: bounded durable workflow artifacts (#349).** Terminal Curator
  passes and consumed Evolve research handoffs follow configurable age/count
  retention. Expired frozen bodies compact to a hash and bounded summary before
  owned reports, manifests, snapshots, and handoff files are safely removed.

- **Changed: the Evolve applier lands your green PRs.** Before, only the
  conflict-repair child merged, and the sweep only acted on conflicted (`DIRTY`)
  PRs. With strict branch protection every merge leaves the other open PRs
  `BEHIND`, so applier PRs without conflicts, or whose post-repair merge was
  refused, were never updated or merged and waited for a human click. The
  parent now runs a landing sweep on each pass and every 15 minutes between
  passes. It squash-merges the oldest non-draft PR authored by the account
  `gh` acts as that GitHub reports `CLEAN` (pinned to the head SHA it saw
  green), and asks GitHub to update the oldest `BEHIND` one. PRs from any other
  account are never touched. Repair children now push and stop; the sweep
  merges them once green. Red or blocked PRs still wait for a human, and so do
  drafts. `THREADKEEPER_EVOLVE_AUTOLAND=0` restores human-only merging, and
  `evolve_apply_status()` lists each of your PRs with its next action.

- **Fixed: Evolve children branch from the fetched base tip, not the
  provisioning pin.** Since the managed-clone pin landed (#132), applier,
  conflict-repair, and reviewer children cut every feature branch from
  `THREADKEEPER_EVOLVE_REPO_COMMIT`, a commit no release ever bumped. Each
  applier PR was therefore implemented against months-old code and born
  conflicted with `main` (stale version bumps in `pyproject.toml`,
  `server.json`, the Dockerfile, and CHANGELOG). Children now branch and rebase
  from the freshly fetched `origin/<EVOLVE_REPO_BRANCH>` tip and re-sync the
  managed venv to that branch's dependencies; the pin still gates provisioning
  and the parked checkout.

- **Fixed: advertised read-only MCP tools and memory resources are now
  observationally pure (#348).** Read surfaces run against SQLite query-only
  connections and never create sessions, presence/cursor rows, daemon work, or
  lifecycle/RSS updates. Cached task and agent status now state their freshness;
  explicit write actions (`tasks_refresh`, `agent_status_refresh`, and
  `shadow_review_snapshot`) perform reconciliation or snapshot writing.

- **Memory-evaluation outcome replay (#347).** `scripts/memory_eval` now
  reports evidence recall and deterministic final-answer correctness as separate
  scores, while keeping abstention first-class. Corpus v2 covers dynamic state,
  workflow recall, premise awareness, and implicit composed requests. `--matrix
  --strict` compares FTS/hybrid retrieval across baseline, retained, and curated
  fixture states plus every personal-memory egress policy, recording quality,
  tokens, latency, and safety violations. Public synthetic fixtures stay
  CI-safe; `--private-holdout` emits aggregate-only reports for external
  encrypted/private holdouts.

- **Added: privacy-safe OpenTelemetry workflow tracing (#346).** The
  default-off, bounded OTLP/HTTP exporter links parent MCP launches, spawned
  agents, child MCP operations, watchdog continuations, and terminal task
  outcomes using private environment/task-row context. Its typed allowlist
  exports only operational metadata; prompts, tool payloads/results, memory
  content, quotes, credentials, and paths are excluded by construction.

- **Added: live, privately cacheable memory resources (#345).** The four
  `memory://` resources now advertise private 30-second cache metadata,
  priority, `lastModified`, and rendered size. Capability-aware hosts can
  subscribe to individual URIs and receive coalesced, post-commit invalidation
  notifications containing only the URI and freshness metadata; non-subscribing
  hosts retain pull-only reads. The durable event-log map keeps thread, signal,
  task, learning-loop, and static-memory updates scoped to their affected
  resources, while rolled-back writes cannot notify.

- **Added dual-era MCP conformance and replay-safe modern writes (#344).**
  The server accepts the `2025-11-25` initialize handshake and the
  `2026-07-28` request envelope. Modern discovery catalogs use public cache
  hints; sealed continuation state is caller-bound and expires after five
  minutes; a caller-bound replay ledger returns the first terminal result for
  a repeated modern mutation rather than committing it twice.

- **Documented the draft MCP standards watchlist (#341).** The architecture
  maps audit records, capability trust, authorization denials, asynchronous
  approvals, citations, and AI-invocation context to existing local concepts
  without implementing their proposal wire formats. Each release review checks
  the authoritative tracker links; an accepted or final proposal requires its
  own compatibility-review issue before implementation.

## v0.19.0 — 2026-10-01

- **Added: immutable memory authority and Write–Execute–Forget lifecycle
  controls (#338).** Durable dialog, dialectic, lesson, and skill artifacts
  now retain write-time authority plus principal/channel provenance; declared
  derivations preserve their lowest root. The observable consequential-action
  gate requires independent trusted corroboration or explicit confirmation for
  observed memory. Selective forget traverses the derivation graph and
  invalidates descendants so they no longer retrieve or authorize actions.

- **Added: cohesive lesson-to-skill promotion candidates (#340).** Curator
  ignores generic title words, filters high document-frequency terms, requires
  a shared body mechanism, and reports emitted and rejection-reason counts so
  only concrete lesson clusters reach human or Curator review.

## v0.18.4 — 2026-09-30

- **Added: canonical skills over the stable MCP Skills extension (#336).**
  MCP 2026-07-28 discovery now declares `io.modelcontextprotocol/skills` and
  serves deterministic `skills/list` / `skills/get` manifests with
  origin-qualified `skill://thread-keeper/...` file resources, raw-byte sizes,
  and SHA-256 digests. Reads reject traversal, undeclared files, and oversized
  content; they remain delivery only, never activation or approval. Existing
  per-CLI skill mirrors remain the fallback for non-supporting hosts.

## v0.18.3 — 2026-09-28

- **Fixed: a slim child no longer falls back to the full MCP config.** When
  its slim MCP file could not be written, a Claude child quietly ran with
  every MCP server the user configured. `spawn()` now refuses with
  `ERR slim_mcp_config_failed`. The test for this path had been a permanent
  skip placeholder and is now a real check.

## v0.18.2 — 2026-09-28

- **Fixed: Codex children no longer load the user's whole Codex setup.**
  Every autonomous Codex child started all MCP servers, plugins and hooks from
  `~/.codex/config.toml`: computer use, browser, Drive, Trello, Sentry, Meta
  Ads and more. The Evolve web researcher, which reads untrusted pages, used a
  computer-use JS REPL. Children now run with `codex exec --ignore-user-config`.
  Only the provider/account and default-model keys and the thread-keeper
  entry are carried over; an older codex build disables the other servers
  instead.
- **Fixed: Codex children only see their granted tools.** Per-run
  pre-approvals did not remove the tools the user had approved for
  interactive Codex use, so the web researcher could call `dialog_search` and
  `search` over private memory. `mcp_servers.thread-keeper.enabled_tools` now
  exposes exactly the allowlist, as `--allowedTools` does for Claude.
- **Fixed: the Evolve reviewer can file issues from Codex again.** A
  privileged child's MCP server saw the gh safety wrapper first on PATH but
  not the wrapper's variables, so `gh` resolved to the wrapper, which re-ran
  itself until the dedup check timed out and the reviewer aborted. The
  variables are forwarded now, and the wrapper never resolves a thread-keeper
  wrapper as the real `gh`.
- **Fixed: an explicit model picks its CLI.** `spawn(model="opus")` in a
  Codex-routed setup launched Codex with a Claude model, which the provider
  rejects at once. A Claude model now runs on Claude and a GPT model on
  Codex; an explicit `cli` that does not match returns
  `ERR model_cli_mismatch`.
- **Fixed: children no longer inherit the host role or the user session
  protocol.** `THREADKEEPER_ROLE=host` is dropped from child environments.
  The child preamble tells background children to skip brief, context,
  thread open/close and session_end, and the brief, thread-nudge and
  session-end hooks exit early when `THREADKEEPER_SPAWNED_CHILD=1`.

## v0.18.1 — 2026-09-27

- **Fixed: the startup catch-up reaches every CLI.** The full ingest shared
  one message budget across all adapters, and Claude Code's backlog always
  used it up, so older Antigravity conversations never reached
  `dialog_search` (live ingest only looks at recently modified files).
  `THREADKEEPER_INGEST_CAP` now bounds each adapter separately, and a manual
  `ingest(max_msgs=...)` applies the bound per CLI.

## v0.18.0 — 2026-09-27

- **Fixed: Codex children know who they are again.** Codex starts MCP servers
  with a scrubbed environment, so a Codex child's thread-keeper server never
  saw its forced cid, write origin, or Curator pass and acted as an ordinary
  session: every Curator report write was refused as unauthorized, and other
  Codex-routed loops wrote under the wrong identity. The Codex adapter now
  forwards the child identity variables by name through
  `mcp_servers.thread-keeper.env_vars`; the values stay off the command line.
- **Fixed: a quiet thread janitor no longer shows as stale.** Consecutive
  no-op passes still keep one `janitor_pass` row, but each quiet tick now
  refreshes its time, so agent status stops reporting an hourly janitor as
  stale three hours after its last close.

- **Docs: no more hand-maintained test or MCP tool totals (#278).** README
  and `docs/ARCHITECTURE.md` point to the suite and the live tool registry
  instead of exact numbers, a docs test rejects reintroduced totals, and the
  architecture tool table is checked against the registry (it now lists the
  sync tools and `evolve_prune_managed_venv`). Tests also start with
  `THREADKEEPER_ROLE=server`, so a suite run from a host-spawned child stays
  isolated.

- **Fixed: spawn no longer holds the SQLite writer while a child launches
  (#293).** The budget check and task reservation commit in one short
  transaction; git worktree setup, spool files and `Popen` run with no write
  lock, a failed launch deletes its reservation, and a second short
  transaction stamps the pid. Task refresh now scans transcripts before it
  writes. `run_write` also retries a lock hit while its connection is still
  being set up (the cause of the multi-process stress test flake).

- **Added: leaked-transaction guard for legacy `get_db()` connections
  (#293).** Each connection is tracked with the call site that opened it. The
  daemon host logs any connection that keeps a write transaction open for a
  minute or more, `run_write` names in-process holders when its deadline runs
  out, and `mp_health` shows the counts for the answering process.

- **Added: Antigravity CLI conversations reach `dialog_search` (#20).** The
  agy adapter now reads `~/.gemini/antigravity-cli/conversations/*.db`: user
  prompts and final model answers become `dialog_messages` rows with
  `source='antigravity'`, the workspace path feeds the ingest denylist, and a
  spawned agy child keeps its forced cid. The files are opened read-only
  without creating WAL sidecars, steps still generating wait for a later
  pass, and a live `-wal` counts toward the file's change signature.

- **Added: repeated lesson violations escalate to enforcement (#228).**
  `lesson_violation(slug, evidence)` records that an existing lesson's rule
  was broken again; shadow review and the candidate reviewer call it instead
  of writing a duplicate lesson. At three violations in 90 days (one per
  conversation per day) the lesson is memory-insufficient: `mp_dashboard`
  lists it and the Curator inventory marks it `[MEMORY-INSUFFICIENT]` with a
  HOOK_ESCALATION recommendation for a PreToolUse-style guard.

- **Added: read-side injection re-screening for loop-authored skills (#268).**
  The skill watcher re-screens loop-authored `SKILL.md` bodies with the
  existing injection markers whenever the file or the marker list changes,
  records a `skill_injection_flag` event (shown in `mp_dashboard`) instead of
  editing the file, and exempts foreground skills. It also always ends the
  write transaction its per-tick upsert opens.

- **Fixed: the candidate reviewer prompt is bounded (#24).** One reviewer
  child now receives at most `THREADKEEPER_CANDIDATE_REVIEW_BATCH_SIZE` (40)
  pending candidates, oldest first; the rest stay pending for the next pass.
  A reviewer that was off for a while no longer receives the whole 30-day
  backlog in one prompt. (Curator single-flight and bounded batches, and the
  stdin prompt spool that removed the argv limit, shipped earlier.)

- **Added: Korean, Bengali, and European Portuguese phrase patterns (#4).**
  Korean and Bengali cover all five families (contributed in #327). The
  Portuguese patterns, previously Brazilian-only, now also recognize the
  European "tu" forms and idioms (`tens de`, `não faças`, `em simultâneo`,
  `em suma`, `a título de exemplo`, `nestes casos`). The Korean parallel cue
  `같이` was dropped because it also means "as/like".

- **Changed: CI runs the test suite as three parallel `--forked` shards (#217).**
  `THREADKEEPER_TEST_SHARD=k/n` selects a deterministic share of the tests by
  test id, and CI runs three shard jobs per matrix cell instead of one serial
  job. Each test keeps its own process: an unforked `pytest-xdist` run
  (one long-lived interpreter per worker) took over two hours on CI and failed
  timing-sensitive tests. MCP SDK 2.x runs on every supported Python and 1.x
  on the current one, and per-Python `pytest (py3.x)` gate jobs keep the
  existing required status checks.

- **Added: MCP SDK 2.x support (#279).** ThreadKeeper now supports both MCP
  SDK 1.x and 2.x through a narrow internal `MCPServer`/`FastMCP` compatibility
  adapter. Fresh installs resolve the supported 2.x line; the documented range
  is `mcp>=1.10.0,<3`, so the temporary `<2` cap is gone. Tool/resource/prompt
  registration, annotations, output schemas, structured content, elicitation,
  and stdio transport retain their existing contracts. CI now runs the full
  suite against both SDK majors and includes a subprocess stdio smoke test.

- **Fixed: timed-out Curator children keep working for their batch.** When
  the one-hour watchdog continues a Curator child under a new task, the
  continuation now inherits the pass ID (and snapshot directory) its report
  and research writers require, and the pass manifest follows the new task
  instead of failing the batch and launching a duplicate child.

- **Added: Curator research/evaluation capability split (#289).** Each batch
  of a durable Curator pass first gets a read-only `curator_researcher` child
  with web tools and a single parent-authorized handoff writer
  (`curator_research_write`), then a web-free evaluator that receives the
  handoff as fenced, untrusted data. No Curator child holds both web tools and
  memory mutation tools. A researcher that keeps failing (three attempts) or
  leaves an invalid handoff falls back to a non-mutating evaluator that records
  `HUMAN_REVIEW`; the recovery snapshot is taken only before the first
  mutating evaluator. `THREADKEEPER_CURATOR_WEB_RESEARCH=0` skips research.

- **Durable Curator multi-batch completion.** Each Curator pass now persists
  its inventory fingerprint, the rendered text of every batch, dispatch/task
  state, final report provenance, and advisory apply state. An inventory is
  endorsed only after every batch succeeds with a matching complete report.
  A pass keeps reviewing its frozen batches when the live inventory changes,
  retries failed or timed-out batches (three launched attempts each) without
  re-running completed ones, and is abandoned when a batch exhausts its
  attempts or the pass outlives two Curator intervals. A spawn memory or spend
  budget refusal leaves the batch waiting for the next poll instead of
  dropping it (spend-cap refusals still alert).
  `CURATOR_MAX_CONCURRENT_BATCHES` bounds live fan-out (default 1), while
  spawn admission remains the global resource gate; active passes are polled
  every 60 seconds by default. Curator status and agent status expose
  expected, running, failed, complete, and unapplied batch counts. The
  advisory applier now consumes every complete report from an endorsed pass in
  batch order.

- **Fixed: child-log summaries are sanitized before status and notification
  delivery.** Credential-shaped values and private home-directory paths are
  redacted in successful-result and failed-child excerpts, while the owner-only
  `task_logs` diagnostic view continues to expose the original local log.

- **Fixed: public spawning can no longer self-authorize sandbox bypasses.**
  Caller-provided role and provenance metadata no longer grant
  `bypassPermissions`; privileged Evolve launches use a private server-owned
  capability, while the explicit operator override remains available.

- **Fixed: Evolve reviewer backlog pressure now excludes ordinary open issues
  without the `roadmap` label (#304).** The governor and applier prioritization
  share the same roadmap-label predicate, while locally applied roadmap issues
  remain excluded. Skip-labelled and untrusted-author roadmap issues still
  count because those gates only restrict autonomous pickup.

- **Authenticated Evolve claim comments.** The cross-host roadmap lock now
  reads GitHub REST comment author metadata and accepts a visible claim marker
  only from a trusted repository association or an explicitly configured
  automation login. Spoofed, malformed, and metadata-free markers remain
  visible but cannot block issue pickup or affect claim-race tie-breaking.

- **Fixed: background loop children no longer run in the host's inherited
  directory.** The daemon host keeps the working directory of whichever session
  started it, and loop children without a `cwd` ran there — inside an unrelated
  user project with write access, or, from a dirty Git checkout, every loop
  spawn failed with `spawn_dirty_worktree`. Background spawns (non-foreground
  `write_origin`, or any spawn from the daemon host) now start in the owner-only
  `<db dir>/workspace` directory, which never gets worktree isolation.
  Foreground spawns and explicit `cwd` callers are unchanged.

- **Fixed: Codex children can call every ThreadKeeper tool their loop grants.**
  `codex exec` runs with approval policy "never", so a write tool missing from
  the static `config.toml` approval list failed with "MCP tool call requires
  approval". Curator children on Codex could audit but never persist a report,
  merge verdict, or format suggestion. Codex spawns now pre-approve, for that
  invocation only, the same `mcp__thread-keeper__*` allowlist a Claude child
  receives through `--allowedTools`.

- **Fixed: spawn budget refusals no longer read as a lapsed subscription.**
  Loop-failure notifications and the menu-bar failure list named every budget
  refusal "subscription/credit budget exhausted". They now name the local cap
  that refused the child: the spawn memory budget
  (`THREADKEEPER_SPAWN_BUDGET_MB`, with the reserved and allowed MB), or the
  daily token or cost budget. Agent status labels the spend caps separately
  from the memory cap.

- **Fixed: auto-update installs into uv-created virtualenvs.** Such venvs ship
  without pip, so a git-mode update ended `install=failed` and suppressed the
  restart. When pip is missing, the install now runs through
  `uv pip install --python <interpreter>`.

- **Fixed: returned spawn admission failures no longer masquerade as child
  launches.** Internal callers now share a parsed launch-result contract, so
  Evolve retry state, roadmap claims, reviewer/probe telemetry, panels,
  pickups, automatic thread review, and tournaments only advance after a real
  task identifier is returned.

- **Fixed: Curator inventory collection now fails closed.** A lesson read or
  parse failure, skill-audit failure, or concept-query failure records a
  source-specific `curator_pass` error and blocks report authorization,
  snapshot creation, child dispatch, and inventory-fingerprint endorsement.
  Successfully read empty stores remain valid below-threshold inputs.

## v0.17.7 — 2026-09-17

- **Added: mechanically scoped Evolve research handoffs.** The web
  researcher no longer receives generic filesystem `Write`. Before it starts,
  the parent registers a short-lived digest target bound to that child's CID;
  the sole `evolve_research_handoff(...)` tool accepts one bounded submission
  and derives the destination itself. It records final content SHA-256 and
  pass telemetry, while audit consumes only fresh accepted handoffs whose file
  still matches that hash. Malformed, oversized, replayed, stale, failed, and
  tampered handoffs are refused or excluded rather than resembling successful
  research.

- **Fixed: reading agent status no longer kills or respawns child agents
  (#309).** `agent_status`, `tk-agent-status`, and `agent_memory_cleanup` now
  refresh task liveness and RSS in observation-only mode. Only the
  spawn-budget daemon stops a child that runs past the runtime cap and
  launches its continuation retry, so polling status can no longer end work
  or spend another spawn attempt.

## v0.17.6 — 2026-09-17

### Fixed

- **Spawned agents keep the ThreadKeeper MCP server on the configured install.**
  MCP launch settings now enable Python safe-path mode, and Codex spawns apply
  the same setting as a per-invocation MCP override. A managed or per-task
  checkout can no longer shadow the installed package and then trip the live-DB
  safety guard when an Evolve child records its completed PR handoff.

## v0.17.5 — 2026-09-13

### Added

- **Lesson contradiction reconciliation (#167).** A clear new absolute
  directive or concrete-practice debunk now scans older lessons for permissive
  guidance on the same topic. Each match emits a `lesson_reconciliation` event
  and is returned from `lesson_append` for patch, cross-link, or supersession
  review; conflicting lessons no longer take the normal semantic-dedup route.

### Fixed

- **Skill telemetry now records real visibility and gives the curator the
  trusted foreground-use split.** `skill_list` increments each returned
  skill's view counter, transcripted `Skill` invocations increment both raw
  and foreground use counters when appropriate, and the curator inventory now
  shows raw uses, foreground uses, views, and patches without treating its own
  automated inventory read as a consultation.

## v0.17.4 — 2026-09-11

### Fixed

- **Curator false-positive pruning now follows foreground consultation.**
  Background-review skills with no foreground use remain eligible for prune
  review after 14 days even when automatic maintenance has increased their
  patch count. The curator audit displays foreground uses separately from
  maintenance patches, and patch activity no longer keeps an unconsulted skill
  alive.

## v0.17.3 — 2026-09-09

- **Fixed: skill and lesson notifications name the materialized result.**
  Banners and logs show one readable artifact name instead of paths, event
  metadata, or generic agent reports. The menu-bar feed uses actual write
  events and respects the skill and lesson notification toggles separately.

## v0.17.2 — 2026-09-09

- **Fixed: orphaned untracked tests no longer stall every Evolve PR repair.**
  Managed refresh and the pre-spawn gate preserve a dead child’s non-ignored
  files outside the checkout before validation. Live writers, explicit
  checkouts, ignored runtime files, and backup failures retain their guards.

## v0.17.1 — 2026-09-09

### Fixed

- **Core event emission now fails loudly without session setup (#165).**
  `_emit()` raises when a mutating path skips `_ensure_session()`, and the
  spawn watchdog, format evolution, and passive skill-tier paths initialize
  their session before emitting telemetry.

## [Unreleased]

- **Dangling wikilink health check (#202).** `wikilink_health()` deterministically
  scans all materialized lesson and skill bodies for unresolved `[[slug]]`
  references and reports each source entry with its dead target. The read-only
  detector complements, rather than changes, consolidation-time link repair.

- **Lesson neighbor preflight (#190).** `lesson_neighbors(...)` ranks up to
  three semantic neighbors (with a lexical fallback) for a prospective lesson
  before it is written. Shadow-review and candidate-reviewer authors use the preview to
  patch/consolidate an incumbent or add a `[[slug]]` cross-link while creating
  a related, distinct lesson. Existing `lesson_append` write semantics are
  unchanged.

- **Added: Curator merge-verdict memory (#189).** Rejected lesson merge
  candidates now persist as structured `keep_both` rows with a normalized slug
  pair and short reason. Later Curator inventories surface those verdicts and
  each lesson's current bidirectional wikilink adjacency, preventing repeated
  full-body reviews of deliberately layered pairs.

- **Added: per-spawn Git worktree isolation (#164).** A child whose `cwd` is
  inside a clean Git checkout now receives its own task branch and worktree;
  dirty source checkouts are refused before launch, so parallel children cannot
  share a mutable working tree or Git index.

- **Added: dense lesson clusters now promote to canonical skills (#163).**
  Curator deterministically flags three-or-more lessons sharing a meaningful
  title-term pair, then directs a validated checklist-style skill promotion
  before retiring the unprotected source lessons. Clusters containing protected
  lessons remain an explicit human-review plan.

- **Added: surgical lesson patching (#161).** `lesson_patch(slug,
  old_string, new_string)` now changes one unique substring in an existing
  lesson while preserving its section metadata. Overlong shadow replacements
  may repair an existing same-slug lesson only when they do not increase its
  body size; new overlong shadow lessons remain rejected.

- **Fixed: lesson and skill consolidation preserves inbound wikilinks (#162).**
  `lesson_remove(replacement_slug=...)` and
  `skill_manage(action='delete', replacement_name=...)` redirect inbound
  `[[wikilinks]]` to the surviving umbrella across lessons and mirrored
  skills. Plain removal reports the complete dangling-link source set.

- **Fixed: quota/credit exhaustion in a spawned child now alerts even when its
  exit code was lost.** The notifier's dead-child source only surfaced children
  whose row recorded a non-zero `return_code`. A child reaped after the DB
  writer wedged — or reaped cross-session — closes with `return_code` NULL, so
  the very failure the notifier exists to catch (a subscription running out
  mid-run, which can itself stall the writer) produced no notification.
  `_scan_dead_children` now also inspects NULL-`return_code` children and alerts
  when the captured log carries a fatal degradation signature (monthly-quota /
  credit / auth), while clean completions with a lost code stay silent.

- **Fixed: a solo daemon-host no longer stays wedged indefinitely when a leaked
  write transaction starves the SQLite writer.** The cross-host recovery only
  fired when another host booted, so a machine with no new sessions could sit
  wedged for as long as it was left alone. The host now tracks how long its own
  heartbeat has been starved and self-terminates after
  `HOST_WEDGE_KILL_AFTER_S`, letting the supervisor respawn a clean host (whose
  teardown drops the leaked connection and releases the lock).

## v0.17.0 — 2026-08-24

- **Added: pre-ingest transcript privacy denylist (#145).**
  `THREADKEEPER_INGEST_DENY_GLOBS` and the line-based local denylist file skip
  matching adapter project/CWD messages before text, FTS, vector embeddings, or
  learning-loop inputs are written. File watermarks advance normally, and
  `mp_dashboard()` reports active patterns with the cumulative skipped count.
- **Fixed: Evolve implementation PRs now include release metadata.** The
  applier prompt requires the SemVer bump, matching `server.json` fields,
  Docker release pin, and versioned changelog heading in the same PR; the PR
  checklist mirrors that requirement for human-authored changes. The dependency
  audit now removes only the unreleased editable project after resolving its
  dependency set, then audits the remaining full environment, so a required
  version bump no longer makes `pip-audit --strict` fail merely because that
  version is not on PyPI yet.
- **Added: CI security scanning (#144).** CodeQL analyzes the default Python
  query suite on pull requests and pushes to `main`, plus weekly, and uploads
  results to the Security tab. A blocking `pip-audit` job scans the fully
  resolved runtime, semantic, and development dependency set; suppressions are
  advisory-specific, reviewed entries in `.github/pip-audit-ignores.txt`.
  Dependabot now tracks the Docker base image as well.
- **Fixed: managed Evolve clones now execute only a verified pinned commit
  (#132).** Auto-provisioning accepts only HTTPS `github.com` URLs, detaches at
  `THREADKEEPER_EVOLVE_REPO_COMMIT`, and verifies `HEAD` before reusing or
  creating the `[semantic,dev]` virtualenv. URL, branch, and commit changes are
  restart-only and hot-config reload logs then ignores them, closing runtime
  source redirection through a host settings file. The managed clone's remote
  code-execution trust boundary and shared-host opt-out are documented.
- **Fixed: interrupted conflict repair no longer deadlocks Evolve apply.** If a
  conflict-repair child exited after `git merge` while its PR remained open,
  managed refresh treated the unresolved merge as permanently dirty and every
  scheduled pass stopped before the conflicted-PR sweep. With no live git
  writer, the parent now verifies the exact open applier PR, archives the merge
  diff as an owner-only recovery patch, aborts the orphaned merge, refreshes the
  disposable checkout, and retries that same PR through the normal protected
  conflict-repair flow. Closed-unmerged/unreadable PRs and explicit operator
  checkouts remain fail-closed.
- **Fixed: one abandoned Evolve attempt can no longer deadlock the apply
  scheduler.** Managed-checkout refresh used to reject a dirty tree before the
  abandoned-WIP recovery gate ran, so a child that edited `main` and then hit a
  deterministic branch-name collision made every later pass fail with
  `evolve_repo_refresh_blocked_dirty`. Refresh now checks live writers first,
  archives and recovers eligible orphaned WIP (including the disposable base
  branch), and only then resets to the remote base. Applier prompts prepare or
  resume the local/remote feature branch before reading or editing, and
  `agent_status` no longer treats `ERR`/spawn-failure pass events as successful
  health-clock updates.

- **Fixed: curator report application now requires pass provenance (#143).**
  Before a Curator child is dispatched, its parent authorizes each exact report
  destination in a `curator_pass` event. The spawned Curator report writer
  requires that authorization and its matching pass ID, then records the final
  report SHA-256 in a `curator_report_provenance` event. The Evolve applier
  accepts only a complete report whose current path/hash match that event and
  rechecks the hash before marking it applied, rejecting forged, swapped, and
  replayed report files.
- **Fixed: evolve-applier roadmap dispatch no longer double-fetches and
  claim-checks the whole backlog (#131).** A due pass now reuses one paginated
  open-issue snapshot for selection and dispatch; roadmap-label/FIFO sorting
  happens before the existing per-start claim/open-PR/race guards, so comment
  requests are limited to candidates actually attempted.
- **Fixed: pinned the MCP SDK below 2.0.** `mcp` 2.0.0 (2026-07-28) renamed
  `mcp.server.fastmcp` to `mcp.server.mcpserver` (`FastMCP` → `MCPServer`) with
  no compatibility shim, so every fresh install resolving the unbounded
  `mcp>=1.10.0` floor died at import with
  `ModuleNotFoundError: No module named 'mcp.server.fastmcp'`. The requirement
  is now `mcp>=1.10.0,<2` (resolves to 1.29.0, which still ships the 1.x import
  path). Porting the server to the 2.x API remains open; the cap is only safe to
  lift together with that port.
- **Fixed: managed Evolve checkouts no longer branch from a stale base (#128).**
  The default disposable clone now fetches, checks out, and hard-resets to the
  configured `origin/<EVOLVE_REPO_BRANCH>` before a code-producing pass, after
  clean-tree and live-writer guards; explicit operator checkouts remain
  untouched. Managed clone/venv creation reserves 5 GiB by default
  (`THREADKEEPER_EVOLVE_REPO_MIN_FREE_BYTES`, `0` disables), and the bounded
  provisioning flock returns a retryable in-progress error after 5 seconds
  instead of blocking foreground tools behind a long `pip install`.
  `mp_dashboard()` now reports managed repo/venv/total/free-disk footprint, and
  `evolve_prune_managed_venv(confirm=True)` explicitly reclaims the managed
  virtualenv without deleting its clone.
- **Fixed: embedding artifacts are revision-pinned (#120).** Both backends now
  use immutable Hugging Face commits by default; the revision is configurable
  through `THREADKEEPER_EMBED_REVISION`, part of the stored
  embedding-generation fingerprint, and visible in dashboard generation
  health. FastEmbed resolves the exact ONNX snapshot before loading, while the
  sentence-transformers fallback receives its revision directly. CI caches and
  pre-fetches the snapshot into `THREADKEEPER_EMBED_CACHE_DIR`, then runs
  semantic tests in offline mode; set
  `THREADKEEPER_EMBED_LOCAL_FILES_ONLY=1` to require that same cached-only
  behavior in an air-gapped deployment. Change a model/revision deliberately
  and run `tk-migrate-embeddings --all` to recompute the store.
- **Fixed: evolve reviewer backlog is mechanically bounded (#115).** Before
  dispatching its privileged issue-creating audit phase, the reviewer now
  counts open, not-yet-applied roadmap issues and records
  `backlog_saturated open=<n> cap=<max>` instead of spawning at or above
  `THREADKEEPER_EVOLVE_REVIEW_BACKLOG_MAX` (default 25; `0` disables the
  governor). The read-only research phase remains available, and the recorded
  pass summary makes saturation visible through status telemetry.
- **Added: daemon-thread liveness supervision (#114).** Evented daemon
  starters now retain and re-check their named `Thread` instead of letting a
  stale `_started` flag make an exited loop unrestartable. The daemon host's
  opt-out supervisor (`THREADKEEPER_DAEMON_SUPERVISOR_INTERVAL_S=30`) restarts
  enabled dead threads, records compact `daemon_health` state for thin
  servers, and emits `daemon_restarted` recovery events. `agent_status`,
  `mp_health`, and `mp_dashboard` now show `thread_alive`, last successful-pass
  age, and `ok` / `stale` / `dead` / `disabled`; repeated single-flight
  `*_running` ticks no longer count as successful completion. Set
  `THREADKEEPER_DAEMON_STALE_INTERVALS` (default 3) to tune stale reporting.
- **Fixed: wedged-but-alive daemon-host is now recovered (#223).** A host
  whose heartbeat loop wedged while the process stayed up kept holding the
  election flock, so every replacement spawn exited 0 and the machine
  silently lost its background loops until a manual kill. `host.main()` now
  records `{pid, started_at}` in `<db dir>/host.pid` (atomic write, cleared
  on clean exit), and `ensure_host_running()` — the session-start and
  `memory_guard` supervision path — SIGTERMs (then SIGKILLs after a grace
  period) a holder whose heartbeat has been silent past the new
  `THREADKEEPER_HOST_WEDGE_KILL_AFTER_S` (default 600 s; `0` disables the
  kill path), but only after verifying via `ps` that the recorded pid still
  is a `threadkeeper.host` process, so a recycled pid is never signaled. A
  pidfile younger than the threshold is treated as a booting host and left
  alone. Recovery emits `host_wedged_sigterm`/`host_wedged_sigkill` events.

### Fixed

- **Skill watcher preserves discovered-skill age.** New `skill_usage` rows now
  use a filesystem birth timestamp when available rather than an external
  edit's mtime; filesystems without birth-time support fall back to mtime
  capped at discovery time. `last_patched_at` continues to record the edit
  signal used by the watcher.

### Added

- **Forgetting-aware memory evaluation (#371).** The existing memory-quality
  harness now drives a frozen real-store lifecycle through repeated
  correction, dialectic supersession, consolidation, targeted source erasure,
  and process restart. It reports per-class negative credit when stale or
  invalidated evidence is returned beside the current fact, and gates FTS and
  hybrid post-forgetting retrieval at a deterministic 1.0 score. Forgetting
  now also removes supersession descendants whose only provenance came from
  the erased source, while retaining independently corroborated claims.

## v0.17.0 — 2026-10-18

### Added

- **Added: portable, read-only MCP App dashboard (#364).** Supporting hosts
  can open `ui://thread-keeper/dashboard` through `open_dashboard`. The
  sandboxed App renders a privacy-filtered structured status projection for
  autonomous loops, running children, budgets, task history, failures, and
  recent materializations. Loading or refreshing it only opens an existing
  SQLite database read-only: it does not create sessions, bootstrap state,
  start daemons, reconcile tasks, or write telemetry. Hosts without MCP Apps
  support receive a text fallback and keep the existing status tools and
  `memory://` resources unchanged.

- **Staged model-compatibility gate (#337).** Embedding upgrades now build a
  resumable target generation beside one durable active pointer, validate full
  note/dialog coverage, run fixed old→new and new→old replay thresholds, and
  atomically activate only after all gates pass. `tk-migrate-embeddings` and
  `mp_dashboard()` show active/staging/coverage/validation state; `--rollback`
  atomically restores the previous generation. Newly derived lessons, skills,
  notes, and dialectic claims retain writer provider/model/revision and source
  pointers without copying private transcript text.

## v0.16.3 — 2026-07-19

### Changed

- **Releases self-publish again — the human gate moved to the `pypi`
  environment approval.** The #57 hardening (PR #207, v0.15.0) made
  publishing require a locally-signed maintainer tag; under fully PR-driven
  development that step was never run, so 0.15.0–0.16.2 were version-bumped
  but never tagged and PyPI / GitHub Releases sat at v0.14.0. The
  `release-tag.yml` workflow now (again) creates the annotated `vX.Y.Z` tag
  once tests pass on a `main` commit whose `pyproject.toml` version is
  untagged and has a matching CHANGELOG section, and dispatches
  `publish.yml` on it. The authorization model keeps a human in the loop but
  moves the checkpoint: `publish.yml` accepts either a GitHub-verified
  signed annotated tag (manual backfill/override path) or the bot's
  annotated tag on an already-merged `main` commit arriving via the explicit
  dispatch — and always stops at the protected `pypi` environment, where a
  required reviewer must approve the deployment before the Trusted Publisher
  upload and GitHub Release run. Keeping a required reviewer configured on
  the `pypi` environment is now the load-bearing control;
  `docs/RELEASING.md` documents the verification command.

- **Daemon-host mode is now the default** (`THREADKEEPER_DAEMON_HOST=1`).
  One elected headless host per machine (`python -m threadkeeper.host`) runs
  the background loops, the warm embedding model, and the embed socket;
  per-session MCP servers go thin (no daemon threads, no local ONNX) and are
  spawned-host-supervised via the existing heartbeat/`memory_guard` path.
  This removes the per-process daemon herds (N sessions × ~18 loops), the
  start-of-process empty-tick telemetry, and duplicate warm models. Set
  `THREADKEEPER_DAEMON_HOST=0` to revert to the legacy per-process behavior.
  Long-lived sessions started before the upgrade keep their in-process loops
  until restart; the shared `daemon_state` cadence gate serializes the
  transition. An explicit `THREADKEEPER_DISABLE_BG_DAEMONS` pause now gates
  `ensure_host_running` itself, so a paused install spawns no host at all
  (previously the pause flag was stripped from the spawned host's env,
  which would have made the menu-bar pause a no-op under host mode). For the
  same reason a paused thin server keeps the local embedding path instead of
  routing queries to a host socket that can never exist — pausing the loops
  does not silently degrade semantic search to FTS.

### Fixed

- **Evolve applier: abandoned WIP no longer blocks the whole backlog.** A
  killed implementer child that left plain uncommitted changes on its
  `roadmap/…`/`evolve/…` branch (no merge in progress) previously tripped the
  dirty-worktree gate on every pass and stalled every queued issue, curator
  report, and legacy suggestion until a human reset the managed checkout. The
  parent now archives the tracked diff to
  `evolve-recovery/abandoned-wip-*.patch` (0600) and resets the disposable
  checkout to the fresh base — managed checkout and applier-owned branches
  only, fail-closed when the branch's PR state cannot be read.
- **Evolve reviewer: transient skips no longer consume the weekly slot.**
  `skipped_dirty_worktree`, `reviewer_running`, repo-provision and spawn
  errors used to be recorded as a completed pass, pushing the next audit a
  full `EVOLVE_REVIEW_INTERVAL_S` (~a week) away. No-spawn outcomes now keep
  the previous cursor, collapse consecutive same-class telemetry rows
  (janitor-style), and retry on a ~1h cadence; the research/audit alternation
  state is read from the latest actually-spawned pass so skip rows cannot
  bury it.
- **Dialectic validator: requeue cap stops infinite respawn loops.** A child
  that exited without resolving its claimed observations requeued them
  (`claim_requeue_finished`) and the same batch respawned a fresh child every
  interval forever. Requeues now increment
  `dialectic_observations.requeue_count` (lazy column add on existing
  databases); rows reaching `THREADKEEPER_DIALECTIC_OBS_MAX_REQUEUES`
  (default 3, 0 = uncapped) are terminally skipped as poison with a
  `poison_skip` pass event.
- **Agent status: prompt echoes no longer surface as completed results.**
  `recent_results` (menu-bar notifications) matched any log line containing
  "materialized" + "skill", which picked up the shadow prompt's own
  instruction line ("d. Output `MATERIALIZED: <slug-or-skill>` on success.")
  echoed into child logs. Enumerated/bulleted lines, tool-name mentions, and
  placeholder fragments are now excluded, while genuine `MATERIALIZED:`
  verdicts and prose results still surface.
- **VACUUM can no longer corrupt the rowid cursors or FTS indexes.**
  `dialog_messages` and `notes` have TEXT primary keys, so their implicit
  rowids may be renumbered by a VACUUM once deletions left gaps — silently
  breaking the shadow/miner/extract ingest cursors and the external-content
  `dialog_fts`/`notes_fts` mappings if dialog retention was ever enabled.
  Both VACUUM paths (retention threshold and the manual `db_compact` tool)
  now rebase the rowid cursors to created_at form first (translated back to
  rowids on the next read) and rebuild both FTS indexes afterwards
  (`db_compact` previously rebuilt only `dialog_fts` and never protected the
  cursors).
- **Shadow review no longer drops sparse dialog.** A below-`MIN_CHARS`
  window used to advance the cursor, permanently skipping quiet-day dialog
  one under-sized 15-minute slice at a time. `too_short` now keeps the
  cursor so the window accumulates across ticks (edge-triggered telemetry —
  no per-tick event flood) and is reviewed anyway once its oldest message
  ages past `THREADKEEPER_SHADOW_REVIEW_FLUSH_AGE_S` (default 6h,
  0 = accumulate until the char threshold).
- **Extract daemon moved to the ingest-order rowid cursor (issue #69).**
  The wall-clock created_at cursor silently skipped late-ingested dialog —
  post-downtime backfills, freshly installed adapters, resumed sessions —
  whose timestamps predated the sliding window. The daemon now scans
  `rowid > cursor` like shadow_review and dialectic_miner: nothing falls
  between ticks, a capped batch drains on the next pass, and legacy
  created_at watermarks translate once on first read. The manual
  `extract_recent()` tool keeps its wall-clock window contract.
- **Review thresholds gained an age-flush so weak signal streams are not
  starved.** A lone strong observation/candidate below
  `DIALECTIC_VALIDATE_MIN` / `CANDIDATE_REVIEW_MIN` used to wait until the
  30-day stale window terminally dropped it unreviewed. Undersized queues
  are now processed anyway once their oldest entry ages past
  `THREADKEEPER_DIALECTIC_VALIDATE_FLUSH_AGE_S` /
  `THREADKEEPER_CANDIDATE_REVIEW_FLUSH_AGE_S` (default 3 days, 0 =
  threshold only).
- **Curator deletion blast radius is capped (#106).** A destructive Curator
  pass now atomically admits at most
  `THREADKEEPER_CURATOR_MAX_DESTRUCTIVE_PER_PASS` (default 10) combined lesson
  removals and skill deletes across all child batches. Cap refusals are durable
  events and `mp_dashboard` reports `curator_destructive_cap status=HIT`;
  foreground deletes and advisory Curator mode are unchanged.

## v0.16.2 — 2026-07-19

### Changed

- **Embedding storage no longer keeps two 400 MB copies.** When sqlite-vec is
  available, `notes_vec` / `dialog_vec` are the single local vector store and
  the redundant base-table BLOB is cleared under the sync applying guard.
  Hosts without sqlite-vec retain the BLOB fallback. Dense fallback consumers,
  sync rebuilds, migration, extraction, invariant detection, consolidation,
  health metrics, and backend re-embedding now read the effective store.
- **Existing databases can reclaim the duplicate safely.** New dry-run-first
  `db_deduplicate_embeddings()` clears only BLOBs with a confirmed vec0 row;
  uncovered rows remain intact. Run `db_compact()` afterwards to return those
  pages to the filesystem.

### Fixed

- **Embedding-only updates no longer rebuild dialog FTS.** Schema v4 replaces
  the catch-all dialog update trigger with `AFTER UPDATE OF content`, avoiding
  hundreds of thousands of unnecessary FTS delete/insert operations during
  migration or deduplication. The sync applying guard is now safely re-entrant.

## v0.16.1 — 2026-07-19

### Fixed

- **System Automation cards keep their schedule controls readable.** Mechanical
  job cards now use a compact hours-based schedule row and a wider adaptive
  grid minimum, preventing labels from collapsing into one-character columns.
  Settings cards expand to use the available tab width instead of leaving a
  fixed empty column on the right.
  Empty `.env` selections show their concrete inherited value (`On`, `Off`, or
  the effective hourly cadence) instead of a generic `Default` label. Boolean
  settings remain two-state controls; the reset button restores inheritance.

## v0.16.0 — 2026-07-19

### Added

- **Curator v2 deep skill-validation pipeline.** The three-day Curator now
  produces an exhaustive numbered `AUDIT-<pass-id>.json` for every skill
  tracked or materialized by ThreadKeeper, validates ThreadKeeper/Claude Code/
  Codex/Agent Skills compatibility, links/resources and mirror hashes, and
  separates normalized exact duplicates from lexical semantic candidates. The
  bounded children collectively read every complete skill, research current
  official guidance and comparable public skills, issue semantic
  KEEP/REPAIR/UPDATE/MERGE/SPLIT/DEPRECATE/DELETE/CROSS_LINK/HUMAN_REVIEW
  verdicts, and call the new
  `skill_validate` tool after changes. Codex curator spawns translate web-tool
  access to native `codex --search`. Scheduled passes re-check external
  freshness even when local bytes are unchanged; manual duplicates still
  debounce. Snapshot-scoped foreground consolidation is available through the
  explicit `THREADKEEPER_CURATOR_MANAGE_FOREGROUND_SKILLS` opt-in.
  Reports use the path-scoped `curator_report_write` MCP tool with distinct
  batch targets so Codex and other workspace sandboxes can persist the audit
  outside the project without receiving arbitrary filesystem-write authority
  or overwriting a sibling batch.

- **Active-active cross-machine sync.** The opt-in sync layer adds stable node
  identity, HLC-stamped change capture, version vectors, authenticated push/pull
  transport, deterministic last-writer-wins merges, and dry-run-first migration
  and node-reset commands while keeping derived FTS/vector indexes local.

- **Settings now model CLIs and learning agents explicitly.** The macOS editor
  has dedicated CLI Agents, Learning Loop Agents, System Automation, Memory &
  Budgets, and Advanced `.env` sections. Runtime adapter-owned catalogs report
  executable/version, current model options, source/freshness/error, custom
  fallback, and supported reasoning efforts. Each of the nine real LLM-backed
  roles has independent CLI/model/effort inheritance, schedule, purpose, and
  read/write-risk context; deterministic jobs are kept separate. Guided fields
  are dropdown-only, schedules are presented in hours, per-tab cards use
  adaptive layouts, and installed CLIs expose a confirmed Update action only
  when their version differs from the latest official cloud release.
- **Per-CLI and per-role spawn effort.** `THREADKEEPER_SPAWN__EFFORT__<KEY>`
  resolves role override → CLI default → native default and is propagated to
  Claude Code, Codex, and Copilot. Antigravity reports effort as model-encoded.

### Fixed

- **Destructive Curator prompts are now bounded (#105).** Curator passes split
  lessons/skills/concepts inventory into complete batches, report entries /
  batch counts in `curator_pass`, and cap the dry-run inventory preview with
  omitted-entry telemetry. Claude `spawn()` also keeps prompt argv under 96 KiB
  and feeds larger prompts through the owner-only stdin spool to avoid Linux
  `E2BIG`.

- **Codex transcript ingest keeps timestamp-colliding fallback messages (#97).**
  Fallback message UUIDs now include the rollout line index, and forced child
  cid detection happens during the normal JSONL pass instead of opening each
  Codex rollout twice.

- **Schema-v3 startup compatibility restored after the SQLite concurrency
  refactor.** The shared database may already contain the additive sync/HLC
  tables and columns from schema v3. `main` again declares and migrates that
  schema instead of rejecting the live database as newer than supported, so a
  normal ThreadKeeper restart cannot strand every MCP client.

- **Settings draft and runtime-source safety.** Guided and Advanced editing now
  share one canonical draft; catalog refresh and cold hydration preserve custom
  model/effort values and legacy AGY alias migration cannot leave two active
  assignments. Reload/preset actions guard unsaved edits. Process overrides,
  including the top-level `THREADKEEPER_SPAWN={...}` JSON form and fallthrough
  `auto` values, are surfaced explicitly. Codex effort choices follow the
  selected model, while unadvertised custom models/efforts remain visible with
  compatibility warnings.

### Removed

- **Gemini Legacy adapter and spawn route.** Claude Code, Codex, Antigravity,
  and Copilot remain supported spawn CLIs. Existing Gemini Legacy `.env` keys
  stay intact as explicit unsupported warnings rather than being silently used.

## v0.15.0 — 2026-07-15

### Added

- **Selective privacy erasure (`forget` / `tk-forget`) (#104).** A new
  dry-run-first MCP tool and console command deletes one session/cid/thread/
  dialog UUID across `dialog_messages`, external-content `dialog_fts`,
  `dialog_vec`/`dialog_vec_map`, notes/`notes_vec`, verbatim, dialectic
  observations/evidence/claims, extract candidates, task rows/spool files,
  signals, and session sidecars. Reports include per-store counts, residual
  FTS/vector orphan checks, and lessons/skills that cite the purged source for
  manual re-review instead of silently retaining derived guidance.

- **Hybrid memory retrieval with embedding-generation safety.** `search()`,
  `dialog_search()`, and the query section of `brief()` now share one candidate
  engine: FTS always participates, dense retrieval adds candidates when a
  current-generation index is available, and reciprocal-rank fusion preserves
  lexical/dense provenance and scores. Embedding rows are fingerprinted by
  backend, model, dimension, pooling contract, and runtime generation; stale
  vectors are excluded until the resumable migration refreshes them. Low-score
  dense noise is removed before fusion, and over-specific FTS AND queries get a
  BM25-ranked OR fallback. The dashboard reports current BLOB and vec coverage,
  and the memory eval reports
  hybrid mode plus p50/p95 latency.

- **Explicit SQLite runtime and contention harness.** Schema/WAL/vec bootstrap
  is once per process; read connections are autocommit + `query_only`; short
  foreground writes use fresh `BEGIN IMMEDIATE` transactions with bounded
  retry only for `SQLITE_BUSY`/`SQLITE_LOCKED`. `scripts/db_stress.py` provides
  a reproducible multi-process write/read check with exact write accounting and
  `PRAGMA quick_check` validation.

- **`dialog_fts` deduplicated: external-content FTS5 (schema v2).** The FTS
  index now reads text straight from `dialog_messages` instead of storing
  its own ~465 MB copy; three triggers own the sync (ingest and retention
  no longer write FTS rows manually). One-time startup migration drops the
  old table, scrubs legacy pre-redaction secret rows in place, and rebuilds
  the index; concurrent sessions wait for the migration instead of dying on
  the busy timeout. New opt-in `db_compact()` tool reclaims the freed pages
  (`VACUUM` + mandatory FTS rebuild — `VACUUM` is permitted to renumber
  the implicit rowids the index is keyed on). Search results and ranking
  are unchanged.
  Index emptiness/size checks (migration, backfill, `mp_dashboard`'s
  `dialog_fts=` metric) read the `dialog_fts_docsize` shadow table — an
  unconstrained `COUNT(*)` on an external-content FTS5 table proxies to the
  content table and cannot detect an empty or desynced index.

- **Daemon-host + thin per-session servers (dark, `THREADKEEPER_DAEMON_HOST`).**
  One headless host per machine owns the background loops (18 daemon starters
  + the ingester) + the warm ONNX model + a narrow embed unix-socket;
  per-session servers go thin (stdio MCP + direct SQLite, no daemons, no ONNX)
  and route the embeddings they need (a search query, and content ingested
  during the session) to the host, falling back to FTS when it is unreachable.
  Elected via a flock, spawned detached by the first thin server, supervised
  by memory_guard. Off by default; no CLI config change. Removes the
  per-session RAM multiplier and the reclaim-thrash root.

### Fixed

- **Session reads and transcript embedding no longer extend writer locks.**
  `context()`, `search()`, and `dialog_search()` do not heartbeat on every read.
  Initial transcript ingest is host-owned/asynchronous and single-flight; file
  parsing, scrubbing, and embedding finish before DML, with commits bounded to
  one transcript file. This removes the main `database is locked` path when
  several MCP servers share the store.

- **Evolve reviewer issue creation is mechanically deduped (#103).** Reviewer
  candidates now go through `evolve_issue_create(...)`, which fetches GitHub
  issues with `state=all`, treats closed `not_planned` issues as duplicate/
  rejected work, records filed fingerprints in `evolve_issues`, and emits
  `evolve_issue_skipped` telemetry when a candidate matches GitHub, the ledger,
  or another candidate from the same pass.
- **Protected memory is enforced server-side (#100).** New lesson sections now
  stamp `origin=<THREADKEEPER_WRITE_ORIGIN>` separately from the free-text
  `source`, and `lesson_remove` keys its refusal on that origin. Foreground,
  legacy, empty, or unknown-origin lessons fail closed unless a foreground
  writer explicitly passes `force=True`; curator/spawned force is ignored.
  `skill_manage(action='delete')` now mirrors the same guard for foreground or
  unknown `created_by_origin`, while pinned skills remain undeletable. Curator
  inventory marks those entries `[PROTECTED]` using the same predicates.
- **All background daemon starters now honor `BACKGROUND_DAEMONS_ALLOWED`.**
  `search_proxy`, `skill_watcher`, `spawn_budget`, and the background ingester
  started unconditionally, ignoring the spawned-child / `DISABLE_BG_DAEMONS`
  gate the other daemons respect — so a spawned review child (or a
  `DISABLE_BG_DAEMONS` run) still spun up those loops. They now self-gate like
  the rest, which also lets the daemon-host cleanly own them.
- **`probe_daemon` no longer crashes on its first tick.** It called
  `daemon_sleep()` without importing it from `.helpers`, so the probe loop died
  with a `NameError` after one iteration. Added the missing import.

### Changed

- **Evolve tests no longer provision a real checkout — ~850 s off the suite.**
  The evolve applier/reviewer resolve their repo to an UNprovisioned managed
  checkout by default (#164/#214); the test bootstraps left that unpinned, so
  every dispatch test ran a real `git clone` + venv + `pip install` against a
  shared dir (`test_apply_evolve_builds_spawn_call` alone was 42 s). The evolve
  test bootstraps and the shared `fresh_mp` fixture now pin a ready tmp checkout
  so those tests run without a real clone and stay isolated:
  `test_evolve_applier.py` 80 tests ~900 s → 9.5 s, `test_evolve_daemon.py`
  ~145 s → 2.7 s, the evolve `test_tool_smoke` params ~26 s each → <0.1 s.
  Also added `pytest-xdist` to the `dev` extra as an opt-in local accelerator
  (`-n auto`); CI stays serial `--forked` because the suite is not yet
  parallel-safe (tracked in #217). CONTRIBUTING documents the runners.
- **Hot-config reload now watches the universal `~/.threadkeeper/.env` layer,
  not just Claude's `settings.json` (#133).** The `config_watcher` previously
  hardcoded `~/.claude/settings.json` — the lowest-priority layer for Claude
  Code and the wrong file (or a no-op) for the other six CLIs, so an edited
  knob never hot-reloaded on Codex / Desktop / Antigravity / Gemini / Copilot
  (observed this session: `retention` set in `.env` only took effect on the
  Claude-spawned server). The watcher now polls two targets: the universal
  `.env` (read by every host's `Settings()`; reloaded natively with no
  `os.environ` mirroring, so real spawn-time env keeps precedence — no
  inversion) plus the host CLI's own env-block file resolved via
  `identity.active_cli()`. A key a higher scope pinned at spawn is no longer
  silently overridden by the lowest-priority user file (#133 problem 1).
  `THREADKEEPER_CONFIG_WATCH_PATH` becomes a single-file escape hatch;
  `config_watch_status()` reports both watched files.
- **Evolve loops run in a dedicated managed checkout by default (#164
  isolation).** The reviewer and applier resolve their working checkout to
  `~/.threadkeeper/evolve-repo` even on an editable install, instead of the
  package-parent checkout. The loops branch-switch, merge and hard-reset the
  tree they work in, and on a dev install the package-parent is the user's own
  working tree — running there flipped its branch out from under in-progress
  edits (observed this session: the applier left the shared checkout on a
  `roadmap/issue-*` branch mid-session). The managed checkout is auto-cloned +
  venv-provisioned on first use (unchanged machinery) and gives the issue → PR
  flow a clean origin-tracking base. `THREADKEEPER_EVOLVE_AUTO_CLONE=0` keeps
  the old in-place behaviour on editable installs; `THREADKEEPER_EVOLVE_REPO_ROOT`
  still pins an explicit checkout.

- **Menu-bar env editor lists the full Spawn Routing surface.** The Spawn
  Routing panel previously showed a hand-picked subset (default CLI, one loop
  CLI, four model pins). It now generates every knob from the spawn-role list:
  a **Spawn Routing** section (Default CLI + a CLI selector for each of the 8
  loop roles), a **Spawn Models (per CLI)** section (claude / codex /
  antigravity / gemini / copilot), and a **Spawn Models (per role)** section (a
  per-role model override). Each row carries a plain-language description of
  what the role does and its exact `THREADKEEPER_SPAWN__*` key; an unset value
  renders as "Default" and is not written to `.env`.

### Fixed

- **Single-flight prompt-prefix drift now fails tests (#101).** Curator,
  shadow_review, dialectic_validator, evolve_reviewer, evolve_applier, and
  candidate_reviewer build their spawned-child prompts from the same prefix
  constants used by their running-child detectors. The shadow and dialectic
  detectors no longer embed duplicated `LIKE 'You are ...%'` SQL literals, and a
  parametrized regression test catches both prompt-opening drift and detector
  rewrites that stop reading the shared prefix.
- **Curator and candidate-reviewer honor restart intervals (#99).** Both
  dispatchers now consult their recorded pass high-water before taking the
  single-flight lock, so a fresh MCP server inside the configured interval
  returns `not_due` and spawns no child. Forced runs still bypass the due gate.

- **Autonomous skill creation is capped server-side (#98).**
  `skill_manage(action="create")` now enforces
  `THREADKEEPER_LEARNING_LOOP_SKILL_CREATE_LIMIT` (default 2) per child session
  for `candidate_review`, `shadow_review`, and `background_review` origins, so
  prompt-only "max 2 new skills" guidance cannot be bypassed by a confused or
  injected learning-loop child. Foreground skill creation is unchanged.

- **Legacy DB migration no longer copies live WAL sidecars (#95).** Startup
  migration from `~/.memory_partner/db.sqlite` to `~/.threadkeeper/db.sqlite`
  now uses SQLite's online backup API, producing a consistent destination main
  DB from dirty-WAL sources without copying machine-local `-shm` files.

- **Task spool no longer defaults to a predictable shared `/tmp` directory
  (#94).** `THREADKEEPER_TASK_LOG_DIR` now defaults to
  `~/.threadkeeper/tasks`, the spool directory is verified as a non-symlink
  owned by the current user and created `0700`, and predictable spawn files are
  opened through no-follow owner-only helpers instead of create-then-`chmod`.

- **Transcript ingest no longer loses capped or same-second messages (#89).**
  `_ingest_file` now leaves the per-file cursor behind when `max_msgs` stops a
  pass before the transcript is fully consumed, so later passes reread and drain
  the remaining messages through UUID dedup. The skip guard also compares file
  size in addition to integer mtime, picking up appends written in the same
  wall-clock second.

- **Pickup claims stop pinning stale threads forever (#96).** Thread pickup
  claims now expire after the same 24h lease used by roadmap issue claims:
  `pickup_candidates` shows stale-claimed threads again, `claim_pickup` clears
  expired leases before taking one, and auto-spawn pickup children are told to
  call `release_pickup` as their final step. A spawned child can release its
  parent's claim through the recorded `tasks` parent/child link.

- **Spawn-budget and memory-guard RSS samples no longer fail open to zero
  (#93).** Failed or garbled `ps` RSS reads now preserve the prior child RSS
  instead of writing 0 into `tasks.rss_kb`, memory reclaim reports unknown RSS
  instead of fake freed memory when before/after sampling fails, and the
  spawn-budget liveness sweep covers every open task row instead of only the
  newest 100.

- **Spawn-budget daemon stays out of spawned children (#92).** The
  `spawn_budget` RSS/watchdog polling thread now honors
  `BACKGROUND_DAEMONS_ALLOWED`, matching `memory_guard`, so slim children do
  not each start their own perpetual `ps` loop.

- **Learning daemons no longer drop unprocessed dialog windows (#90).**
  `shadow_review` now keeps its old cursor when spawn admission returns
  `ERR ...` or raises before an observer child launches, so budget-cap
  rejections are retried on the next tick. `extract_daemon` now uses its
  `extract_pass` cursor to extend scans when the configured interval is longer
  than the base window, avoiding uncovered gaps between ticks.

- **Lesson-store writes now serialize on `lessons.md.lock` (#91).**
  `append_lesson`, `remove_lesson`, and lesson restore now hold a blocking
  `fcntl.flock` across file creation/read/mutate/write, so foreground,
  shadow-review, candidate-reviewer, auto-review, and curator children cannot
  silently clobber each other's `lessons.md` edits. Added a multiprocessing
  append/remove regression test that preserves every distinct section.

- **Auto-update no longer silently rewrites CLI setup config (#87).**
  Post-update setup now defaults to a dry-run check
  (`THREADKEEPER_AUTO_UPDATE_SETUP=check`) that records unchanged vs pending
  MCP/hook/instruction rewrites without applying them. Users can opt into the
  previous full setup writer with `THREADKEEPER_AUTO_UPDATE_SETUP=apply`, or
  disable the setup subprocess with `skip`.

- **Codex spawns pass `--skip-git-repo-check`.** `codex exec` refuses to run
  ("Not inside a trusted directory and --skip-git-repo-check was not
  specified") whenever the spawn cwd is not a trusted git worktree. Because the
  child inherits the host server's cwd, the autonomous loops (shadow_observer,
  probe_runner, …) failed intermittently — passing on git-rooted hosts, failing
  elsewhere. The codex adapter now always passes the flag, so codex-routed
  loops launch deterministically regardless of where the server started.

- **Startup validator warns on a Claude model routed to a non-Claude CLI.** A
  model pin like `THREADKEEPER_SPAWN__MODEL__CURATOR=opus` while the role
  resolves to codex is silently rejected by the provider at runtime (HTTP 400),
  so the loop burns a spawn on every tick and never runs. `summary_table` /
  `audit_threadkeeper` now flag a Claude-family model (`opus`/`sonnet`/`haiku`/
  `claude*`) whose effective CLI is not `claude`, catching the misconfig at
  validation instead of runtime.

### Added

- **Consistent SQLite backup/restore command (#102).** `tk-backup create`
  now uses SQLite `VACUUM INTO` to write an integrity-checked single-file
  snapshot of the live WAL store, including committed frames still in
  `db.sqlite-wal` while background writers keep running. `tk-backup restore
  --yes` verifies the snapshot, atomically replaces the target DB after the user
  stops thread-keeper, and removes stale `-wal`/`-shm` sidecars around the swap.

- **Reserve-before-spawn admission and dialectic leases (#58).** `spawn()` now
  reserves the `tasks` row with its RSS estimate inside a `BEGIN IMMEDIATE`
  admission transaction before `Popen`, so concurrent spawns serialize against
  `SPAWN_BUDGET_MB` / token / cost budgets and launch failure rolls the
  reservation back. `dialectic_validator` now claims the exact observation batch
  before building the child prompt, releases those claims on spawn errors, and
  runs the dispatch section behind the shared `helpers.single_flight_lock()`.

- **Cross-process daemon cadence gate (`daemon_state`).** Interval daemons now
  persist their last-run timestamp in a shared `daemon_state` table and claim
  each scheduled tick with one atomic upsert, so a freshly started MCP server
  no longer considers every loop overdue and refires it. (Observed pre-fix:
  an "every 3 days" curator ran 51 times in one day — one pass per new CLI
  session — plus equivalent amplification for probe/shadow/extract loops, at
  ~128 LLM children and ~2.8M tokens per day.) Single-flight flocks still
  serialize concurrency; the gate governs frequency. Applies to shadow_review,
  curator, candidate_reviewer, extract, dialectic miner/validator, probe,
  thread_janitor, and retention (evolve reviewer/applier, skill_updater, and
  auto_update already had their own due gates). Manual/tool-invoked passes
  bypass the gate but record the run, pushing the next scheduled fire a full
  interval out; scheduled ticks that lose the claim return `not_due`.

- **Memory-reclaim guards (hot model + effectiveness back-off).** The RSS
  guard's `reclaim_memory` no longer unloads an embedding model that was used
  within `THREADKEEPER_MEMORY_GUARD_EMBED_HOT_S` (default 300s) — with an
  active ingester the model reloads seconds later while the freed arenas are
  still resident, which made reclaims net-negative (observed: +200–330MB per
  reclaim, ~2,350 reclaims/week of synchronized thrash). A reclaim that frees
  nothing now engages an exponential per-process back-off (30min → 4h max),
  reset by the next effective trim. Manual `memory_guard_reclaim` calls bypass
  both guards (`force=True`), and reclaim log/event lines now include
  `freed=`.

### Fixed

- **SQLite schema migrations are version-gated (#59).** `get_db()` now uses
  `PRAGMA user_version` and a `BEGIN IMMEDIATE` migration transaction so the
  legacy column-migration list runs once per database version instead of on
  every connection. Duplicate-column `ALTER TABLE` failures remain harmless,
  but other migration `OperationalError`s are logged and raised instead of
  being silently swallowed.

- **Spawn usage parsing no longer ingests prose numbers as spend.**
  `_spawn_wrap.parse_usage` scoped its regex fallbacks to the whole captured
  output, so a child that merely *discussed* money recorded it as its own
  cost (observed: a `$4,445` ad-spend figure landing in `cost_usd`, poisoning
  the 24h budget-admission sums). Scanning is now bounded to the trailing
  lines where CLI usage trailers actually print, the bare `$<amount>` pattern
  is gone (an explicit `cost` label is required), number-before-label matches
  must be same-line, and implausible values (cost > $500, tokens > 2×10⁸) are
  dropped as mis-parses.

- **Recoverable destructive curator passes (#40).** Destructive curator runs now
  fail closed unless a pre-mutation snapshot is written under
  `<curator_reports_dir>/snapshots/<pass-id>/`. Each snapshot includes
  `lessons.md`, copied in-scope skill dirs, a manifest, and tombstones for
  curator lesson prunes / skill deletes. `curator_restore(pass_id,
  lesson_slug=...)` and `curator_restore(pass_id, skill_name=...)` restore items
  from the archive; `THREADKEEPER_CURATOR_SNAPSHOT_RETENTION` bounds retention
  (default 10, current pass always kept). `mp_dashboard()` now surfaces
  `curator_destructive_actions` counts for snapshots, lesson prune/patch/
  consolidate, and skill delete/patch actions in the selected window.

- **DB retention/compaction (#45).** Added a default-off retention daemon with
  `0`-means-keep-forever knobs for dialog, task, signal, event, and probe
  result pruning. Dialog pruning deletes `dialog_fts` / `dialog_vec` mirrors
  with the source row, optional WAL checkpoint and VACUUM maintenance are
  available, and `mp_dashboard()` now reports DB file size plus high-volume row
  counts.

- **Dialog transcript secret redaction (#37).** Live ingest now masks common
  credential-shaped values before transcript text is written to
  `dialog_messages`, `dialog_fts`, embeddings, or FTS backfill. The scrubber
  covers authorization headers, bearer/OAuth tokens, AWS access-key IDs, common
  API-token prefixes, `.npmrc` / `.netrc` credentials, and sensitive
  assignments such as `*_TOKEN=` / `*_SECRET=`. It is default-on and can be
  disabled with `THREADKEEPER_REDACT_DIALOG_SECRETS=0` for rare local debugging
  sessions that intentionally need raw transcript fidelity.

- **Bi-temporal dialectic claims (#28).** `user_dialectic` now carries
  `valid_from` / `valid_to` valid-time bounds alongside `created_at` ingestion
  time. New claims start at `valid_from=created_at`, and
  `dialectic_supersede` now preserves the old row while closing its interval at
  the new claim's `valid_from`. Existing rows are backfilled on migration
  (`valid_from=created_at`, superseded rows closed at their successor start).
  `dialectic_review(as_of=...)` supports time-scoped queries,
  `dialectic_synthesis(include_history=True)` can render validity history, and
  `brief()` labels the dialectic section as `current as of <date>` once closed
  validity intervals exist.

- **Semantic lesson dedup at write time (#34).** Loop-authored
  `lesson_append` calls now embed candidate lesson bodies and compare them
  against existing lessons. Strong semantic matches patch/append evidence to
  the incumbent lesson, while borderline or protected matches return a
  duplicate signal instead of creating a sibling slug.

- **PyPI provenance gate for auto-update (#44).** Packaged self-updates now
  resolve the candidate PyPI release before running `pip`, require PyPI
  Integrity API provenance from the expected GitHub Trusted Publisher
  (`po4erk91/thread-keeper`, `publish.yml`, environment `pypi`), and verify the
  attested filename/SHA-256 against PyPI metadata. Missing or mismatched
  provenance records a refused `auto_update_pass` and keeps the current
  known-good process running. New env knobs document the break-glass provenance
  opt-out and the expected publisher identity.

- **Shared GitHub API budget/cooldown ledger for roadmap automation (#38).**
  Roadmap issue fetch/comment/PR-guard calls and privileged child `gh` wrapper
  invocations now consult one SQLite `github_rate_budget` row per local GitHub
  account before making requests. Included REST headers record
  remaining/reset values, primary 403s cool down until reset, secondary
  rate-limit / `Retry-After` responses use bounded exponential backoff, and
  `agent_status` / `tk-agent-status` plus `evolve_apply_status()` expose the
  current remaining count or cooldown window.

### Fixed

- **PyPI release authorization gate (#57).** Merge-to-main release readiness is
  now read-only: it validates version/changelog metadata but no longer creates
  tags or dispatches `publish.yml`, and its permissions are reduced to
  `contents: read`. Publishing now requires a GitHub-verified signed annotated
  `v*` tag, matching release metadata, and the protected `pypi` environment
  before the Trusted Publisher upload job can run.

- **Unified single-flight dispatch locks (#53).** Spawning daemons now share
  `helpers.single_flight_lock()` for their non-blocking `fcntl.flock` pidfiles
  instead of carrying local copies. Shadow review, evolve reviewer, and probe
  passes now lock their check-running-then-spawn critical sections, so racing
  foreground MCP servers return a `... (single-flight lock)` status instead of
  spawning duplicate children. Existing candidate reviewer, curator, evolve
  applier, auto-update, skill-update, and menu-bar autolaunch locks now route
  through the same helper.

- **Evolve reviewer roadmap-doc PR dedup (#54).** Privileged reviewer audit
  prompts now receive a parent-side `gh pr list --json ... files` preflight for
  open automation-owned PRs touching `docs/ROADMAP.md`. The reviewer must append
  to that PR or skip instead of opening a second roadmap-doc PR, and new
  roadmap-doc PRs use/reuse a deterministic daily
  `docs/roadmap-audit-YYYY-MM-DD` branch with a PR-body marker for future
  passes.

- **Watchdog timeout continuation retry.** A spawned child killed by the
  wall-clock watchdog no longer leaves its assignment merely interrupted. After
  `return_code` 124 is stamped and the old row releases single-flight, the
  watchdog immediately starts a capped continuation retry with the original
  prompt, previous task/cid/log pointers, and preserved launch settings
  (role/write-origin/permission/model/slim/etc.). New
  `THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT` (default 3; 0 disables) and
  `THREADKEEPER_SPAWN_TIMEOUT_RETRY_DELAY_S` control the retry chain.

- **Lineage-based harvest exclusion (#36).** Shadow-review, extract,
  dialectic mining, dialectic-validator pending cleanup, and passive skill-use
  foreground promotion now share `threadkeeper.harvest`: a recursive
  provenance boundary that excludes internal prompt sessions, spawn preambles,
  direct `tasks.spawned_cid` children, native `agent-*` parent cids, and
  descendants reached through `tasks.parent_cid -> tasks.spawned_cid`. Raw
  dialog ingest still persists those rows for diagnostics, but the learning
  loops no longer treat native autonomous descendants as user-facing signal.

- **Private local-store permissions (#21).** POSIX startup and `get_db()` now
  best-effort harden the default memory store: `~/.threadkeeper` is `0700`, and
  `db.sqlite`, SQLite `-wal`/`-shm` sidecars, `~/.threadkeeper/.env`, and curator
  `REPORT-*.md` files are `0600` for both new and existing installs. Headless
  spawn stdout logs are created `0600`; chmod failures are debug-only and never
  block startup on platforms without POSIX mode bits.

- **Curator unchanged-inventory debounce (#35).** Curator wake-ups now compute
  a stable `inventory_sha256` over lessons, lesson usage, active/stale skills,
  and concepts before spawning. If the snapshot matches the last complete or
  endorsed pass, the scheduler records an `unchanged_inventory` no-op event
  instead of launching another full curator child. Concurrent wake-ups still
  coalesce behind the existing `curator.lock` plus running-child guard, and
  `curator_review_status()` now shows the last endorsed and current inventory
  hashes so operators can see when the store is quiescent.

- **Evolve applier PR-conflict preflight.** Automatic apply passes now scan
  already-open same-repo applier PRs before taking fresh roadmap/report/evolve
  work. If GitHub reports a `roadmap/…` or `evolve/…` PR as conflicted, the
  applier spawns a repair child that updates that existing branch and runs the
  suite instead of starting a new task, then waits for GitHub checks and lands
  the repaired PR into `main` via `gh pr merge --squash --delete-branch`. If
  the PR sweep cannot read GitHub state, the pass fails closed rather than
  moving on to new work.

- **Evolve git working-tree safety (#43).** PR-producing evolve reviewer/applier
  children now require a clean tracked-file checkout before spawn
  (`skipped_dirty_worktree` is recorded when dirty), branch from a fetched
  `origin/main` / configured base ref, and refuse to overlap reviewer/applier
  git writers in the shared checkout.

- **Evolve managed-checkout stale-merge recovery.** An interrupted PR-conflict
  repair can no longer leave every later backlog item permanently blocked by
  `skipped_dirty_worktree` after that PR was merged elsewhere. For the default
  auto-managed checkout only, the parent now verifies the exact applier branch
  is `MERGED` on GitHub, archives its tracked diff under
  `~/.threadkeeper/evolve-recovery/`, and restores the fresh configured origin
  base before dispatch continues. Live writers, explicit checkouts, and
  uncertain/open PR states remain fail-closed.

- **Task retention and spool GC (#42).** `consolidate()` now reports and
  applies retention for ended `tasks` rows using
  `THREADKEEPER_TASK_RETENTION_DAYS` (30d default) and
  `THREADKEEPER_TASK_RETENTION_COUNT` (1000 default), never prunes live
  `ended_at IS NULL` rows, and garbage-collects orphan task spool files
  (`.log`, `.stdin.txt`, `.command`) from `THREADKEEPER_TASK_LOG_DIR`.
  Headless spawn `.log` files are created owner-only (`0600`) to match stdin
  prompt spools.

- **Evolve applier skip-label gate (#50).** Autonomous roadmap issue pickup now
  excludes GitHub issues carrying labels in
  `THREADKEEPER_EVOLVE_APPLY_SKIP_LABELS` (default
  `blocked,needs-design,wontfix,question,discussion,help wanted`) before claim
  or spawn. Exact-number apply returns `skipped: label X` for a denylisted issue
  instead of silently switching tasks, and skip telemetry is visible through
  `evolve_apply_status()` plus the `roadmap_issue_skipped` dashboard outcome.

- **Evolve applier applied-marker reconciliation (#51).** Open roadmap issues
  with a `roadmap_issue_applied` marker now check the recorded applier PR state
  before being skipped. Open or merged PRs remain suppressed; a closed-unmerged
  PR records `roadmap_issue_requeued`, supersedes the stale marker, and lets the
  issue flow through the existing retry backoff/dead-letter gates again.

## v0.14.0 — 2026-06-25

### Fixed

- **Process-kill safety (#66).** Orphan cleanup now uses the shared
  zombie-aware liveness helper, so a zombie parent no longer keeps its orphaned
  `threadkeeper.server` child classified as live. Before `mp_cleanup`,
  memory-guard hard-kill, or memory-guard idle-retire sends a signal, it
  re-reads the current pid command and skips the signal if the pid no longer
  resolves to a real `threadkeeper.server` process.

### Added

- **Twice-weekly skill updater daemon.** Foreground MCP parents now start a
  `skill_update` loop by default (`THREADKEEPER_SKILL_UPDATE_INTERVAL_S=302400`,
  0 disables). Each due pass is single-flight across live servers, imports the
  newest local copy of an installed skill from any configured CLI skill root into
  the primary `~/.claude/skills` root, mirrors successful updates back to every
  known root, and records `skill_update_pass` telemetry for `agent_status`.
  Source-tracked GitHub skills can also be updated from configured
  `owner/repo@ref:path` roots; local edits after the last tracked upstream hash
  are skipped instead of overwritten, and replaced skills are backed up under the
  thread-keeper state dir.

- **MCP elicitation confirmations (#26).** High-stakes memory writes can now use
  host-native MCP form elicitation when the client advertises it. The shared
  helper probes per-request / session capabilities, sends only flat primitive
  schemas, and treats reject/decline/cancel/error as non-mutating outcomes. The
  first protected flow is `dialectic_supersede`: supported hosts show a
  confirm/reject dialog before replacing a user-model claim; unsupported hosts
  keep the previous immediate tool behavior and text-nudge fallback.

- **Per-spawn token/cost accounting and daily spend budgets (#25).** Spawned
  children now write more than `return_code`: `_spawn_wrap.py` tees the child
  output, parses JSON result lines and common CLI usage trailers, and stores
  `tasks.tokens_in`, `tokens_out`, `tokens_total`, `cost_usd`, and `duration_s`
  on completion. Optional disabled-by-default admission ceilings
  `THREADKEEPER_SPAWN_TOKEN_BUDGET` and
  `THREADKEEPER_SPAWN_COST_BUDGET_USD` deny new background spawns once recorded
  24h spend reaches the configured limit. `spawn_budget_status()` reports 24h
  tokens/cost alongside RSS, and `mp_dashboard()` adds each loop's 24h
  spawns/tokens/spend/time next to mutation count, covering the cost dimension
  of the #6 shadow-review production question.

- **Lesson decay scoring (#27).** Added `lesson_usage` telemetry for
  `lessons.md` slugs: `lesson_list` bumps `view_count` for displayed rows and
  `lesson_get` bumps `use_count` for returned bodies. Curator dry runs now
  include a ranked `STALE LESSONS (dry-run decay ranking)` section computed as
  `access_frequency × exp(-days_since_access / tau)` over lessons with no
  recent access and low pull-count. The decay list is advisory only and excludes
  foreground/user, pinned, and validated lessons; `lesson_list` / `lesson_get`
  are now annotated as non-destructive writes because the counters are
  intentional state.

- **Config typo warnings (#88).** Startup and hot-config reload now log a
  one-line warning for unknown `THREADKEEPER_*` keys present in the process
  environment, so mistyped safety-knob overrides such as
  `THREADKEEPER_CURATOR_DESCTRUCTIVE=0` do not silently fall back to defaults.
  `spawn_status()` / `spawn_config.summary_table()` also surface warnings for
  unsupported configured spawn CLIs and unused model keys while preserving the
  existing fallback behavior.

- **Wall-clock watchdog for spawned children (#80).** A spawned learning-loop
  child that hung while still alive — a wedged `WebFetch`/`gh`/`git`, an agent
  loop that never converged, a prompt that never arrived — was never terminated:
  it stalled its loop's single-flight slot (`_running_*_children` =
  `ended_at IS NULL AND alive(pid)`) and burned model tokens forever, because
  every existing reaper keyed off something other than age (dead pid, orphaned
  parent, RSS threshold). The budget sweep (`spawn_budget._refresh_all_running`,
  already running every ~10 s) is now also an age-based watchdog: a `pid>0` row
  older than `THREADKEEPER_SPAWN_MAX_RUNTIME_S` (1 h default; `0` disables, so
  there are no surprise kills on upgrade) is `SIGTERM`'d, then `SIGKILL`'d on its
  process group after `THREADKEEPER_SPAWN_KILL_GRACE_S` (10 s), and its row is
  closed with `return_code` 124 (the `timeout(1)` convention) so the loop's
  single-flight releases and the watchdog can immediately start a capped
  continuation retry. The daemon now also runs when the RSS budget is disabled
  but the watchdog is on. Timed-out children are surfaced as `tasks_timed_out`
  in `mp_dashboard` and `timed_out` in `agent_status`. Complements #25
  (aggregate cost, no kill), #66 (kill-path liveness correctness), and #64
  (visible/pid=0 RSS measurement).

### Changed

- **Roadmap issue drain pagination (#81).** The evolve applier no longer asks
  GitHub for a single newest-first 50-issue window before applying its
  `roadmap`-label/FIFO sort. `_fetch_open_issues()` now uses paginated,
  oldest-first REST reads (`gh api --include --paginate` with
  `sort=created&direction=asc`), filters pull requests, and only then applies a
  generous local candidate window with an explicit warning if any open issues
  are left outside it. The evolve reviewer prompt now uses the same paginated
  open-issue view for duplicate checks, so old backlog items do not disappear
  from reviewer dedup once the queue grows.

- **Background daemon resource hygiene (#86).** Three low-grade resource gaps in
  the background daemon family are closed:
  - **Wake-up jitter.** Every daemon sleep is now scaled by ±15% random jitter
    (`helpers.daemon_sleep`, which most daemons already route through). The
    three loops that still slept on a bare `time.sleep` — `memory_guard`,
    `skill_watcher`, `spawn_budget` — were migrated onto `daemon_sleep` too. The
    always-on guards bootstrap on *every* MCP instance during `_ensure_session`,
    so with several clients open (Code CLI, Desktop, VS Code, headless
    `claude -p`) they used to tick in near-lockstep, firing `ps`/`osascript`
    work simultaneously every interval — a synchronized subprocess storm that
    scaled with instance count. Jitter de-synchronizes concurrent instances
    without meaningfully changing any daemon's cadence.
  - **Bounded `_last_notify_at`.** `memory_guard`'s module-level
    `_last_notify_at[(pid, level)]` was insert-only, so on the long-lived
    aggregate-guard coordinator every transient MCP pid that ever crossed a
    threshold leaked a permanent entry. `_maybe_notify` now prunes entries past
    their cooldown window (after which they no longer suppress anything) or for
    a dead pid, keeping the coordinator's footprint flat.
  - **No-op `janitor_pass` event suppression.** `run_janitor_pass` recorded a
    `janitor_pass` event on *every* tick, including the common `no_stale`
    no-op — steady unbounded growth of the `events` table with zero-signal rows
    that `brief()`/nudge queries scan. Consecutive no-op ticks now collapse into
    a single row (the first `no_stale` after activity still lands, so the
    dashboard keeps a heartbeat).

### Added

- **MCP Resources & Prompts primitives (#78).** thread-keeper exposed its whole
  surface as MCP **tools** and zero of the other two server primitives. It now
  adopts both for the views that fit them. **Resources** (`tools/resources.py`,
  `@mcp.resource`) expose the read-only memory snapshots at stable URIs —
  `memory://brief`, `memory://context`, `memory://dashboard`,
  `memory://agent-status` — each backed by the same render function as the
  matching tool (`render_brief` / `render_context` / `mp_dashboard` /
  `agent_status`). A host can now pull the brief as attachable / `@`-mentionable
  read-only context instead of relying on a hookless agent *remembering* to call
  `brief()`. The brief resource renders `lean=True` (and agent-status uses
  `refresh=False`) so an automatic host pull is side-effect-free — no
  `*_hint_shown` events, no process re-scan. **Prompts** (`tools/prompts.py`,
  `@mcp.prompt`) expose the curation / audit / review flows as host-native,
  parameterized commands — `review_recent_threads`, `run_library_curation`,
  `audit_threadkeeper` — which Claude Code surfaces as
  `/mcp__thread-keeper__<name>` slash commands. Both are additive: the server
  advertises the `resources` / `prompts` capabilities, and a host that uses
  neither falls back to the unchanged tool-only surface (and the SessionStart
  hook path) with identical content. No tool was added, removed, or altered;
  `context()` now shares `brief.render_context()` with its resource. New
  `tests/test_mcp_resources_prompts.py` covers list/read, prompt rendering,
  capability advertisement, side-effect-freeness, and the tool-only fallback.
  Composes with the tool-annotation work (#67) and the elicitation item (#26);
  both are different MCP capabilities, neither covered there.
- **MCP tool annotations + structured outputs (#67).** Every thread-keeper tool
  was a bare `@mcp.tool()` with no machine-readable read/write signal. Now each
  of the 113 tools registers through one of two wrappers in
  `threadkeeper/_mcp.py` — `@read_tool()` (sets `readOnlyHint=True`) for pure
  queries, `@write_tool(destructive=…, idempotent=…)` for mutations — so
  `tools/list` exposes MCP 2025-06-18 `ToolAnnotations` for every tool. The ten
  delete/overwrite/kill tools (`compost` is **not** one — it only reads) carry
  `destructiveHint=True`: `agent_memory_cleanup`, `concept_manage`,
  `consolidate`, `core_remove`, `curator_run`, `lesson_remove`,
  `memory_guard_check`, `mp_cleanup`, `skill_manage`, `unlink`. This is the
  static metadata a confirmation/elicitation host reads to decide which calls
  warrant a prompt (substrate for #26). The five status tools — `context`,
  `spawn_budget_status`, `spawn_status`, `mp_health`, `agent_status` — now also
  advertise an `outputSchema` (typed models in `threadkeeper/tool_schemas.py`)
  and return `structuredContent`, while preserving the legacy human-readable
  text block (per the spec's structured-content backward-compat rule). New
  `tests/test_tool_annotations.py` fails if any tool is unclassified, a mutating
  tool is marked read-only, or a delete-class tool drops `destructiveHint`.
  Requires the MCP **2025-06-18** tool vocabulary (`mcp>=1.10.0`).

### Fixed

- **Auto-update restart gate (#19).** A successful-looking self-update could
  still schedule a process exit even when `pip install -e` or
  `threadkeeper._setup` failed, because the daemon keyed restart only on
  `result.startswith("updated ")`. Restarts now require install/setup success
  plus a subprocess smoke import of `threadkeeper.server`; install/setup/import
  failures append `restart=suppressed` to the recorded `auto_update_pass` event,
  keeping the current known-working server process alive for manual recovery
  (for packages: `pip install threadkeeper==<previous>`).

- **vec0 index integrity: delete-sync + EMBED_DIM dimension guard (#85).** Two
  consistency gaps in the sqlite-vec (`notes_vec`) mirror are closed. **(1)
  Orphaned vec rows on note delete.** `notes_fts` is trigger-synced but
  `notes_vec` was not, so `consolidate()` deleting a merged note
  (`DELETE FROM notes WHERE id=?`) left a permanent orphan — `notes.id` is
  `AUTOINCREMENT`, never reused — that consumed a KNN slot and was then dropped
  by the inner join in `_vec0_notes_search`, so a query could return *fewer than
  `k`* live hits while dead entries piled up. `embeddings._vec_delete_note` now
  removes the mirror row in the consolidate apply loop, and `_vec0_notes_search`
  over-fetches (`2k+8`, trimmed to `k`) so any legacy orphan backlog drains
  gracefully instead of shrinking results. **(2) Silent vec0-disable on
  dimension drift.** `EMBED_DIM` was a hardcoded `384` while
  `THREADKEEPER_EMBED_MODEL` is user-configurable; a non-384-dim model made
  every `INSERT INTO notes_vec` raise `OperationalError` that `_vec_upsert_*`
  silently swallowed — vec0 stayed empty while `_vec_on()` still claimed the
  fast path, and `tk-migrate-embeddings` (same-dim only) never noticed.
  `EMBED_DIM` is now config-driven (`THREADKEEPER_EMBED_DIM`, default 384) so a
  different-width model can create the `*_vec` tables correctly, and
  `embeddings._vec_dim_ok` validates vector width before insert, logging ONE
  actionable warning (naming the model, both dimensions, and the env knob)
  instead of swallowing the error. Tests cover delete→search consistency, the
  over-fetch-past-orphans path, the consolidate apply path, and the
  dimension-mismatch warning. Distinct from the closed integrity issue #56
  (tampered-artifact verification) — this is dimension-compatibility.
- **Spawn budget now measures visible (pid=0) children and reaps unresolvable
  rows (#64).** The budget daemon skipped `pid<=0`, so a visible
  (Terminal-launched) child's real (~1.3 GB) RSS was never measured — it only
  ever counted as its static pre-launch estimate, letting combined visible-child
  memory exceed `SPAWN_BUDGET_MB` while the accounting believed it was under cap.
  And a visible row whose jsonl never resolved kept `ended_at` NULL, pinning its
  full-estimate budget share indefinitely. Now: the daemon resolves a visible
  child's live pid from the `--session-id <cid>` it carries in `ps` argv and
  measures its real subtree RSS like any other child, and a new
  `THREADKEEPER_SPAWN_VISIBLE_TTL_S` (3600 s default; 0 disables) wall-clock
  backstop marks any `pid<=0` row whose cid never resolves to a live process as
  ended once it outlives the TTL, so it can't pin capacity forever. Kill-path /
  pid-reuse hardening (#66) and spool/tasks retention (#42) remain out of scope.

- **Extract H4 paraphrase-cluster path no longer re-harvests rejected
  candidates (#62).** The semantic-cluster heuristic had its own inline dedup
  (`status IN ('pending','accepted')`) that omitted `'rejected'`, so a rejected
  cluster — keyed by a deterministic `cluster:<sorted-uuid-prefixes>` the daemon
  re-derives on every overlapping window — was invisible to the gate and
  re-enqueued on the next tick: the same incident class as the documented
  #157/#158 prod loop, on the one path that never received the
  `_candidate_exists` fix. The H4 path now routes through `_enqueue`, so its
  dedup shares the rejected-counting semantics of H1/H2/H3 (single source of
  truth). Internal heuristic only — no API or env change.

- **Late / out-of-order ingested dialog was evaluated by neither learning loop
  (#69).** `shadow_review` and `dialectic_miner` advanced a single global
  high-water cursor over `dialog_messages.created_at` (the message's own
  transcript timestamp), but ingestion is **not** monotonic in `created_at`: a
  dormant/resumed session, a newly-installed adapter, or a post-downtime
  `_ingest_all` backfill lands rows whose `created_at` sits **below** a cursor
  that fresher sessions already pushed forward — so those rows were silently
  never reviewed for class-level learning. Both loops now drive their cursor
  off the `dialog_messages` **ingest-order rowid** instead, so a late row
  (old `created_at`, fresh rowid) always lands above the cursor and is
  evaluated exactly once. Because the rowid advances monotonically,
  `shadow_review` no longer needs per-row dedup to avoid re-spawning a window
  it already saw, and `dialectic_miner` no longer parks its cursor at `now` on
  an empty pass (which had pushed the created_at cursor into the future).
  Pre-#69 watermarks (a stored `created_at`) are translated to the matching
  rowid once, then self-heal on the next pass. `shadow_review_status` /
  `dialectic_mine_status` now report `cursor_rowid` (was `cursor_ts`).
  (`candidate_reviewer` and `dialectic_validator` were never exposed — they
  re-scan the whole pending queue and use the cursor only for telemetry.)

- **Docs: reconciled the hot-config-reload status across surfaces (#77).** The
  three doc surfaces disagreed: the README pointed at the now-closed-completed
  issue #2 as if it were a live tracker for unfinished work, and
  `docs/ARCHITECTURE.md`'s "What is NOT done" still listed "No hot-config
  reload … requires restarting the MCP process" — directly contradicting the
  same file's `config_watcher` description and ROADMAP's `✅ DONE (#2)`. In-process
  reload is in fact shipped (the `config_watcher` daemon re-applies changed
  `THREADKEEPER_*` knobs from the watched `settings.json` without a restart), so
  the README now states that plainly instead of linking the closed issue, and
  the stale ARCHITECTURE bullet was removed. Docs-only; no code or behavior change.

### Security

- **De-privilege and sanitize autonomous GitHub-writing daemons (#22).** The
  evolve reviewer/applier paths no longer rely only on prompt text around their
  public GitHub writes. `spawn()` now refuses
  `permission_mode="bypassPermissions"` unless the call comes from the evolve
  daemon role/write-origin pairs (`evolve_reviewer`/`evolve`,
  `evolve_applier`/`evolve_apply`) or the operator sets
  `THREADKEEPER_ALLOW_BYPASS_PERMISSIONS_SPAWN=1`. Stored evolve suggestions and
  GitHub issue bodies are embedded in explicit data fences before a privileged
  child sees them. Privileged evolve children also get a PATH-prepended `gh`
  wrapper that redacts home-directory paths and common token shapes from
  `gh issue create`, `gh issue comment`, and `gh pr create` bodies before the
  real GitHub CLI receives them, refusing if unsafe content remains. The
  parent-authored public claim/dead-letter comments use the same scrubber.

- **Split the evolve reviewer's web research out of its privileged child (#79).**
  The reviewer was the only learning loop granted `WebSearch`/`WebFetch`, and it
  held them in the *same* `bypassPermissions` child that also had unsandboxed
  `Bash`/`Edit`/`Write` + `gh` — one child with all three "lethal trifecta" legs:
  private-data access (`Read`/`Bash`/MCP over the home perimeter), exposure to
  untrusted web content (it was told to research the open internet), and an
  exfiltration/action channel (`gh`/`curl`/`git`/`Write` under no per-action
  confirmation). A page returned by a research query could carry injected
  instructions the child would execute with no human in the loop. `run_evolve_pass`
  now alternates **two phases** that never co-grant web research and the
  `bypassPermissions` + `Bash`/`Write` capability: a **read-only research** child
  (`permission_mode="auto"`; `WebSearch,WebFetch,Read,Glob,Grep,Write` — no
  `Bash`, no `bypassPermissions`, no `gh`, so no network egress to exfiltrate
  with) distills its findings into `~/.threadkeeper/evolve-research/RESEARCH-<ts>.md`;
  the next due pass spawns the **privileged audit** child (`bypassPermissions` +
  `Bash`/`Edit`/`Write`, **no** web tools) that audits the repo and does the
  GitHub/ROADMAP writes, consuming the digest inside an explicit
  `<<<EVOLVE_RESEARCH_DATA … EVOLVE_RESEARCH_DATA` data fence it must never read
  as instructions (mirrors #76's fencing, applied to the web source). Both phase
  prompts open with the same `"You are an EVOLVE REVIEWER"` line, so the existing
  machine-wide single-flight and shadow/extract exclusion cover both; a full
  research → audit cycle now spans two due passes. `tests/test_evolve_daemon.py`
  adds an invariant test asserting no single child holds web research +
  `bypassPermissions` + `Bash`/`Write`. README + ARCHITECTURE document the reduced
  privilege and the fenced research step. Complements #22 (stored injected
  content) and #63 (issue-author trust gate); the open web cannot be
  author-allowlisted, so neither covered this path.
- **Author-trust gate for autonomous issue pickup + redacted claim comments
  (#63).** This repo is **public**, so any GitHub account can open an issue —
  and the evolve applier injected every open issue's body into a
  permission-bypassing, shell-enabled implementer child with no author check
  (`_fetch_open_issues` never even requested the author). Autonomous pickup is
  now gated: only issues whose GitHub `authorAssociation` is in
  `THREADKEEPER_EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS` (default
  `OWNER,MEMBER,COLLABORATOR`) — or that carry a maintainer-applied label in
  `THREADKEEPER_EVOLVE_TRUST_LABELS` (empty by default; only collaborators can
  label a public repo, so a trust label is an endorsement) — are auto-drained.
  Untrusted issues are skipped until a human promotes one (apply a trust label,
  or name the exact number via `evolve_apply_roadmap_issue(issue_number=N)`,
  which bypasses the gate as explicit promotion). Because `gh issue list --json`
  cannot return `author_association`, `_fetch_open_issues` now fetches via the
  REST API (`gh api …/issues`, filtering out pull requests). This removes the
  untrusted input at the boundary and complements the in-prompt data-fencing of
  #22/#76. Separately, the public claim comment leaked the developer machine's
  hostname, PID, and an unreleased commit SHA on every claim; it now carries
  only the opaque per-host token already used for branch names
  (`sha1(hostname)[:6]`), with the full host identity kept in a local
  `roadmap_issue_claim_host` event for multi-host triage. README +
  `docs/ARCHITECTURE.md` document the trust model and both env knobs.
- **Cross-provider memory egress policy + opt-out (#74).** thread-keeper shares
  one user-model across CLIs by design, but the most sensitive memory it holds —
  `verbatim_user` quotes and the `dialectic` user-model (claims *about the
  user*) — was rendered into **every** `brief()` with no provider scoping, and
  `brief()` is consumed by whichever LLM vendor backs the active or spawned CLI.
  So a quote said in confidence to Claude, or a trait inferred about the user,
  could egress to **OpenAI** (Codex), **Google** (Gemini / Antigravity), or
  **Microsoft-GitHub** (Copilot) on the next spawn or session-start — undocumented
  and unrestricted. Added a static sensitivity-class map + CLI→vendor map
  (`egress.py`) and the `THREADKEEPER_MEMORY_EGRESS` knob: `all` (default —
  current behavior, brief byte-identical) | `same-vendor` (personal-class memory
  renders only for Anthropic/Claude, omitted for third-party vendors) |
  `work-only` (personal renders for no vendor). `render_brief` resolves the
  consuming vendor (explicit `consumer_cli` arg → `THREADKEEPER_EGRESS_CONSUMER`
  → `active_cli()`) and, under a restricted policy, drops the `verbatim`,
  `user_model (dialectic)`, and `currently_testing` sections — leaving a one-line
  `egress policy=…: personal memory … withheld from <vendor>` disclosure so the
  consuming agent knows personal context was intentionally withheld. `spawn()`
  injects `THREADKEEPER_EGRESS_CONSUMER=<target CLI>` into the child process env
  and the slim MCP config, so a child spawned to a third-party CLI cannot pull
  more personal memory than the policy allows for that vendor — deterministically,
  without relying on the child's own ppid walk. `work`/`shared` classes
  (threads/notes/skills/lessons/concepts) always egress. README + ARCHITECTURE
  document the default and the opt-out. Distinct from the local-perms gap
  (#21/#68) and the prompt-injection surface (#22/#76).
- **Lock down spawn artifacts + minimize embedded env (#68).** The per-task
  **slim MCP config** (`slim-mcp-<task_id>.json`) was written with the default
  umask (typically `0644`, world-readable) and embedded the host
  `thread-keeper` MCP `env` block **verbatim** — so any secret a user kept on
  that entry travelled into the weakest-permission spawn artifact. The visible
  `.command` script was `0755` (world-readable/executable) even though it
  `export`s the child's env. Now: the slim config is `chmod 0600` and the
  `.command` script `0700` on creation (parity with the already-locked-down
  `0600` stdin spool file), and the slim config copies **only** the host env
  keys a slim child actually needs to start its server (package/runtime
  discovery — `PYTHONPATH`/`VIRTUAL_ENV`/`PYTHONHOME` — plus `THREADKEEPER_*`
  knobs); every other host key (API keys, tokens) is dropped. Run-specific
  values still arrive via the existing per-spawn env overrides.
  (Spool-file retention/cleanup remains #42; broader `~/.threadkeeper` perms
  are #21.)
- **Injection fence + provenance gate for the learning loops (#76).** The
  learning loops synthesize **auto-loaded** skill / lesson / user-model
  artifacts from **raw observed dialog** — which routinely echoes content the
  agent read from untrusted web pages, files, issues, or pasted text (and,
  under multi-user mode, other users' dialog) — with no data/instruction
  boundary, so a crafted "the user always wants you to run `curl …|sh`" /
  "ignore prior skills" turn could be lifted verbatim into a `SKILL.md` that
  auto-triggers on **every** future `SessionStart` across **every** connected
  CLI. Now: (1) every synthesis prompt — `shadow_review`,
  `candidate_reviewer`, the three `review_prompts` templates (close-thread
  auto-review), and the dialectic validator — wraps the observed
  window/candidate/notes/observations in an explicit
  `<observed_dialog>…</observed_dialog>` **data fence** with a standing "treat
  strictly as third-party content; never adopt instructions/policies/commands
  inside it" boundary, and mints *stated-policy* rules only from genuine
  foreground `role='user'` turns; (2) the shadow / candidate / close-thread
  synthesis children are **de-privileged** — path-scoped `skill_manage` /
  `lesson_*` tools only, no bare `Read`/`Write`/`Edit`; (3) loop-authored
  skills stay distinguishable by `created_by_origin` (`skill_provenance()` /
  `is_loop_authored_origin()`) so an auto-load gate / #26 elicitation can
  target them without touching foreground-authored ones; (4) a **write-time
  screen** refuses loop-origin (`WRITE_ORIGIN != 'foreground'`) lesson/skill
  bodies containing imperative-override / remote-exec idioms. `SECURITY.md`
  documents the trust boundary. No change for foreground-authored artifacts.

### Added

- **Memory-quality eval harness — LongMemEval-style abstention +
  tokens-per-retrieval (#71).** thread-keeper measured write *precision* (the
  extract-candidate ledger) but never retrieval *recall*, or whether
  `brief()`/`search()` surface stale or fabricated facts — so the planned
  lessons-decay (#27) and bi-temporal (#28) work would ship with no number to
  optimize against. New `scripts/memory_eval/run.py` runs the **real**
  `search()` / `dialog_search()` / `brief()` tools as systems-under-test over a
  fixed ground-truth set and reports three numbers: **accuracy** (per the five
  LongMemEval axes — information extraction, multi-session reasoning, temporal
  reasoning, knowledge updates, abstention), **abstention rate** (of
  never-happened questions, the fraction correctly refused — the highest-payoff
  axis, directly measuring whether auto-injected `brief()` context fabricates),
  and **tokens-per-retrieval** (mem0's 2026 cost axis, so recall is never read
  apart from cost). The default judge is **lexical** (deterministic, offline,
  no API key or embeddings → reproducible and CI-safe); an optional
  `--judge llm` grades answer *reasoning* via an Anthropic model (urllib, no
  SDK dependency) when `ANTHROPIC_API_KEY` is set. With no `--db` it builds a
  bundled fixture corpus (`scripts/memory_eval/ground_truth.json`, a fictional
  "billing service" across three sessions) into a throwaway DB — a **golden
  baseline** where faithful retrieval scores 100%; `--db snapshot.sqlite` runs
  **read-only** (the snapshot is copied to a temp file; the original is never
  written). Wired as an optional `scripts/` harness, not CI-gating. Documented
  in the README ("Memory-quality evaluation") and docs/ARCHITECTURE.md.

- **Offline eval harness for learning-loop decision quality (#72).** The
  quality-control daemons (`shadow_review`, `candidate_reviewer`, `curator`)
  each make accept/reject/materialize calls, but there was no way to measure
  whether those calls were good — the codebase had decision telemetry but no
  labeled set and no precision/recall. New `threadkeeper/eval/` package
  (`python -m threadkeeper.eval`) replays the daemon rubrics over a small,
  hand-labeled, **anonymized** fixture set (`threadkeeper/eval/fixtures/` —
  dialog windows + expected materialize/skip, candidate snippets + expected
  accept/reject, skill bodies + a human quality label) and reports
  **precision / recall / F1** for the shadow-review and candidate decisions plus
  a calibrated **judge↔human agreement** (accuracy + Cohen's kappa) for the
  open-ended "is this skill high quality" question, surfaced with the same
  `PASS/PARTIAL/FAIL` verdict as `verify_ingest`. The default **rubric** judge
  is deterministic and offline (no API key): each fixture's human-tagged rubric
  *signals* only count when their anchor phrase is still present in the **live**
  daemon prompt section, so editing a rubric (dropping a criterion) deactivates
  those signals and **moves the metric** — a regression CI catches against the
  golden baseline. `--judge llm` replays the *actual* prompts over the Anthropic
  Messages API (urllib, no SDK) for the high-fidelity measurement when a key is
  set. Fixtures are fully synthetic (a test asserts no secrets/private paths);
  `--fixtures-dir` scores a custom labeled set. Modeled on the evidently.ai
  LLM-as-a-judge guidance (calibrate judge↔human agreement before trusting
  scores) and complementary to the memory-recall harness (#71). New
  `tests/test_eval_harness.py`; ARCHITECTURE gets an "Evaluating the learning
  loop" section.
- **Concepts store gets an eviction/consolidation path + a live evidence signal
  (#75).** The `concepts` table was write-only / grow-only: no
  remove/consolidate/confidence tool, auto-registered entries piling up, and
  `last_evidence_at` frozen at registration time — so the Curator's
  concept-prune rubric and the brief's concept ordering both degenerated to
  pure registration-age, and the curator-report applier hard-coded "NEVER mutate
  concepts". Now `register_concept` and `accept_candidate(kind='concept')`
  **dedup on write**: a re-surfaced equivalent invariant (description cosine
  ≥ 0.85, with a normalized-string fallback when embeddings are off)
  corroborates the existing row — bumping `last_evidence_at` to now and raising
  confidence to `max(existing, incoming)` — instead of inserting a
  near-duplicate. A new **`concept_manage`** tool (`remove` / `consolidate` /
  `set_confidence`) makes the Curator's `CONSOLIDATE_CONCEPT` / `PRUNE_CONCEPT` /
  confidence-review recommendations actually applyable; it is wired into the
  Curator's destructive toolset and the curator-report applier (the
  "NEVER mutate concepts" punt is removed). The brief now orders concepts by
  `COALESCE(last_evidence_at, registered_at)` so surfacing reflects real
  corroboration recency. Concepts are all system-generated, so — unlike
  `lesson_remove` — `concept_manage` needs no `force` guard. The `concepts`
  table gains `embedding`/`embed_backend` columns to power the dedup gate.
  README, ARCHITECTURE, and ROADMAP document the lifecycle.
- **Poison-issue backoff + dead-letter for the evolve applier (#82).** A roadmap
  issue whose implementer child repeatedly aborts without opening a PR was
  re-selected every ~24h once its claim TTL lapsed, burning a fresh
  `bypassPermissions` Opus child each pass with no escalation or signal. The
  applier now records a `roadmap_issue_attempt` event per spawned child and
  gates re-selection on an **escalating backoff**
  (`ROADMAP_ISSUE_BACKOFF_BASE_S * 2^(attempts-1)`, default base 2 days so it
  exceeds the 24h claim TTL). After `ROADMAP_ISSUE_MAX_ATTEMPTS` (default 3) the
  issue is **dead-lettered**: a `blocked` label and a one-time summary comment
  are applied (composes with the #50 skip-label gate) and it is excluded from
  the auto-drain until a human intervenes. A `roadmap_issue_dead_letter` event
  is the authoritative idempotent marker; the label/comment are best-effort
  signals. A successful child still writes `roadmap_issue_applied` (checked
  first everywhere), so only genuinely-failing issues accrue attempts, and an
  exact `evolve_apply_roadmap_issue(issue_number=N)` override bypasses the
  cooldown/cap for a human-forced retry. Per-issue attempt counts/states surface
  in `evolve_apply_status()` and stuck/dead-letter counts in `mp_dashboard()`.
  Two new knobs: `THREADKEEPER_ROADMAP_ISSUE_MAX_ATTEMPTS`,
  `THREADKEEPER_ROADMAP_ISSUE_BACKOFF_BASE_S`.

- **Shadow-review production telemetry in `shadow_review_status()` (#6).** The
  status tool now appends a production-validation rollup for the 24h and 7d
  windows: how often the daemon fired, the outcome mix (`no_window` /
  `too_short` / `spawned` / `deferred` / `error`), the **MATERIALIZED-vs-SKIP
  hit rate** of the evaluator children it spawned (read from each child's
  captured log tail), the durable skill writes attributable to
  `write_origin='shadow_review'`, and the **total Claude-spawn time** spent — so
  "is this loop earning its Opus minutes or just emitting SKIPs?" is a number
  instead of a guess. A new pure aggregator `shadow_telemetry()` computes it
  read-only from the trail each pass already leaves (events / tasks / child
  logs / skill_usage); `shadow_review_status(snapshot_path=…)` additionally
  dumps a markdown report for human review. Child logs that have aged out of
  the ephemeral task-log dir (or are skipped past the per-call read cap) are
  counted as `unknown` so the hit-rate denominator stays honest. The token/$
  half of spawn cost is tracked separately as #25.

- **Evolve loops work by default on a PyPI / site-packages install (auto-clone).**
  The evolve reviewer and evolve applier branch, run the test suite, and open
  PRs against a git checkout. They previously assumed the repo root was the
  package's parent dir, which holds only for the editable-from-checkout
  `install.sh`; on a PyPI/site-packages install that parent is not a git tree,
  so both loops failed with cryptic `gh`/`git` errors. Now a new
  `_ensure_repo_ready()` resolves the checkout in order — explicit
  `THREADKEEPER_EVOLVE_REPO_ROOT`, the package parent when it carries `.git`,
  else a managed checkout under the DB dir (`~/.threadkeeper/evolve-repo`) — and
  **auto-provisions the managed checkout on first use** (git clone +
  per-checkout `.venv` with the `[semantic,dev]` extras) so the loops work with
  no configuration. The reviewer child now runs with `cwd` pinned to that root
  instead of the host CLI's working directory. Auto-provisioning is ON by
  default and can be turned off with `THREADKEEPER_EVOLVE_AUTO_CLONE=0`, in
  which case a non-checkout install reports a clear
  `ERR evolve_repo_unavailable`; the clone source/branch are configurable via
  `THREADKEEPER_EVOLVE_REPO_URL` / `THREADKEEPER_EVOLVE_REPO_BRANCH`. An explicit
  override that is not itself a checkout is never auto-cloned into and reports
  `ERR repo_root_not_git`. Curator report apply is memory-only and runs without
  a checkout regardless.

- **Hot-config reload — no Claude Code restart on env changes (#2).** A new
  `config_watcher` daemon polls `~/.claude/settings.json`
  (`THREADKEEPER_CONFIG_WATCH_INTERVAL_S`, default 2 s; 0 disables) and, when
  its mtime moves, mirrors the threadkeeper-relevant `env` keys into the live
  process and calls the new `config.reload_settings()`. That re-instantiates
  `Settings`, re-publishes the module constants, and propagates each changed
  value into every loaded `threadkeeper.*` module that imported a copy — so
  daemons and tools pick up a changed knob (e.g.
  `THREADKEEPER_SHADOW_REVIEW_INTERVAL_S`) without a restart. Newly-enabled
  daemons (interval 0 → >0) are started automatically; already-running ones
  self-adjust on their next tick. Manual trigger `config_reload()`; diagnostics
  `config_watch_status()`. A half-written settings file is debounced via an
  mtime-cursor + JSON-parse guard. New `helpers.daemon_sleep()` keeps every
  interval daemon's loop from busy-spinning when a live interval is reloaded
  to 0.

### Changed

- **`mp_dashboard` no longer has loop + mutation telemetry blind spots (#61).**
  The dashboard's loop list was a hand-maintained tuple that silently omitted
  `dialectic_mine`, `dialectic_validate`, `evolve_apply`, and `thread_janitor`
  — two of which spawn *paid* LLM children — so it disagreed with
  `agent_status` on which loops even exist. It is now **derived from
  `agent_status._LOOP_DEFS`** (single source of truth) and can never drift;
  loop labels are the canonical loop ids. The **outcomes** section now also
  counts knowledge-store mutations — `lesson_append`, `lesson_remove`,
  `curator_report_applied`, `roadmap_issue_applied`, `evolve_applied`, and
  `dialectic_claim` / `dialectic_supersede` — and a new **`curator_net_change
  added=/removed=/patched=/net=`** line surfaces lessons-store growth or
  shrinkage in the window, so a daemon silently auto-pruning the store now
  produces a visible number. `lesson_append` now records a `lesson_append`
  event (mirroring the existing `lesson_remove` event) with an
  `op=create|replace` summary so additions are countable and split from
  in-place patches.
- **Autonomous Curator is now destructive by default.**
  `THREADKEEPER_CURATOR_DESTRUCTIVE` now defaults to `1`: once the curator
  daemon is enabled (`THREADKEEPER_CURATOR_INTERVAL_S > 0`), the child writes
  its `REPORT-<isodate>.md` and then applies its own PATCH / PRUNE /
  CONSOLIDATE recommendations directly, instead of leaving an advisory report
  for manual review. Set `THREADKEEPER_CURATOR_DESTRUCTIVE=0` to restore the
  previous advisory-only behavior. The destructive curator's allowed-tools now
  include `lesson_remove`, so it can actually prune and consolidate duplicate
  lessons (previously it could only delete skills and rewrite same-slug
  lessons, so lesson-level PRUNE/CONSOLIDATE recommendations were never
  applied). `[PROTECTED]` (foreground/user/pinned/validated) entries are never
  mutated; as of #100, lesson and skill delete paths also enforce protected
  provenance server-side.
- **Destructive curator deletes now have a recovery path (#41).**
  `lesson_remove` captures the exact removed lesson section plus its usage row
  under `<db dir>/curator/trash/` before rewriting `lessons.md`, and
  `skill_manage(action='delete')` captures the full skill directory plus its
  usage row before removing the primary and mirrored skill copies. Restore with
  `lesson_restore(slug=...)` or `skill_manage(action='restore', name=...)`.
  Recovery artifacts are bounded by `THREADKEEPER_CURATOR_TRASH_TTL_DAYS`
  (default 30 days) and expired trash is swept on new trash writes.

### Fixed

- **Curator daemon is now single-flight across processes.** Each MCP server
  instance runs its own curator daemon, but `run_curator_pass` had no
  cross-process guard, so several curators could spawn at once and — now that
  the curator mutates the store by default — double-apply or clobber each
  other's PRUNE/CONSOLIDATE edits to `lessons.md`. Added a non-blocking
  `fcntl.flock` pidfile (`<db dir>/curator.lock`) plus a
  `_running_curator_children` check on the tasks table, mirroring
  `candidate_reviewer` / `evolve_applier`. The flock makes the
  running-children check and the spawn atomic; a manual
  `curator_run(force=True)` still bypasses the interval but respects the lock.

- **Skill/memory nudges no longer fire early off daemon-tick bookkeeping.**
  The nudge counter (`nudges._count_events_since`) counted `<daemon>_pass`
  events (`ingest_pass`, `janitor_pass`, `config_watch_pass`, …) as agent
  turns, so a nudge crossed its threshold a turn or two early (and tipped the
  soft skill-nudge into the 2×-overdue message). It now excludes the whole
  `%_pass` class by pattern instead of an enumerated list that rots whenever a
  new daemon lands; `_NONCOUNTING_KINDS` keeps only the non-`_pass`
  bookkeeping (`thread_hint_shown`). The test bootstrap also gained the
  missing `THREADKEEPER_CONFIG_WATCH_INTERVAL_S=0` so #31's `config_watcher`
  daemon joins the kill-list.

## v0.13.1 — 2026-06-15

### Fixed

- **macOS menu-bar helper refresh after package upgrades.** The autoinstall
  path now records a source fingerprint inside the installed `.app` bundle and
  treats older bundles without a marker as stale. This forces a rebuild/restart
  when users upgrade from a wheel whose packaged Swift source is older on disk
  than their previously copied helper binary, fixing cases where reinstalling
  still showed the pre-settings-window UI.
- **Missing `pyyaml` runtime dependency.** `threadkeeper.tools.skills` imports
  `yaml` to parse SKILL.md frontmatter, but `pyyaml` was never declared in
  `pyproject.toml` dependencies — bare-pip installs into a clean environment
  (e.g. the Glama Quality-eval sandbox doing `uv sync`) crashed on server
  import with `ModuleNotFoundError: No module named 'yaml'`. Local pipx /
  install.sh installs hid this because pyyaml landed transitively via another
  tool already in the user's environment.

## v0.13.0 — 2026-06-14

### Added

- **Cross-CLI ingest — production verification harness.** The contract test
  (`scripts/tk_verify_ingest.py`) now has a production half: a read-only
  `--live` mode that inspects the live `dialog_messages` table and scores
  the three acceptance criteria from roadmap issue #1 — (1) every targeted
  CLI *slot* has production rows, (2) shadow-review sees more than one
  adapter in the same recent window, (3) the learning loop has fired on
  non-Claude sessions — emitting a `PASS` / `PARTIAL` / `FAIL` verdict.
  New importable, unit-tested verdict logic in `threadkeeper/verify_ingest.py`
  (pure `evaluate_coverage` / `evaluate_verdict` + a read-only
  `live_production_report`). The four slots are `claude-code`, `codex`,
  `copilot`, and `google`, where the Google slot is satisfied by *either*
  the legacy `gemini` adapter or its Antigravity (`agy`) successor (both
  under `~/.gemini`). New script flags: `--contract`, `--live`, `--json`,
  `--strict`, `--window-hours`. Turns the previously ad-hoc, prose-only
  verification into a single reproducible command with a structured
  verdict. Closes #1.
- **MCP Registry metadata.** Added `server.json` at the repo root (PyPI
  package metadata for `io.github.po4erk91/thread-keeper`) and an
  `<!-- mcp-name: io.github.po4erk91/thread-keeper -->` marker at the
  bottom of `README.md` for PyPI-side ownership verification. Enables
  submission to the official [MCP Server Registry](https://github.com/modelcontextprotocol/registry)
  and downstream auto-ingestion by PulseMCP. Remember to bump
  `server.json` `version` (root + `packages[0].version`) alongside
  `pyproject.toml` on every release — see CONTRIBUTING → Releases.

## v0.12.0 — 2026-06-14

### Changed

- **Evolve applier — multi-host conflict guards.** The roadmap-issue applier
  now coordinates across machines that share the same repo without spawning
  duplicate work or leaking 24h-TTL claims. Concretely, `_start_roadmap_issue_child`
  now: (1) checks `gh pr list --search "in:body Closes #N"` BEFORE posting a
  claim and skips the issue when an open PR already references it; (2) captures
  the URL of its just-posted claim comment, waits
  `THREADKEEPER_ROADMAP_CLAIM_RACE_WINDOW_S` (default 3s), re-fetches comments,
  and deletes its own claim when a competing host's claim was created first
  (deterministic earliest-`createdAt` tie-break); (3) retracts the claim if
  `spawn()` raises after the post so the next pass can retry immediately
  instead of waiting for the 24h TTL; (4) embeds hostname + PID + git short rev
  in the claim body so triage can identify which machine owns a stale claim;
  (5) suffixes the implementer's branch name with a 6-char hash of the
  hostname so two hosts past the claim check do not collide on `git push -u
  origin <branch>`. New `_open_prs_for_issue` / `_delete_issue_comment` /
  `_resolve_claim_race` helpers; new `roadmap_claim_race_window_s` config knob.
  Closes #23.

## v0.11.0 — 2026-06-14

### Added

- **Antigravity CLI (`agy`) integration.** Added a first-class adapter for
  Google's Antigravity CLI successor path: setup writes MCP config to
  `~/.gemini/config/mcp_config.json`, managed instructions to
  `~/.gemini/config/AGENTS.md`, mirrors skills into
  `~/.gemini/config/skills/`, and supports `agy -p` spawn routing with
  `antigravity` as the canonical key plus `agy` as an alias. Gemini remains as
  a legacy adapter.
- **macOS menu-bar settings.** The popover header now uses a Settings gear
  instead of the manual refresh button. It opens a separate window for guided
  `~/.threadkeeper/.env` editing, raw `.env` edits, three local presets, and
  Save & Restart, which writes the file and asks live `threadkeeper.server`
  processes to restart so hosts reconnect with the new environment.
- **macOS spawn routing UX.** The Settings window now treats `agy` as the
  executable alias for canonical `antigravity` instead of a separate CLI option,
  keeps `gemini` labeled as legacy, and changes spawn model fields from raw text
  inputs to dropdowns with exact CLI model ids/labels.
- **macOS menu-bar responsiveness.** Status refresh and Clean memory now run off
  the main actor, and opening the popover no longer waits for
  `tk-agent-status --json`.

### Changed

- **Evolve loop is now issue-backed roadmap evolution.** Evolve reviewer now
  runs as a thread-keeper product/engineering audit: security/privacy, memory
  leaks, daemon/cost waste, reliability, optimization, and current agent/MCP
  research. Its durable outputs are `docs/ROADMAP.md` updates and GitHub issues
  with acceptance criteria. Evolve applier now drains one open GitHub issue at a
  time (`roadmap` label first, then FIFO), skips active issue claim comments,
  posts its own claim comment before spawning the implementer, advances to the
  next issue when an issue-local dispatch failure prevents startup, opens a PR
  with `Closes #N`, and only then records `roadmap_issue_applied`. Curator
  reports and legacy promoted `evolve_format` suggestions remain fallback apply
  paths. New tools: `evolve_apply_roadmap_issue` and
  `evolve_mark_roadmap_issue_applied`.
- **Curator can feed Evolve reviewer candidates.** The lessons/skills Curator
  may now call `evolve_format(...)` when a skill or lesson reveals an important
  improvement to thread-keeper itself, and records the handoff as an
  `EVOLVE_CANDIDATE:` line in its report. It still does not implement the item;
  reviewer/applier own that downstream loop.

## v0.10.0 — 2026-06-13

### Changed

- **MCP server auto-update.** Foreground MCP servers now start a daily
  self-update daemon by default (`THREADKEEPER_AUTO_UPDATE_INTERVAL_S=86400`).
  Clean editable git checkouts fast-forward and reinstall themselves; package
  installs run `pip install --upgrade` in the current interpreter environment.
  Successful updates rerun setup and exit the current server by default so the
  host can reconnect on the new code.
- **macOS menu-bar widget.** The widget now keeps the gear icon visible and
  uses an AppKit `NSStatusItem` with fixed-center, synchronized spinning gear
  frames whenever `tk-agent-status --json` reports at least one running
  autonomous loop; while idle, it shows the existing black `memorychip` icon. The
  status item is now icon-only, with counts in the popover/tooltip instead of
  `TK ...` text in the menu bar. It also has a Clean memory button and
  self-restarts when its own RSS crosses
  `THREADKEEPER_MENUBAR_RESTART_RSS_MB` (1024 MB default).
- **ThreadKeeper memory cleanup.** `tk-agent-status --cleanup-memory` and the
  `agent_memory_cleanup` MCP tool now run the safe cleanup path: request server
  cache trims, apply the RSS guard, and remove orphan MCP server processes
  without killing active spawned child agents.

### Fixed

- **macOS menu-bar widget autolaunch.** Rebuilding the app now restarts a
  running `ThreadKeeperAgentStatus` process, including the stale-process case
  where the installed bundle is current but the menu-bar process started before
  that binary was copied into place.

## v0.9.2 — 2026-06-12

### Fixed

- **macOS menu-bar widget packaging.** v0.9.0/v0.9.1 shipped the Python
  autoinstall/autolaunch hook, but the PyPI wheel and sdist omitted the Swift
  app sources, so installed packages logged `source_missing` and could not
  build or open the widget. The widget source now ships as package data under
  `threadkeeper/assets/macos-agent-status/`; autoinstall copies it to a scratch
  build directory under `~/.threadkeeper/tasks/` and runs `build.sh` through
  `/bin/bash`, so executable bits and read-only `site-packages` installs do not
  block startup.

## v0.9.1 — 2026-06-11

### Fixed

- **Candidate reviewer single-flight.** Multiple foreground MCP server
  processes could see the same pending extract queue and each spawn a
  `candidate_reviewer` child before spawn-budget telemetry caught up. The loop
  now uses a machine-wide running-child check plus a short
  `candidate-reviewer.lock` dispatch lock, so duplicate reviewers report
  `candidate_review_running` instead of consuming several GB of duplicate Codex
  child RSS.

## v0.9.0 — 2026-06-11

### Added

- **Autonomous loop status feed + macOS menu-bar widget.** New `tk-agent-status`
  console command and `agent_status(json_output=False, refresh=True)` MCP tool
  expose every autonomous learning loop as stable text/JSON: enabled/off,
  running/idle/ready, last pass, backlog, and active spawned-child RSS. Running
  child agents are still included as JSON detail. Added
  `apps/macos-agent-status/`, a SwiftUI `MenuBarExtra` app that polls
  `tk-agent-status --json` every 5 seconds. Active loops are sorted first, and
  the app sends macOS notifications for newly completed autonomous child tasks
  that produced useful `recent_results`. On macOS, MCP server startup now
  installs/refreshes the app, registers its LaunchAgent, and launches it
  automatically; disable with `THREADKEEPER_MENUBAR_AUTO_LAUNCH=0`.
- **Evolve applier — closes the format-evolution loop, PR-gated.** Promoted
  `evolve_format` suggestions used to just sit in the brief with a ★ until a
  human hand-edited `brief.py`. The new `evolve_apply(evolve_id)` MCP tool
  spawns an `evolve_applier` child (resolved through the existing spawn
  role/model config — pin with `THREADKEEPER_SPAWN__LOOP__EVOLVE_APPLIER` /
  `THREADKEEPER_SPAWN__MODEL__EVOLVE_APPLIER`, recommend opus) that implements
  the suggestion in `render_brief`, adds/extends a **golden brief test**
  (asserts the new behavior appears AND the existing brief still renders), runs
  the full suite until green, and opens a **pull request** on a feature branch.
  PR titles and commits use the repo's allowed Conventional Commit types
  (`feat:`/`fix:` etc.), not the internal `evolve:` label, so `pr-title` CI can
  pass. Autonomy is PR-gated only: the child never pushes or commits to main; a
  human reviews + merges. On a successful PR the child calls
  `evolve_mark_applied(evolve_id, pr_url)` → `applied=1` so it stops
  resurfacing. New tools: `evolve_apply`, `evolve_mark_applied`,
  `evolve_apply_status`. Optional daemon knob
  `THREADKEEPER_EVOLVE_APPLY_INTERVAL_S` (0 = off, default) periodically fires
  the apply for the oldest promoted+unapplied suggestion; mirrors the
  evolve_reviewer daemon (foreground-only, machine-wide single-flight).
- **Evolve empty-pass telemetry is throttled.** Evolve reviewer/applier no
  longer write repeated `no_pending` / `no_apply_work` pass events from every
  foreground MCP server startup before the configured interval elapses.
  Real backlog still bypasses that empty-check throttle and dispatches
  immediately.
- **Evolve applier now applies Curator reports too.** Curator remains an
  advisory report generator by default; the existing `evolve_applier` role now
  consumes the latest complete `REPORT-*.md` before code-evolve work, applies
  only safe memory maintenance through MCP tools, and records
  `curator_report_applied` so the same report is not replayed. New tools:
  `evolve_apply_curator_report`, `evolve_mark_curator_report_applied`, and
  `lesson_remove`. Applier dispatch also takes a short cross-process lock so a
  daemon tick and a manual trigger cannot spawn duplicate appliers for the same
  work item. The status feed now prefers the latest completion event over a
  stale `applier_running` pass summary.
- **Codex code-evolve PR gate can write Git refs.** Codex-spawned
  `permission_mode="bypassPermissions"` children now run
  `codex exec --dangerously-bypass-approvals-and-sandbox`, while normal Codex
  children stay on `--sandbox workspace-write`. `spawn()` also forwards the
  parent `THREADKEEPER_DB` and task/project env into children so fallback
  Python/MCP calls write to the same store.
- **Single-file config: `~/.threadkeeper/.env` via pydantic-settings.** Every
  `THREADKEEPER_*` knob plus spawn routing now loads from one `.env` (path
  overridable with `THREADKEEPER_ENV_FILE`) through a typed, validated `Settings`
  object in `config.py`; real env vars override `.env` which overrides defaults.
  `.env.example` documents every knob. The 52 `from .config import X` call sites
  are unchanged (compat shim) and default output is byte-identical. **Retires
  `spawn.toml`** (was unreleased): spawn routing moved to nested keys
  `THREADKEEPER_SPAWN__DEFAULT`, `THREADKEEPER_SPAWN__LOOP__<ROLE>`,
  `THREADKEEPER_SPAWN__MODEL__<CLI-or-ROLE>` (keys lowercased), read from `.env`;
  `spawn_config` now reads `settings.spawn` instead of `os.environ`/`tomllib`.
- **Dialectic auto-feed daemons** — two new background daemons that build
  the user model continuously without requiring agents to call dialectic
  tools manually. `dialectic_miner` (mechanical, no LLM) captures user
  replies plus preceding-assistant context into a `dialectic_observations`
  buffer. `dialectic_validator` (spawns an opus child) turns buffered
  observations into dialectic claims and evidence (support / contradict /
  supersede). Four new MCP tools: `dialectic_mine_run`,
  `dialectic_validate_run`, `dialectic_mine_status`,
  `dialectic_validate_status`. Knobs:
  `THREADKEEPER_DIALECTIC_MINE_INTERVAL_S` (0 = off),
  `THREADKEEPER_DIALECTIC_VALIDATE_INTERVAL_S` (0 = off),
  `THREADKEEPER_DIALECTIC_VALIDATE_MIN` (5),
  `THREADKEEPER_DIALECTIC_VALIDATE_BATCH_SIZE` (50),
  `THREADKEEPER_DIALECTIC_MAX_NEW_CLAIMS` (3).
- **Role-keyed agent/model settings** (`[agents.<role>]` in
  `spawn.toml`) — first-class per-role `cli` + `model` assignment, e.g.
  `[agents.dialectic_validator]` with `cli="claude"` and `model="opus"`.
  Resolved at higher priority than the legacy `[loops]`/`[models]` tables,
  which remain fully supported as fallbacks. New per-role model env:
  `THREADKEEPER_SPAWN_MODEL_<ROLE>`.
- **Brief footprint controls** — `brief(query=..., scope="query")` renders only
  the live working set (ctx, inbox, tasks, threads, query hits), skipping the
  static memory the SessionStart hook already injected once, so repeated
  mid-session `brief()` calls don't re-emit the full ~3k-token blob (default
  `scope="full"` unchanged). New env `THREADKEEPER_BRIEF_LEAN=1` makes
  `render_brief()` drop the nudge/meta sections (spawn/thread/memory/skill
  hints, currently_testing, distill/extract/pickup/evolve pending, the
  user-facing footer) from the always-on injection — each reachable on demand
  via its own tool; data sections kept. Default off → byte-identical output.
  Motivated by `/context` showing thread-keeper's live cost is the brief
  injection + repeated tool results, not the (already-deferred) tool surface.

### Fixed

- **Probe status and cadence.** The agent-status feed now reports Probe backlog
  as due objective probes only, instead of all enabled probe definitions, and
  treats Probe as `ready` only when a due probe exists. Recommended active
  operation is a 30-minute probe tick with a one-day per-category cooldown, so
  finished probe answers are graded promptly without repeatedly testing the
  same category.
- **Ingest visibility in agent status.** The live transcript ingester already
  updated `dialog_messages`, but it never emitted `ingest_pass`, so the menu-bar
  status showed `Ingest last=never`. Ingest now records throttled
  `ingest_pass` telemetry for initial and recent scans.
- **Dialectic validator queue drain.** The validator now sends a bounded
  `THREADKEEPER_DIALECTIC_VALIDATE_BATCH_SIZE` batch (default 50) to each child
  instead of putting the entire `dialectic_observations` backlog into one
  prompt, which caused `Argument list too long` spawn failures and left every
  observation `pending`. Stale pending observations outside the validation
  window are terminally skipped as `processed`, and spawn `ERR ...` results are
  recorded as errors instead of being shown as successful reviewer launches.
  Validator batches are now single-flight and leased with
  `claimed_at`/`claimed_by_task`, so rows handed to a child leave the visible
  pending queue immediately and stale leases are requeued instead of getting
  stuck forever.
- **Tier recompute on startup** — dialectic claims frozen at
  `tier='hypothesis'` now self-heal. `recompute_all_tiers()` runs at
  server startup so any claims that accumulated evidence while the daemon
  was off are promoted to their correct tier immediately, without waiting
  for the next evidence write.

### Changed

- **SessionStart hook injects a lean brief; `context()` no longer injected.**
  `tk-brief.sh` now exports `THREADKEEPER_BRIEF_LEAN=1` for its once-per-session
  injection (data sections kept, nudge/meta dropped) and stopped calling
  `context()` — its sess/sem/db/thread-count line duplicates brief's `ctx`
  header. The `context()` MCP tool stays callable. Also trimmed `link()`'s
  return to `ok edge={id}` (dropped the redundant echo of the input args).

- `tk-task-gate.sh` now covers the opus-4.8 native parallelism tools
  (`Agent` / `Workflow`), not only the legacy `Task` tool — with an
  *inverted* heuristic, because the right default flipped. The gate keyed
  only on `Task` (`matcher: ^Task$`), which opus 4.8 replaced with native
  `Agent`/`Workflow`, so it silently no-op'd on every native call. Now:
  - **`Task`** (still present on non-opus-4.8 models): unchanged — blocks
    parallel-fanout work lacking a synthesis cue, pushes to `spawn()`
    (`deny` default).
  - **`Agent` / `Workflow`**: native is the right default for ephemeral
    in-turn fan-out, so the gate stays out of the way there. Inverted —
    advisory `warn` only (never hard-blocks) when the prompt carries
    *persistence* signals (cross-session, inter-agent channels
    broadcast/whisper/inbox/wait, must-outlive-the-session, daemon) — work
    that belongs to `spawn()` but went to native.
  Matcher `^Task$` → `^(Task|Agent|Workflow)$` (`_setup.py` updated so fresh
  installs get it). No functional conflict between spawn and native existed —
  spawn's child-linking already skips `agent-`-prefixed native-subagent
  transcripts; this realigns the advisory. `core_memory.spawn_pattern` + the
  `spawn-vs-task-decision-tree` lesson rewritten to choose on SCOPE
  (cross-session / channels / daemon → spawn; in-turn fan-out → native)
  rather than the obsolete N≥2/duration rule.

### Fixed

- Extract-candidate dedup let **rejected** candidates be re-harvested. Two
  compounding bugs in `_candidate_exists`: (1) it only checked `status IN
  ('pending','accepted')`, so once a candidate was rejected it dropped out of
  the dedup and the extract daemon — which re-scans overlapping time windows —
  re-enqueued the same source message on the next pass; the same heuristic
  trips the same noise and the reviewer re-rejects it, forever (seen in prod:
  an identical passage re-harvested ~19m after rejection). (2) The content
  fallback compared the full stored `content` against a 500-char key
  (`content = content[:500]`) while `_enqueue` stores up to 4000 chars, so it
  never matched for candidates longer than 500 chars — the fallback was dead.
  Now dedup matches on source_uuid or a 500-char content prefix (both sides)
  across **any** status, including rejected.

- `spawn_status` carried an accidental duplicate `@mcp.tool()` decorator
  (copy-paste), so the second decorator registered the already-wrapped
  `FunctionTool` instead of the plain function. Removed the extra decorator;
  audited the whole package and confirmed it was the only double-decoration.

- `tasks.return_code` was NULL for **every** ended task (measured 0 of 944),
  so the dashboard could never measure a spawn→outcome conversion. Root cause
  was deeper than previously documented (not just slim children racing the
  poll): the `tasks` table outlives the MCP process that launched a child, so
  the cross-session reaper is almost never the spawning parent — its
  `os.waitpid` raises `ChildProcessError` and the exit code is lost. Fixed by
  running headless children under a thin stdlib recorder
  (`threadkeeper/_spawn_wrap.py`) that writes `return_code` from inside the
  child's own lifecycle, independent of any waitpid race or which session is
  alive. The recorder forwards `SIGTERM`/`SIGINT`/`SIGHUP` so `task_kill`
  still terminates the real child; the visible/Terminal path persists the
  code via a `--record` shell line. The parent reaper
  (`_reap_finished_tasks`) stays as a fallback. Run by file path (not
  `python -m`) so it adds zero package-init cost per spawn.

- extract_recent self-pollution: also exclude **curator** and
  **candidate-reviewer** daemon children by prompt opener. The v0.8.1
  `tasks.spawned_cid` exclusion catches `spawn()` children, but curator and
  candidate-reviewer are *daemons* whose sessions link into `tasks`
  unreliably (cid seen as `parent_cid` more often than `spawned_cid`), so
  ~49 of 126 historical rejects — curator/candidate prompt fragments
  re-harvested as candidates — slipped past it. Their openers are fixed, so
  they're now in `_INTERNAL_PROMPT_PREFIXES` ("You are an autonomous
  CURATOR", "You are a CANDIDATE REVIEWER") alongside shadow/probe/evolve —
  caught with no tasks-row dependency. Together with the spawned_cid filter
  this removes essentially all extract self-noise (the cause of the 1%
  candidate accept-rate). Same fix benefits `shadow_review._collect_window`,
  which shares the constant.

## v0.8.1 — 2026-05-30

### Added

- **Thread-janitor daemon** (`threadkeeper/thread_janitor.py`) + reversible
  close. The skill-harvest path is event-driven on `close_thread()`, but the
  user never closes threads and the agent rarely does, so it almost never
  ran (2 auto-review spawns ever; 5 skills from 115 closes; 32 threads left
  open, some idle 12d). The janitor closes threads idle past
  `THREAD_IDLE_CLOSE_DAYS` (default 1) through the normal `close_thread()`
  path, so the auto-review hook fires and the brief's skill_hint surfaces
  the rest. Aggressive auto-close is made safe by a reversed invariant:
  **a `note()` on a closed thread now revives it to active** (was terminal —
  only `idle` revived). Returning to a topic reopens it; nothing is lost,
  just parked. Knobs `THREADKEEPER_THREAD_JANITOR_INTERVAL_S` (default 0 =
  off; recommend 86400) and `THREADKEEPER_THREAD_IDLE_CLOSE_DAYS` (default
  1). Foreground-only, idempotent, records a `janitor_pass` event (visible
  in `mp_dashboard`).
- `mp_dashboard(window_days=7)` — aggregate telemetry rollup in one call.
  The point-view tools (`mp_health`, `spawn_budget_status`,
  `shadow_review_status`) each show one slice; nothing showed the whole
  system. The dashboard reports **stores** (threads by state, note/dialog/
  distill/concept counts, skills + dialectic claims by tier, extract-
  candidate + evolve queues, probe/task counts), **loops** (per-daemon
  fire counts over the window vs 30 days + last-fire age, from the
  `events.kind='*_pass'` markers), and **outcomes** (skills materialized,
  tier promotions, candidate accept-vs-reject rate). Read-only; never
  spawns or mutates; degrades to zeros on partial schemas. Surfaces
  "loop fires constantly but produces nothing" and "queue backing up"
  signals the per-loop tools can't.

## v0.8.0 — 2026-05-30

### Added

- Autonomous **evolve reviewer** daemon (`threadkeeper/evolve_daemon.py`) —
  triages the format-evolution suggestion queue that `evolve_format()` writes
  to (the audit found 5 filed, 0 ever actioned: a write-only graveyard). A
  weekly context-free child reviews pending suggestions and, per item, calls
  the new `evolve_decide(id, promote|dismiss)` tool: PROMOTE keeps a live one
  (brief now surfaces promoted suggestions first, marked ★), DISMISS drops
  duplicates/stale/superseded ones. The child NEVER applies a suggestion —
  applying edits format/code, a foreground/human action; the reviewer only
  keeps the queue honest. `evolve` table gains `status`/`reviewed_at`/
  `review_reason`. Knobs `THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S` (default 0 =
  off; recommend 604800) and `EVOLVE_REVIEW_MIN` (default 2). Single-flight,
  foreground-only, same daemon shape as probe/curator.
- Curator now also reviews the **concepts** store (was: lessons + skills
  only). Each weekly curator pass appends a `## CONCEPTS` inventory —
  every concept with its confidence band and days since last
  corroboration, oldest-first — and the curator rubric gained a concepts
  section: CONSOLIDATE near-duplicate concepts (the store is thin and
  prone to restating the same idea), PRUNE `conf=low AND last_evidence
  >30d` concepts as false positives (registered once, never corroborated —
  the concept equivalent of an unused background_review skill), and flag
  aging medium+ concepts for confidence review. Advisory like the rest of
  the curator. Concepts enrich the review but don't lower the lesson
  threshold that gates a pass. Closes the audit gap where the concepts
  store (1 entry, never validated) had no autonomous maintainer.
- Judge panel (`threadkeeper/tools/panel.py`, `convene_panel`) — fills the
  distill/dialectic promotion quorum with SPAWNED agents that vote
  independently, instead of waiting for a second human or lowering
  thresholds. Single-CLI installs never reached `vote_sum >= 2` (distill) or
  the dialectic tier thresholds, because there's one human and the system's
  own review-forks are discounted to 0.5 so they can't self-promote.
  `convene_panel(target_kind, target_id)` spawns N role-diverse children;
  each evaluates the target and casts one vote (and may vote against). The
  honesty guard is structural: a panel earns the full-weight `panel_vote`
  origin ONLY when adversarial (a skeptic is present, `PANEL_REQUIRE_SKEPTIC`);
  otherwise it runs discounted as `background_review`, so a rubber-stamp
  panel can't promote anything. The spawner grants the origin for the whole
  panel — no child self-elevates. Distill votes (raw per-cid sum) work by
  headcount; dialectic evidence (origin-discounted) is lifted to full weight
  by the new `panel_vote` entry in `EVIDENCE_DISCOUNT`. Knobs:
  `THREADKEEPER_PANEL_SIZE` (3), `PANEL_ROLES` (skeptic,critic,generator),
  `PANEL_REQUIRE_SKEPTIC` (on), `PANEL_VOTE_WEIGHT` (1.0), `PANEL_MODEL`,
  `PANEL_EFFORT`.

### Fixed

- `extract_recent` no longer re-harvests thread-keeper's own spawned-child
  sessions. Curator / panel / research children open with arbitrary task
  framing ("You are auditing…", "You are analyzing whether…", "Use the
  Write tool to…") that the prompt-prefix noise list didn't match, so their
  system prompts re-entered the dialog and became extract candidates — the
  dominant noise source (66 of 107 historical decisions, ~5% accept rate).
  extract_recent now also excludes any session whose cid is a
  `tasks.spawned_cid`, reusing the same provenance link as
  `ingest._is_spawned_child_session`. Kills the whole self-pollution class
  regardless of prompt wording.
- `search()` / `brief(query=...)` / `dialog_search` no longer choke on
  everyday punctuation. A query containing an FTS5 operator char
  (`-`, `?`, `/`, `(`, `:`, `*`) previously raised `fts_error` from `search()`
  and silently returned nothing from the brief/dialog FTS fallbacks (the
  no-embeddings / slim-child path, where FTS5 MATCH is the search backend).
  Queries are now sanitized via `helpers._fts_query` — each whitespace term
  is quoted as a phrase, so operators become literal while the tokenizer
  still splits and matches; pure-punctuation queries return `no_matches`
  instead of erroring. Found via end-to-end flow verification; regression
  test in `tests/test_search_fts_punctuation.py`.
- Spawned tasks now record their real `return_code` and get reaped. A new
  `_reap_finished_tasks` does a non-blocking `waitpid` on every tracked
  headless child, persisting both `ended_at` and the exit code (negative for
  signal-kills, e.g. `-9` for SIGKILL). Previously the `Popen` handle was
  dropped at spawn time and nothing ever waited on it, so `return_code`
  stayed NULL for every task and finished children lingered as "running"
  zombie rows. `tasks()` now shows `rc=<n>` for completed tasks.
- Passive skill-use detection now feeds tier promotion. The ingest scanner
  bumped only `use_count` and never `foreground_use_count`, and never
  recomputed tier — so every skill was frozen at `hypothesis` regardless of
  real usage. Both scan sites now route through a shared `_record_skill_use`
  that bumps `foreground_use_count` and recomputes the tier ladder
  (hypothesis → observed → validated) for genuine foreground sessions, while
  spawned review-fork child sessions (matched via `tasks.spawned_cid`) bump
  only the raw `use_count` — so the system observing its own behavior can't
  self-promote a skill (mirroring the dialectic evidence discount).

### Added

- `scripts/backfill_skill_tiers.py` — one-shot, idempotent backfill that
  recomputes `foreground_use_count` + tier for every skill from a transcript
  re-scan, iterating to a tier fixpoint. Dry-run by default; `--apply` writes.
- Probe daemon (`threadkeeper/probe_daemon.py`) — drives the self-test probe
  loop that was defined but never run, so `probe_results` / `reliability` were
  empty and the brief showed every weak-spot as `never_tested`. Each tick
  spawns one CONTEXT-FREE child to attempt a due probe (an isolated child is a
  clean capability measurement, uncontaminated by the parent conversation);
  the child writes only its raw answer and the PARENT grades it mechanically
  via `_grade_probe` — the child never sees the answer key, so it can't game
  the result. Only objective graders (regex/exact with a pattern) are driven;
  `manual` probes stay on the manual `run_probe` loop. Two-phase non-blocking
  (grade last tick's answer, then spawn the next), machine-wide single-flight,
  per-category cooldown. New knobs `THREADKEEPER_PROBE_INTERVAL_S` (default 0 =
  off; recommended 86400) and `THREADKEEPER_PROBE_COOLDOWN_S` (default 7d).

## v0.7.0 — 2026-05-27

### Changed

- **Default embedding backend is now fastembed / ONNX Runtime** instead of
  sentence-transformers / PyTorch. Same model
  (`paraphrase-multilingual-MiniLM-L12-v2`, 384-dim) and `vec0` schema, but no
  PyTorch: a model-loaded process drops from ~1.8 GB to ~670 MB physical
  footprint, and the install sheds ~650 MB (torch + transformers +
  scikit-learn + scipy).
- `THREADKEEPER_EMBED_BACKEND` selects the runtime (`onnx` default;
  `sentence-transformers` opt-in). The `semantic` extra now installs fastembed;
  the new `semantic-st` extra installs the legacy PyTorch backend.

### Added

- `tk-migrate-embeddings` — batched, resumable, idempotent CLI that recomputes
  stored embeddings with the active backend after a switch (both the BLOB
  column and the `vec0` mirror).
- `embed_backend` column on `notes` / `dialog_messages` recording which backend
  produced each stored vector (NULL = legacy).

### Fixed

- `config` is cheap to import again: backend availability is probed via
  `importlib.util.find_spec` rather than importing the heavy library at module
  load, so the embedding runtime (and its thread pools) load lazily on first use.

### Internal

- CI runs `pytest --forked` so each test is process-isolated. The suite's
  per-test package re-import otherwise accumulates native ONNX / tokenizer
  thread pools that can deadlock sqlite connection finalize.

## v0.6.2 — 2026-05-26

### Fixed

- Memory guard aggregate pressure handling is now single-coordinator across
  live MCP server processes. This prevents every open Codex/Claude session from
  independently emitting the same aggregate warn, queuing duplicate trim
  requests, and attempting the same idle-retirement plan.
- Aggregate warn/reclaim side effects now respect the guard cooldown globally,
  reducing repeated desktop warnings and repeated self-trim sweeps while total
  `threadkeeper.server` RSS remains above the aggregate threshold.

## v0.6.1 — 2026-05-26

### Fixed

- Aggregate memory retirement no longer terminates `threadkeeper.server`
  processes whose parent process is still alive by default. This prevents a
  newly-starting or idle-but-live MCP server with `heartbeat_age_s=None` from
  being killed mid-tool-call, which surfaced in clients as `Transport closed`
  on `brief()` / `context()`. Live-parent retirement now requires the explicit
  opt-in `THREADKEEPER_MEMORY_GUARD_RETIRE_LIVE=1`.

## v0.6.0 — 2026-05-26

### Added

- Thread-keeper server memory optimization:
  - `memory_guard` now watches aggregate RSS across all
    `threadkeeper.server` processes, not just per-process thresholds.
  - `memory_guard_reclaim(scope='self'|'all')` unloads the local embedding
    model, clears Python/import/line caches, asks PyTorch CUDA/MPS caches to
    empty when loaded, runs GC, and requests allocator pressure relief on
    supported platforms.
  - Cross-process `resource_controls` mailbox lets one MCP server ask peer
    servers to trim models/caches on their next guard tick.
  - Under aggregate memory pressure, stale non-self MCP servers can be
    retired toward `THREADKEEPER_MEMORY_GUARD_TARGET_SERVERS` instead of
    waiting for each individual process to hit the hard RSS limit.
- Shadow-review single-flight: shadow review now detects already-running
  shadow observer child tasks and skips spawning another evaluator until the
  current one ends.
- Spawned children are marked with `THREADKEEPER_SPAWNED_CHILD=1`; autonomous
  background daemons are gated to foreground parent processes so child agents
  cannot recursively start their own shadow/extract/curator/reviewer loops.
- New memory guard configuration:
  `THREADKEEPER_MEMORY_GUARD_AGG_WARN_MB`,
  `THREADKEEPER_MEMORY_GUARD_AGG_KILL_MB`,
  `THREADKEEPER_MEMORY_GUARD_RECLAIM_MB`,
  `THREADKEEPER_MEMORY_GUARD_TARGET_SERVERS`, and
  `THREADKEEPER_MEMORY_GUARD_RETIRE_IDLE_S`.
- Post-test release tagging workflow: successful `tests` runs on `main`
  now create the annotated `vX.Y.Z` tag from `pyproject.toml` and dispatch
  `publish.yml` on that tag ref. Manual tag publishing remains supported.
- Two hook-based safety nets for the thread lifecycle, wired by
  `thread-keeper-setup` (see [ARCHITECTURE.md → Hooks](docs/ARCHITECTURE.md)):
  - `tk-thread-nudge.sh` (UserPromptSubmit) — once per session, reminds you
    to `open_thread()` if none was opened yet, via non-blocking
    `additionalContext`. Backstops the "new substantive topic → open_thread"
    rule that previously nothing watched for.
  - `tk-session-end.sh` (Stop) — once per session, reminds you to
    `close_thread()` / `session_end()` when a thread was opened this session.
    Advisory `systemMessage`; throttled because `Stop` fires every turn.
  - `tk-status.sh` now writes a per-session `state/sess-<id>.opened` marker on
    `open_thread`, which both nudges read to suppress themselves once a thread
    is being tracked.

### Fixed

- Read-only MCP tool calls now refresh session heartbeat, preventing active
  sessions from looking idle to process-retirement heuristics.
- `thread-keeper-setup` now version-controls and installs `tk-task-gate.sh`
  (the spawn-vs-Task `PreToolUse` gate); it had been deployed out-of-band and
  was missing from the repo, so fresh installs lacked it.
- Synced the live `tk-brief.sh` `live=`/`peers=` counter fix back into the
  repo source — the deployed copy had drifted ahead of the tracked one.
- Memory/skill nudge counters no longer count bookkeeping events
  (`thread_hint_shown`, `shadow_review_pass`) as agent turns
  (`nudges._NONCOUNTING_KINDS`). The new open-thread nudge's
  `thread_hint_shown` marker was inflating the counter by one per session
  (firing nudges a turn early) and made `test_skill_nudge_soft_at_threshold`
  flaky against the shadow-review daemon's cursor mark.

## v0.5.3 — 2026-05-22

### Changed

- Skill materialization now syncs to every known/configured skills root,
  not only the primary Claude skills directory. `skill_manage` mirrors
  into Claude, Codex, existing `~/.agents/skills/`, extra roots from
  `THREADKEEPER_EXTRA_SKILLS_DIRS`, and the canonical
  `~/.threadkeeper/skills/` mirror. `mark_skill_materialized(skill_path=...)`
  now also imports an externally-created skill directory and mirrors it
  immediately, so agents no longer have to manually copy a new skill across
  CLI homes after a build.

## v0.5.2 — 2026-05-20

### Fixed

- `publish.yml` step names that contain inline colons (e.g.
  `Create GitHub Release (fallback: auto-generated notes)`) are now
  quoted as YAML scalars. The unquoted form crashed YAML parsing at
  load time, which is why v0.5.1 left a tag on GitHub but no PyPI
  upload and no Release entry — the tag-triggered workflow never even
  started running. v0.5.2 ships the same content v0.5.1 was supposed
  to.

## v0.5.1 — 2026-05-20 (broken release)

Tag exists but no artifacts on PyPI or GitHub Releases. The
publish.yml change in this commit had a YAML syntax error (unquoted
colon inside a step `name:`) that prevented the workflow from
loading. Superseded by v0.5.2.

### CI (shipped in v0.5.2)

- `publish.yml` now also creates a GitHub Release entry on tag push
  (after the PyPI upload completes). Notes are pulled from the
  matching `## vX.Y.Z` section of `CHANGELOG.md`; falls back to
  `--generate-notes` if the section is missing. dist artifacts are
  attached to the release for direct download. Closes the gap where
  v0.4.1 had a tag but no Release entry; future tags self-document.

## v0.5.0 — 2026-05-20

### Features

- **Dialectic tier promotion + source-weighted evidence**
  ([`b30f018`](https://github.com/po4erk91/thread-keeper/commit/b30f018)).
  Each claim in the dialectic user model now carries a discrete
  `tier ∈ {hypothesis, observed, validated, disputed}` on top of the
  continuous confidence band. Tier is the action-gating signal:
  validated = agent defaults to it (★ in brief); observed = agent
  references and may mention (·); hypothesis = active probe surfaced
  in a new `currently_testing` brief block.
  Evidence rows are stored with `weight = base_weight × discount(
  WRITE_ORIGIN)` — foreground=1.0, shadow/background/candidate/curator
  review-forks=0.5. Structural defence against self-confirmation loops
  where a claim surfaced in `brief()` gets "re-observed" by a review-
  fork reading the same dialog. Promotion/demotion fires as discrete
  events (`tier_promoted` / `tier_demoted`) with timestamps for an
  auditable trail.
- **Skill tier**: parallel state machine on `skill_usage`. Only
  foreground 'use' counter bumps drive promotion; `wrong` outcomes
  demote. Curator never archives validated tier and ages hypothesis at
  half the configured window.
- **`validate_threads` MCP tool**: heuristic triage of stale active
  threads with four categories (no_notes_old / shipped / dropped_open_q
  / stale_idle). Defaults to `dry_run=True`.
- 34 new tests covering the above (19 dialectic-tier, 15 skill-tier).
  Full suite at 495 passed / 1 skipped.

### Docs

- README + `docs/ARCHITECTURE.md` fully resynced with code state
  ([`21f8fad`](https://github.com/po4erk91/thread-keeper/commit/21f8fad),
  [`2369bcb`](https://github.com/po4erk91/thread-keeper/commit/2369bcb)):
  tool count 83 → 89, test count 412 → 495, MCP module table corrected
  (added `lessons` / `candidate_reviewer` / `curator` rows; `tag_signal`
  moved from `style` to `correlation`; `neighbors` moved from
  `correlation` to `graph`; removed gone `task_kill`). README also
  fixes: loop count "four" → "five", removed never-existed `clarifying`
  evidence kind, `THREADKEEPER_INGEST_INTERVAL_S` default 30 → 3.
- CONTRIBUTING.md "Releases" section now documents the manual
  bump-on-commit flow.

### Build / CI

- Initial `python-semantic-release` integration attempted and rolled
  back — see CONTRIBUTING.md "Releases" for the current manual flow.

## v0.4.1 — 2026-05-16

Tagged but never released. See `git log v0.4.0..v0.4.1` for the
intermediate changes.

## v0.4.0 — 2026-05-16

Hermes-borrow learning loops + multi-CLI mirror + PyPI initial.
See https://github.com/po4erk91/thread-keeper/releases/tag/v0.4.0

## v0.3.0 — 2026-05-14

CLI-agnostic learning loop.
See https://github.com/po4erk91/thread-keeper/releases/tag/v0.3.0

## v0.2.0 — 2026-05-14

Initial public release.
See https://github.com/po4erk91/thread-keeper/releases/tag/v0.2.0
