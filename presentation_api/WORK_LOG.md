# Implementation Ledger

## Scoped Store Selection Plan (2026-12-04)

Spec: current approved user handoff. Implement inline in the existing checkout;
write only `presentation_api/**`, preserving all prior untracked work. No commits,
pushes, main presentation DB access, service lifecycle operations or worker/bots.

- [x] RED/GREEN registry and HTTP selection: add `002_store_registry.sql` and
  `registry.py`; expose root-scoped listing and resolve only registered public IDs
  before using the existing `PresentationStore`. Keep store CAS/seed code intact.
- [x] RED/GREEN `manage register-store`: require root/store/workspace/name, retain
  both workspace FKs, allow same-binding retries/name updates, reject rebinding
  atomically (including races). Root ID is reserved for its own workspace.
- [x] RED/GREEN CLI file budget: 32 MiB for seed/refresh only, HTTP remains 8 MiB.
  Add gzip response middleware without moving or weakening the request guard.
- [x] Verify the presentation suite against only `test_database_url` loaded from
  external LOCALAPPDATA config, with no secret output; compile and review scope.
  Exclude the existing HTTP process-restart test because services must not start.
- [x] Document registry fallback, safe registration, HTTP selection and budgets.

Rulings: keep the root selectable/listed even before registration (fallback name
is its ID); registration may update its name but cannot redirect it. Duplicate or
empty store selectors fail closed with 404, never choose an arbitrary workspace.
The requested public IDs are deployment examples, not hardcoded global rows;
tests use disposable UUID workspaces. No live stores will be registered here.
Plan/ledger stays here rather than root docs to honor the explicit write scope.

Verification/results:
- Baseline: 104 passed, 1 intentionally deselected (HTTP process restart).
- RED: 5 expected scoped-list/unknown-selector/duplicate-selector/registration/
  gzip failures, then 3 expected failures for two 32 MiB CLI acceptance cases and
  migration version 2. These ran against genuine PostgreSQL before implementation.
- GREEN: targeted store/file-budget tests 23 passed. Final command using
  `.venv-test/Scripts/python.exe -m pytest presentation_api/tests -q --tb=short
  -p no:cacheprovider -k 'not test_http_restart_persists_committed_state'`:
  130 passed, 1 deselected, 1 existing Starlette/AnyIO deprecation warning.
- Test URL came only from external LOCALAPPDATA local-config.json's
  `test_database_url`; no secrets were printed. No main presentation DB access.
- Exact user-specified Russian names round-trip through real CLI, PostgreSQL and
  HTTP. Exactly 32 MiB files containing 12 MiB read models succeed for seed and
  refresh; larger files fail, bootstrap gzip succeeds, HTTP bodies remain 8 MiB.
- Compileall and register-store help checks passed. Author self-review only
  (no subagent tool): checked root-scoped SQL, race-safe rebinding rejection,
  parameterized lookups, FK cascades, middleware order and unchanged CAS code.
- Hash comparison confirmed no edits to store.py, original migration, root docs
  or tools. User subsequently reported their own launcher changes; leave intact.
- Changed files: app.py, manage.py, registry.py, migrations/002_store_registry.sql,
  tests/test_contract.py, tests/test_postgres.py, tests/test_stores.py,
  tests/test_file_limits.py, README.md, WORK_LOG.md (all under presentation_api).
- Runtime code is stable and readiness was communicated. No main-DB migration,
  seed, registration, service lifecycle, worker/bot action, commit or push here.


Plan: `docs/superpowers/plans/2026-12-01-local-presentation-api.md`, API task only.

- Existing branch: `feature/local-presentation-postgres`; user selected the shared
  authoritative checkout, limited ownership to `presentation_api/**`, and prohibited
  commits, pushes, remote actions, or edits to the worker/API/bots.
- Ruling: use this package for the implementation ledger instead of writing shared
  plan scratch directories. Preserve the other implementers' files and plan progress.
- Ruling: use `public` only in a URL-allowlisted dedicated database, not a schema in
  the worker database. No migration imports from the legacy ORM.
