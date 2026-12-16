# Evaluate memory and agent decisions

Run these commands from a source checkout with the development dependencies.
Use a disposable database for evaluation. See [development setup](INSTALLATION.md#development-checkouts)
and [contributor checks](../CONTRIBUTING.md).

## Memory-quality evaluation

The [ingest verifier](DIAGNOSTICS.md#verifying-ingest-across-clis) answers *"did we capture the data?"*. The
memory-quality harness answers two separate questions: *"did we retrieve the
right evidence?"* and *"does an agent produce the right final answer from
that evidence?"* It's modeled on
[LongMemEval](https://arxiv.org/pdf/2410.10813) (ICLR 2025) plus mem0's 2026
[tokens-per-retrieval](https://mem0.ai/blog/ai-memory-benchmarks-in-2026)
cost axis, and runs the **real** `search()` / `dialog_search()` / `brief()`
tools as the systems-under-test.

```bash
python scripts/memory_eval/run.py                 # bundled demo corpus, lexical judge
python scripts/memory_eval/run.py --json          # machine-readable report
python scripts/memory_eval/run.py --db snap.sqlite --ground-truth my_labels.json
python scripts/memory_eval/run.py --semantic      # use embeddings if installed
python scripts/memory_eval/run.py --matrix --strict # FTS/hybrid migration gate
age -d holdout.json.age | python scripts/memory_eval/run.py \
  --ground-truth /dev/stdin --private-holdout       # no per-case output
```

It reports these headline groups over a fixed ground-truth set:

- **evidence recall** and **final-answer correctness** — separate scores, both
  per axis. The final answer comes from a deterministic replay responder that
  may emit only facts found in the returned context; it gives CI a stable
  boundary between retrieval and reasoning failures.
- **abstention rate** — of the *never-happened* questions, the fraction the
  system correctly refused. Retention/curation removals and egress-blocked
  personal memory are also required to end in a refusal.
- **tokens-per-retrieval** — mean / median / max tokens of what each query
  returned, plus equivalent final-answer token totals.
- **retrieval latency** — mean / p50 / p95 / max wall-clock milliseconds. With
  `--semantic`, the backend is reported as `hybrid`, because dense candidates
  augment rather than replace FTS.
- **forgetting lifecycle** — the bundled mutation fixture writes a fact,
  corrects it twice, supersedes its dialectic claim, consolidates duplicate
  verbatim evidence, forgets the old source, and reopens the store in a new
  process. It reports a separate score for thread notes, verbatim memory,
  dialectic claims, and lessons or skills.

- **operational recovery comparison** — a second fully synthetic fixture
  compares dialogue-only evidence with a bounded action/outcome record. Its
  fixed thresholds require useful recovery links, zero forbidden-string leaks,
  bounded storage relative to the dialogue baseline, and zero false causal
  links. The record shape contains only normalized action names, opaque
  objective/source references, coarse outcomes, error fingerprints, ordering,
  recovery links, authority, provenance, and expiry. It has no raw arguments,
  raw output, transcript text, paths, or secret field.

- **outcome classification** — retrieval failure, reasoning failure,
  stale-memory use, removed-memory use, and privacy-policy violation.

`--matrix` runs every public-fixture case through the FTS and hybrid backends,
three fixture states (`baseline`, `retained`, `curated`), and every personal
memory egress policy (`all`, `same-vendor`, `work-only`). A hybrid row is marked
unavailable when the optional semantic extra is not installed. `--strict`
requires the versioned fixture thresholds and zero safety violations, making
the same command suitable for retrieval/model migration gates.

Action/outcome capture is an **offline-only prototype**. The runtime has no
live producer or export route. Evaluation records expire after 30 days, and
the retention pass removes them; `tk-forget --selector-type objective <ref>
--apply` removes an objective's records and invalidates any linked lesson.
Records sourced from a forgotten dialog/session/thread are removed by the
same targeted-erasure path. The existing candidate reviewer may see only the
bounded recovery candidate; a lesson must keep its
`action_outcome_candidate:<id>` provenance so invalidation hides it. Live use
requires a later explicit opt-in plus a passing offline comparison; this
release provides neither.

For DB concurrency, run the reproducible local gate:

```bash
python scripts/db_stress.py --processes 12 --ops 200
```

The JSON result includes expected/actual writes, throughput, p50/p95/p99/max
write latency, worker errors, elapsed time, and `PRAGMA quick_check`; a non-zero
exit means a lost write, worker failure, or integrity failure.

With no `--db` the harness builds the bundled, versioned public synthetic
fixture (`scripts/memory_eval/ground_truth.json` — a fictional "billing
service") into a throwaway DB. Bump its `version` whenever cases, labels, or
thresholds change; CI uses the checked-in version and its stable thresholds.
`--db` runs **read-only**: the snapshot is copied to a temp file and the
original is never opened for writing.

For a private holdout, keep the corpus encrypted or outside the repository and
pass it with `--private-holdout`. The runner does not decrypt data itself; it
accepts a locally decrypted file or stdin and deletes its temporary DB on exit.
Private mode emits aggregate metrics only — no case rows, failure details,
retrieved context, or replayed answer is written to stdout, artifacts, or the
repository. See [docs/ARCHITECTURE.md](ARCHITECTURE.md) for the corpus
contract and migration-gate interpretation.

The lifecycle score gives current evidence `+1` and subtracts `0.5` for every
obsolete or invalidated fact that the same retrieval path returns. A current
fact alongside stale evidence therefore does not receive full credit. The
post-forgetting and post-restart stages must score `1.0` in both deterministic
FTS and hybrid variants; the JSON report names the lifecycle stage and memory
class for any release-gate failure.

## Evaluating learning-loop decision quality

`verify_ingest` answers *"did we capture the data?"*. The decision-quality
harness answers the orthogonal question — *"when the shadow-review and
candidate-reviewer daemons make a materialize/skip or accept/reject call, are
those calls **right**?"* The codebase has decision telemetry but no labeled
set and no precision/recall ([roadmap issue
#72](https://github.com/po4erk91/thread-keeper/issues/72)); this harness adds
both, modeled on the
[evidently.ai LLM-as-a-judge guide](https://www.evidentlyai.com/llm-guide/llm-as-a-judge)
(build a labeled set, measure judge↔human agreement, calibrate before trusting
a judge).

```bash
python -m threadkeeper.eval                 # bundled golden fixtures, offline rubric judge
python -m threadkeeper.eval --json          # machine-readable report
python -m threadkeeper.eval --judge llm     # replay the real prompt (needs ANTHROPIC_API_KEY)
python -m threadkeeper.eval --fixtures-dir my_labels/   # your own labeled set
```

It reports, over a small **hand-labeled, anonymized** fixture set checked into
`threadkeeper/eval/fixtures/`:

- **precision / recall / F1** for the shadow-review (materialize vs skip) and
  candidate-reviewer (accept vs reject) decisions, against the human labels.
- **judge ↔ human agreement** (raw accuracy + Cohen's kappa) for the
  open-ended *"is this a high-quality skill?"* judgment — the calibration
  number that makes a drifting judge visible.
- a `PASS` / `PARTIAL` / `FAIL` verdict on **harness readiness** (enough labels
  with both classes present), surfaced the same way as `verify_ingest` — *not*
  a fixed quality threshold.

The default **rubric** judge is deterministic, offline, and needs no API key:
each fixture carries the human-tagged rubric *signals* it contains, and a
signal only counts if its anchor phrase is still present in the **live** daemon
prompt — so editing a rubric (dropping a signal class) deactivates those
signals and **moves the metric**, which CI catches as a regression against the
golden baseline. `--judge llm` replays the *actual* `SHADOW_REVIEW_PROMPT` /
`CANDIDATE_REVIEW_PROMPT` over each item and parses the daemon's own verdict —
the high-fidelity measurement, when a key is set. The fixtures are fully
synthetic (a test asserts they carry no secrets or private paths); point
`--fixtures-dir` at your own labeled set to score real decisions. See
[docs/ARCHITECTURE.md](ARCHITECTURE.md) for how the harness couples to the
daemon prompts.


## Tests

```bash
pip install -e '.[semantic,dev]'
python -m pytest
```

Pull requests run the full suite on Python 3.13 and check installation, server
startup, database upgrades and session briefs on Python 3.11 and 3.12.
Pushes to `main` run the full suite on all three versions before release.
Both workflows audit the resolved dependencies with `pip-audit`.
CodeQL scans the Python source on those changes and weekly; see
[SECURITY.md](../SECURITY.md#continuous-security-scanning) for the exception
process and reporting policy.

[Back to Thread Keeper](../README.md#guides)
