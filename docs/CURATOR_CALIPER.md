# Skill checks with Caliper

ThreadKeeper checks new skills and updates by default. Each revision has
to improve answers to at least one real past request and make none worse.
The check applies on new installs and upgrades. A failed check keeps the
current version. It never deletes an existing skill.

## Use your existing login

Caliper is included with ThreadKeeper. Run `thread-keeper-setup --dry-run`
to see which client is signed in. If needed, install a current Codex CLI
or Claude Code on the machine running ThreadKeeper and run `codex login`
or `claude auth login` as the same user. You can continue using memory
while publishing is blocked. No separate Caliper login or Docker image is
needed. Old Caliper credentials are left untouched.

ThreadKeeper checks the active client first. If it cannot identify one, it
tries Codex first. It can select the other signed-in client before the run
if the memory sharing policy allows it. To pin an exact model, set
`THREADKEEPER_CURATOR_CALIPER_MODEL`. IDs beginning with `claude-` select
Claude Code. Other IDs select Codex. A pin prevents fallback. A run never
switches accounts to retry a low score. A different model, client or CLI
version between steps invalidates the comparison.

The CLI manages its own login. The test runs in a temporary directory.
ThreadKeeper sends the model text through standard input. It disables
the host skill list and limits tool access. It does not copy tokens into
the test, run skill scripts or use a personal Caliper credential store.
The comparison supplies the skill text explicitly. It measures the effect
of loading a skill, not how often a client would discover it on its own.

## Require real tasks before publication

`THREADKEEPER_SKILL_HISTORY_GATE` defaults to `1`. Set it to `0` to opt out
if this account must not send requests to a provider. The active history
scope and `THREADKEEPER_MEMORY_EGRESS` policy still apply. The separate
`THREADKEEPER_SKILL_VALUE_CHECK` option for retiring existing skills stays off
by default.

The check runs before a production create, change to the main file or
support files, restore, import or explicit republication. A proposal is
checked when applied. The same rule covers Curator promotions and direct
writes, including forced writes. Hidden test fixtures stay outside the
production library. Existing installations are left in place. Copying an
unchanged approved revision to its mirrors needs no second comparison.
ThreadKeeper cannot intercept edits made directly by other programs.

1. The server searches visible user messages. A `source=dialog:<uuid>`
   and `evidence_sessions` give it starting points. It filters out tool
   output, internal sessions and sensitive patterns. The model receives
   the skill description and up to ten candidate requests to select one or
   two relevant tasks that can be answered offline. It returns indices and
   three criteria per task. The server takes the actual request text from
   the selected records. It never substitutes generated scenarios.
2. Caliper replays each request three times without the skill and three
   times with the staged files, using the same model and command-line
   version. Every attempt must finish and show the expected skill loading.
   The test compares proposed answers and procedures. It does not repeat
   the original actions against live services.
3. A grader sees the request, frozen criteria and six anonymous answers in
   three orders. Each criterion earns one point by majority vote. A task
   has up to nine points per side. At least one task must improve and
   none may score lower. Results in the private `publication/` directory
   record hashes, scores and votes. Temporary inputs and answers are
   cleaned up after the run. A receipt cannot authorize another write.

A full run uses 10 model calls for one request or 19 for two. Allow several
minutes and enough quota. Filtering cannot guarantee removal of all private
content. The provider receives selected requests and the skill files.
The runner accepts UTF-8 text bundles up to 100,000 characters as JSON.
A suspected credential in a skill or support file blocks the check before
any paid request. Review the files if you see `possible_secret_in_skill`.
Receipts default to `<database directory>/caliper/publication/`.
Missing tasks, unavailable Caliper, a busy runner, invalid results or
changed files during the test block publication. Resolve the cause and
submit the change again. A refusal does not remove a previous version.

## Where Curator review scenarios come from

These additional reviews are optional. Set `THREADKEEPER_CURATOR_CALIPER_DIR`
to a private directory to enable them and store publication receipts there.
They use the same CLI login. They are separate from the real tasks required
for publication.

Curator uses the recorded reason the skill was created or added when it can
find one. A skill created via ThreadKeeper can link to a source note, user
quote or user message. You can record the reason for adding an imported skill
in its frontmatter metadata. Use a short description that is safe to share
with the model provider.

```yaml
metadata:
  threadkeeper-eval-context: >-
    I added this skill to route incoming requests. Open requests go to the
    active queue, closed requests stay in the archive, and drafts stay private.
    Requests with no status need a separate review.
```

When there is no recorded reason, Curator infers a plausible user task from
the skill's trigger and instructions. The report and snapshot label that
use case as inferred.

Curator creates five or six cases and ties each to a passage in the recorded
context or the skill itself. At least three cases must represent mutually
exclusive values of one decision condition. For the example above, a request can be open, closed or
draft. The remaining cases can cover missing status and a batch of requests.
Curator writes synthetic fixtures and exact expected outcomes. ThreadKeeper
compares the returned text with the expected answer. The original note or
message is kept out of the Caliper scenario inputs. A skill stays unscored
for that behavioural check if the source cannot support distinct cases.

Curator proposes a check for eligible managed skills and runs a bounded
number per pass, prioritising skills that have waited longest. Each arm runs
the same cases three times. A repair requires a
passing replacement on every attempt and evidence that the runner supplied it.
Standalone removal requires the baseline to pass every case, the loaded
current skill to fail every case, and any attempted repair to fail every case.
The verifier also checks for unique value and a viable repair before removing
anything. Unavailable sources, mixed results and runtime failures do not authorize
a change. Pinned entries and existing recovery rules still apply.

The verifier records the outcome in its report. The pass snapshot retains
the synthetic cases, case counts, activation counts and fingerprints so an
edit or removal uses the same context, scenarios and skill revision.

## Usefulness scores and rule-only retirement

Curator scores usefulness for the user on a scale from 1 to 10. A score of 1
means the skill adds no standalone value. A score of 2 means a single useful
rule belongs in a lesson. Scores of 3–4 reflect limited benefit, 5–6 reflect
a narrow recurring use, 7–8 reflect reliable improvement, and 9–10 reflect
substantial, repeated benefit on important work. The report includes a short
reason for the score and leaves the score open if required checks are missing.

For scores of 1 or 2, the independent verifier can retire a skill that has
only a rule and no workflow or support files. It first checks that a retained
lesson contains the complete rule. When Caliper is enabled, the verifier
also needs a result that supports removal or shows that
every case passed with and without the loaded skill. The usual protection,
snapshot, and recovery checks still apply.

Call `skill_deletion_log()` to see the date, score, reason, retained lesson,
and recovery reference for each recorded rule-only retirement. Filter with
`name` when you want the history of one skill. The log uses ThreadKeeper's
normal event retention. Recovery copies follow Curator's trash retention.
