## Release — Dev → Main

> **PR title must be**: `release: vX.Y.Z` or `chore(release): vX.Y.Z`

## Release Version

Version: `v`<!-- e.g. 1.2.0 -->

## What's Included

<!-- Summary of all changes since last release. Link to dev commits or milestone. -->

## Pre-Release Checklist

### Code Quality
- [ ] All CI checks pass on `dev` branch
- [ ] Full test suite passes including E2E (`pytest tests/`)
- [ ] Coverage ≥ 70%
- [ ] No ruff or black violations

### Security
- [ ] Bandit SAST passes with no HIGH severity findings
- [ ] `safety check` passes — no known CVEs in dependencies
- [ ] No secrets or credentials in codebase (`git log --all -S "sk-"`)
- [ ] PII redaction verified in audit log output

### Functionality
- [ ] Demo scenarios 1–5 verified (`python demo/demo_runner.py`)
- [ ] Docker image builds and smoke test passes
- [ ] HITL approval/rejection flow tested end-to-end
- [ ] Sandbox execution engine tested (`SANDBOX_MODE=dry_run`)

### Documentation
- [ ] `README.md` updated if API or setup changed
- [ ] `CHANGELOG.md` updated with this release's changes
- [ ] `docs/` updated for any architectural changes

## Breaking Changes

- [ ] No breaking changes
- [ ] Breaking changes (describe below):

<!-- If breaking: what changes, migration steps -->

## Rollback Plan

<!-- How to revert if this release causes issues in production -->
1. `git revert` the merge commit on `main`
2. Re-deploy previous Docker image tag

## Post-Deploy Verification

- [ ] `GET /health` returns `200`
- [ ] `GET /metrics` returns expected counters
- [ ] Test alert ingestion: `POST /api/v1/alert`
