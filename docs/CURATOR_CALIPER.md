# Caliper for Curator

Caliper measures whether a skill helps Codex complete a task. Curator's
independent verifier builds cases from the skill's purpose and runs them without the skill and with
the current skill. It can also test an exact proposed replacement. It
keeps these checks separate from `skill_validate`'s format and mirror checks.

Without this setup Curator still works: its verifier decides promotions and
skill repairs by reading the lessons, skills and cited sources, and no
proposal waits for a benchmark.

## Enable it

Build the isolated runtime from this checkout and sign Caliper in to your
ChatGPT subscription in a separate private directory.

```sh
docker build -f docker/caliper.Dockerfile -t threadkeeper-caliper .
caliper_dir="$HOME/.threadkeeper/caliper"
install -d -m 700 "$caliper_dir" "$caliper_dir/auth"
XDG_CONFIG_HOME="$caliper_dir/auth" CALIPER_TELEMETRY_DISABLED=1 \
  uvx --from caliper-eval caliper login chatgpt
chmod 700 "$caliper_dir/auth/caliper"
```

Set `THREADKEEPER_CURATOR_CALIPER_DIR` to that absolute directory in
ThreadKeeper's configuration. Set `THREADKEEPER_CURATOR_CALIPER_MODEL`
to the exact Codex model you want to use from that subscription. The model
must work with Caliper's signed-in Codex runner. The regular Curator pass
selects managed skills for verification. Advisory passes continue to produce
reports only.

The runner mounts the dedicated Caliper session, staged skill and cases, and
a temporary results directory. Codex runs as an unprivileged user inside
the container. It has its attempt workspace and a short-lived subscription
token. The live ThreadKeeper database, installed skills, checkout, and personal
Codex settings are outside the container. Keep suite prompts, fixtures and
skill content suitable for the model provider. The cases below use synthetic data.
The container allows six concurrent attempts within 2 GiB of memory and a
512-process/thread limit, which includes Codex runtime worker threads.
Each attempt has 75 seconds; one comparison arm is stopped after 285 seconds.

## Require real tasks before publication

After setting up the model, container and login above, set
`THREADKEEPER_SKILL_HISTORY_GATE=1` in the host configuration. Starting
with the next write, every production skill needs evidence of improvement.
This option is independent of `THREADKEEPER_SKILL_VALUE_CHECK`, which
allows Curator to retire existing skills during a later review.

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

Allow several minutes and subscription quota for each revision. Filtering
cannot guarantee removal of all private content. Enable only where sending
these requests and skill files to the configured provider is permitted.
Missing tasks, unavailable Caliper, a busy runner, invalid results or
changed files during the test block publication. Resolve the cause and
submit the change again. A refusal does not remove a previous version.

## Where Curator review scenarios come from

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
builds deterministic file checks from those values. The original note or
message is kept out of the Caliper scenario inputs. A skill stays unscored
for that behavioural check if the source cannot support distinct cases.

Curator proposes a check for eligible managed skills and runs a bounded
number per pass, prioritising skills that have waited longest. Each arm runs
the same cases three times. A repair requires a
passing replacement on every attempt and evidence that Codex loaded it.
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
