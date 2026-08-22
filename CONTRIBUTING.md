# Contributing

## Branch Strategy

```
main          ← production, protected, release-only
  └── dev     ← integration branch, protected
        └── feature/*, fix/*, chore/*, docs/*, test/*, refactor/*
```

- All work happens on feature branches cut from `dev`
- Feature branches merge into `dev` via PR
- `dev` merges into `main` via release PR only

## Branch Naming

```
<type>/<short-slug>

feature/sandbox-timeout-handling
fix/hitl-slack-null-payload
chore/bump-langgraph-0.3
docs/update-architecture-mcp
test/add-e2e-approval-flow
refactor/diagnostics-agent-loop
```

## Commit Messages — Conventional Commits

```
<type>(<scope>): <description>

feat(agents): add retry logic to diagnostics agent
fix(api): handle null severity in alert payload
chore(deps): bump chromadb to 0.6.0
test(sandbox): add orphan recovery edge cases
docs(workflow): document HITL gate interrupt mechanics
```

Types: `feat`, `fix`, `chore`, `docs`, `test`, `refactor`, `perf`, `ci`, `build`, `revert`

## PR Titles

PR titles must follow Conventional Commits format — they are validated by CI.

- Feature → Dev: `feat(scope): description`
- Dev → Main: `release: vX.Y.Z`

## Opening a PR

### Feature → Dev

1. Cut branch from `dev`: `git checkout -b feature/my-feature dev`
2. Make changes, write tests
3. Run locally: `pytest tests/ --ignore=tests/test_workflow_integration.py`
4. Push and open PR targeting `dev`
5. Use the [feature_to_dev template](.github/PULL_REQUEST_TEMPLATE/feature_to_dev.md)

Required CI checks (all must pass):
- Lint & Format (ruff + black)
- Unit & Integration Tests
- Security Scan (bandit + safety)
- Validate PR Metadata

### Dev → Main (Release)

1. Ensure `dev` CI is green
2. Update `CHANGELOG.md`
3. Open PR from `dev` → `main`
4. Use the [dev_to_main template](.github/PULL_REQUEST_TEMPLATE/dev_to_main.md)
5. PR title: `release: vX.Y.Z`

Required CI checks (all must pass):
- Lint & Format
- Full Test Suite incl. E2E (coverage ≥ 70%)
- Security Gate (bandit strict + safety)
- Docker Build Validation
- Validate PR — Dev → Main

## Local Setup

```bash
cd ai-incident-commander-agent
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # add OPENAI_API_KEY
```

## Running Tests

```bash
# Fast (excludes E2E)
pytest tests/ --ignore=tests/test_workflow_integration.py -q

# Full suite
pytest tests/ -v --tb=short

# With coverage
pytest tests/ --cov=. --cov-report=html
```

## Safety Rules

- Never commit `.env`, API keys, or secrets — `.gitignore` and CI both enforce this
- Never modify `guardrails/safety.py` or `execution/engine.py` allowlists without a security review
- All new execution paths must write to the audit log
- HITL gate must remain in place for all mutative actions

## Code Style

- Formatter: `black` (line length 88)
- Linter: `ruff`
- Run before pushing: `black . && ruff check .`
