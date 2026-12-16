# Releasing thread-keeper

After tests pass on `main`, `release-tag.yml` tags the tested commit and
starts `publish.yml`. The workflow checks the tag, version, changelog and
README before building the packages. It accepts a verified maintainer
signature or an annotated workflow tag on a merged commit sent by the
release workflow. Upload through the `pypi` environment is automatic.

PyPI upload uses Trusted Publisher OIDC — no PyPI API token is stored in the
repository. The publish job explicitly uploads PyPI digital attestations
(`attestations: true`), which is what the packaged auto-updater verifies before
running future `pip install --upgrade` self-updates.

## One-time setup

You need to do this **once**, before the first release.

### 1. PyPI trusted publisher

1. Sign in at <https://pypi.org/manage/account/publishing/>.
2. Click **Add a new pending publisher**.
3. Fill in:
   - **PyPI Project Name**: `threadkeeper`
   - **Owner**: `po4erk91`
   - **Repository name**: `thread-keeper`
   - **Workflow filename**: `publish.yml`
   - **Environment name**: `pypi`
4. Save. The first successful publish from GitHub Actions will create
   the project on PyPI and convert the pending publisher to active.

### 2. GitHub environment

Create the `pypi` environment under Settings → Environments. Allow the
release tags and leave required reviewers unset for automatic publication.
You can inspect the live rules with

```bash
gh api repos/po4erk91/thread-keeper/environments/pypi --jq '.protection_rules'
```

A `required_reviewers` rule would pause every deployment for manual approval.

### 3. Verify locally before tagging (optional)

```bash
pip install build twine
python -m build
twine check dist/*
```

Both `dist/threadkeeper-X.Y.Z-py3-none-any.whl` and
`dist/threadkeeper-X.Y.Z.tar.gz` should report `PASSED`. Don't `twine
upload` manually — let the workflow do it so the publish trail stays
on GitHub.

## Per-release flow

```bash
# 1. Bump version in pyproject.toml on a normal PR branch
$EDITOR pyproject.toml         # version = "0.4.0" → "0.4.1"

# 2. Bump the Dockerfile Glama-eval pin to the same version
$EDITOR Dockerfile              # threadkeeper==0.4.0 → threadkeeper==0.4.1

# 3. Bump both server.json version fields to the same value
$EDITOR server.json

# 4. Add a matching CHANGELOG section: ## v0.4.1 — YYYY-MM-DD
$EDITOR CHANGELOG.md
# Start with one short bullet about the change users will notice.
# Review the quickstart, support table, settings, links and affected guides.
python scripts/update_readme.py
python scripts/update_readme.py --check
# Regenerate the portable plugin as described below.

# 5. Review the draft MCP standards watchlist. Open each upstream tracker link
#    in docs/ARCHITECTURE.md; if any entry is accepted/final, open a separate
#    scoped compatibility-review issue. Do not copy a draft wire format here.

# 6. Commit, open a PR, and merge it to main after tests pass
git commit -am "release: 0.4.1"
```

The workflows then:

1. Run the full test matrix on `main`, including the pinned official MCP
   conformance requirement sets for `2025-11-25` and `2026-07-28`. They use a
   loopback-only test transport backed by the production stdio registry; each
   version has an expected-failures baseline that fails if an entry becomes
   stale.
2. Check that the unreleased `vX.Y.Z` has a matching changelog section
   (a bump without notes is a warning, not a tag)
3. Create the annotated `vX.Y.Z` tag on the tested commit and dispatch
   `publish.yml` on it
4. Verify the tag ref, its shape (annotated bot tag on a `main` commit,
   or a verified signed tag), and that it matches `pyproject.toml` and
   `CHANGELOG.md`
5. Build sdist + wheel (`python -m build`) and run `twine check dist/*`
6. Upload the packages automatically through the `pypi` environment.
7. Create a GitHub Release from the matching changelog section.

Confirm the version and files on PyPI and GitHub Releases after publication.

### Manual signed-tag path (backfill / override)

A maintainer-signed annotated tag still publishes directly through the
same workflow — use it to backfill a historical version or to release
without the auto-tag flow:

```bash
git fetch origin main --tags
git tag -s v0.4.1 origin/main -m "release: v0.4.1"
git push origin refs/tags/v0.4.1
```

The push-triggered run verifies the signature before upload.

### Manual re-run

If a signed tag already exists and a publish run failed after authorization,
re-run the workflow against the tag ref:

```bash
gh workflow run publish.yml --ref v0.4.1
```

The re-run checks the tag again before upload.

## Versioning

Semantic versioning, conservative bumps:

- **PATCH** (`0.4.0` → `0.4.1`) — bugfixes, doc tweaks, internal
  refactors, prompt-tuning, calibration. No new MCP tools, no removed
  ones, no breaking config changes.
- **MINOR** (`0.4.0` → `0.5.0`) — new MCP tools, new env knobs, new
  daemons, new adapters, new prompt variants. Backwards compatible.
- **MAJOR** (`0.4.0` → `1.0.0`) — a ground-up replacement or breaking
  new implementation: incompatible MCP tool signatures, removed tools,
  schema migrations that require manual intervention, or removed env knobs.
  Major means the next major even while the project is in 0.x.

## Yank / re-release

If a release ships broken, **don't try to overwrite**. PyPI rejects
re-uploads of an existing version. Instead:

```bash
# Bump patch + commit; then publish with the signed-tag flow above
$EDITOR pyproject.toml         # 0.4.1 → 0.4.2
git commit -am "release: 0.4.2 (yank 0.4.1)"
```

Then yank 0.4.1 via PyPI UI:
<https://pypi.org/manage/project/threadkeeper/release/0.4.1/> →
"Options" → "Yank release". Yanked versions stay installable for
people who pin them but are hidden from `pip install threadkeeper`.

## Pre-releases

Tag with PEP 440 suffix to publish to PyPI as a pre-release that
`pip install threadkeeper` skips by default:

```bash
git tag -s v0.5.0a1 -m "release: v0.5.0a1"      # alpha
git tag -s v0.5.0b1 -m "release: v0.5.0b1"      # beta
git tag -s v0.5.0rc1 -m "release: v0.5.0rc1"    # release candidate
```

Users opt in via `pip install --pre threadkeeper`.

## Portable Agent Plugins bundle

Every release also ships `thread-keeper-agent-plugin-vX.Y.Z.zip` as a GitHub
Release asset. The Python wheel and sdist include the same directory under
`threadkeeper/assets/agent-plugin/`. This is separate from the MCP Registry's
`server.json`, whose version must still match the Python release.

After changing the version, shared setup metadata or lifecycle guidance,
regenerate the bundle in the same PR:

```bash
python -m pip install -e '.[dev]'
python -m threadkeeper.agent_plugin
python scripts/validate_agent_plugin.py --published
python -m pytest tests/test_agent_plugin.py tests/test_setup.py
```

Commit the generated manifests and bootstrap skill. CI rejects missing,
stale or extra bundle files, schema differences and installer parity failures.
Offline tests use pinned copies of the published Agent Plugins 1.0.0 schemas.
The package-content test builds the sdist and its wheel in a clean source copy,
checks the bundled files, then exports the plugin from an isolated wheel
installation. `publish.yml` validates the published schemas again and builds
the zip before the existing protected PyPI upload. The zip stays in its own
artifact directory so PyPI receives only Python distributions. The GitHub
Release attaches both after the protected publish job succeeds.