- Frontend manual fixture and DTO definitions inspected directly. Canonical module
  state and optional read models are accepted from the external exporter only.
- Tests were added before service implementation. Initial run failed because the
  new application module did not exist. Initial real-PG suite: 67 passed.
- Exact env/CLI contract communicated early; coordinator requested management CLI,
  prefixed health route and `{error:{code,message}}` responses, all supported.
- Additional tests reproduced extreme Content-Length conversion failure and
  CRLF-only migration checksum drift. Fixes do not edit applied SQL or seeded data.
- Author review only: no subagent review tool available in this session. The main
  implementer is independently reviewing app integration.
- Final review: unexpected application failures used a plain-text 500 instead of
  the coordinator's error envelope. Regression test failed first, then a sanitized
  JSON fallback was added. Applied SQL was not changed.
- Integration uses only the externally provisioned dedicated test database;
  no credentials or seed dumps are written to this package.
- Final verification: `python -m pytest presentation_api/tests -q`: 76 passed,
  one upstream Starlette/AnyIO deprecation warning. Includes real PostgreSQL CAS,
  retries, rollback, projection history, seed CLI and HTTP process restart tests.
- `python -m compileall -q presentation_api` passed. Package-wide untracked-file
  whitespace checks passed; Git reports only its configured LF-to-CRLF notices.
- No migration SQL changed after application. No default-workspace writes, commits,
  pushes, remote actions, or source changes outside this package were performed.

## Read-Model Refresh Plan

Spec: current user handoff, local CLI only; no live showcase changes.

- Work directly in this checkout and preserve dirty files. No commits, remote
  actions, migration edits, or writes outside `presentation_api/**` (except
  synthetic test backups in pytest's external temporary directory).
- Add tests first in `tests/test_refresh.py`, using only the existing dedicated
  test URL, UUID workspaces, real PostgreSQL and real CLI subprocesses.
- Add `PresentationStore.refresh_read_models(document, expected_revision,
  backup_file)`: validate revision, lock the existing workspace, reject stale
  revision, snapshot its entire bootstrap, exclusively create/flush/fsync the
  external backup, then update only read models and workspace revision/timestamp.
- Reuse `SeedDocument` validation and size limits. Modules in the input are
  validated but never applied. Leave insert-only seed and migrations unchanged.
- Require explicit workspace, expected revision and backup file in the CLI.
  Backup paths must resolve outside the repository and must not already exist.
- Compare whole JSONB values, not subsets or Python's bool/int equality. Matching
  content still gets a backup, but no UPDATE and no revision bump. CAS is checked
  first, including on a no-op. Return only changed/revision, never snapshot data.
- A backup/write/update failure aborts the transaction. Retain any file already
  created for diagnosis; never reuse/overwrite it automatically on retry.
- Verify targeted RED/GREEN, full presentation API suite, compile checks and
  review the scope. Document usage, error behavior and uncertain-outcome retry.
- RED: first real-PG CLI preservation test failed on the missing command; complete
  targeted run had 25 missing-feature failures and 4 argument-rejection passes.
- GREEN: `python -m pytest presentation_api/tests/test_refresh.py -q --tb=short
  -p no:cacheprovider`: 29 passed, using only the test URL supplied from external
  local config. Includes rollback after real PostgreSQL trigger failure and an
  injected OS fsync failure (no mocked SQL).
- Review: no subagent tool is available; author review checked row-lock sharing,
  backup-before-update ordering, exact JSONB equality, seed preservation and
  sanitized output. The main implementer will apply the richer dataset separately.
- Final verification: `python -m pytest presentation_api/tests -q
  -p no:cacheprovider`: 105 passed, one existing Starlette/AnyIO deprecation
  warning. No skipped database tests. `python -m compileall -q presentation_api`
  and refresh CLI help succeeded; changed-file whitespace checks passed.
- Only `backup.py`, `store.py`, `manage.py`, `tests/test_refresh.py`, README and
  this ledger were edited. Applied migration SQL, the insert-only seed operation
  and HTTP routes were not changed. No running showcase/default workspace was
  read or written. No commits, pushes, remote actions or dataset application.
