# Local Presentation API Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development or executing-plans.

**Goal:** Run the existing website locally with PostgreSQL-backed reads and durable edits.
**Architecture:** Isolated FastAPI presentation service, versioned JSONB module state and relational cabinet/product/cost-history projections. Existing frontend domain adapters remain presentation-only; production worker/API are unchanged.
**Tech Stack:** PostgreSQL 16, asyncpg, FastAPI, existing React/TypeScript/Vite.
**Spec:** ../specs/2026-12-01-local-presentation-api-design.md

## Global Constraints
- Local only. No old servers, WB requests, Telegram polling or real customer secrets.
- Preserve existing frontend changes. Do not touch Sheets models or runtime.
- Bootstrap from API before rendering; no silent fixture fallback in presentation mode.
- Persist canonical module state, including hidden records and replay metadata.
- Confirm writes before success, detect revision conflicts, retain input on failure.
- PostgreSQL, not SQLite. Reuse model concepts without importing the Sheets worker.

## Review Focus
- Two tabs saving concurrently must not overwrite each other.
- Retried commits after a lost response must be idempotent.
- Import and finance writes must commit atomically.
- Permission-filtered views must not erase underlying data on persistence.
- Expired/pending jobs and BigInt fields must survive a JSON roundtrip safely.

## Tasks
1. PostgreSQL API: migration, bootstrap, CAS commit, idempotency, model projections, integration tests.
2. Frontend state codecs and persistence hooks: manual/planning/settings/marketing/inventory/unit.
3. Frontend state codecs and persistence hooks: finance/import/export/AI/organization.
4. Database read-model hydration for dashboard/RNP/ABC/heatmap/prices/finance/unit/AI.
5. Seed exporter, bootstrap gate, serialized commit coordinator, local proxy and launch scripts.
6. Run unit/type/lint/build checks and browser-to-DB tests including F5, API restart and failed saves.

## Integration Contract
- Each repository exposes exportState(): unknown and restoreState(state: unknown): void.
- exportState must be JSON-serializable and clone values; restore validates basic structure.
- Optional factory persist callback, exposed as flush(): Promise<void>; sync UI mutations await flush before showing success. Existing fixture-only tests keep noop flush.
- Async manual/planning commands await persist before resolving.
- Bootstrap: GET /api/presentation/v1/bootstrap returns {schema_version:1,revision,modules,read_models}.
- Commit: POST /api/presentation/v1/commit {expected_revision,mutation_id,modules}; atomic, returns {revision}.
- Frontend exports seed only via a developer tool; browser never initializes an empty DB.
- read_models are prepared fixtures persisted once, not live WB calculations.

## Progress
- [x] Located authoritative repos, inspected pilot API and legacy model definitions.
- [x] Updated selected design for PostgreSQL.
- [x] API and migration.
- [x] Repository codecs and mutation acknowledgment.
- [x] Read models and bootstrap integration.
- [x] Local seed/start and browser checks.

## Verification Record
- Frontend: 61 test files, 691 tests passed; TypeScript, lint and presentation build checked.
- Backend: 104 tests passed across the new PostgreSQL service and existing web API.
- Browser-to-API: seven checks cover navigation, finance, costs, plans/settings, AI/export histories, unavailable API and save retry.
- Stop/start with PostgreSQL: all three ports were released and the complete bootstrap SHA-256 was identical after restart.
- Repeated startup keeps existing service process IDs; Windows venv launcher children are handled explicitly.
- Seed is insert-only: 11 module documents and 43 prepared read models in workspace `showcase`.
- No deployment, external WB/Telegram/AI traffic, or changes to the Sheets worker.
