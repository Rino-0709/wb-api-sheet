# Presentation Periods and Stores Implementation Plan

> For agentic workers: use superpowers:executing-plans or independent delegated tasks, with TDD and final integration verification.

**Goal:** Select any inclusive date range in September-November 2026 and switch named stores without mixing persisted data.

**Architecture:** Extend the existing approved local FastAPI/PostgreSQL presentation architecture. Keep the current workspace and edits as the main store. Add two separately persisted workspaces and a root-scoped store registry. Load only the selected store; bind saves to its immutable identifier. Reuse daily RNP data and declared rollups for the overview instead of a fixed summary. No WB/Telegram/model network integrations.

**Tech Stack:** Existing React, TypeScript, Vite, TanStack Query, FastAPI, asyncpg, PostgreSQL.

**Spec:** Approved user request of December 4 and `../specs/2026-12-01-local-presentation-api-design.md`.

## Requirements
- Inclusive available dates: 2026-09-01 through 2026-11-30 (91 days), including 2026-09-03 through 2026-11-14.
- Main store: Gorodskoy stil (Russian label in UI); secondary stores: Lyon i forma, V dorogu.
- Store header remains consistent on AI, reports and administration pages.
- Preserve current modules and historical edits. Back up before refreshing prepared report models.
- Support links open https://t.me/rino0709, matching the website bot config.
- Remove the obsolete session-only storage banner in directories.
- Keep existing loopback/secret protection and 8 MiB HTTP mutation limit.
- No old servers or external deployments; no dependencies needed.

## Review Focus
1. Date endpoints included, reversed calendar clicks normalized, full 91 days allowed.
2. Switching stores never writes a previous store's pending edits into the new store.
3. Unknown store IDs fail closed, rather than returning the main store.
4. Missing dates are not mislabeled complete; snapshot/payout periods are explicit.
5. F5, browser navigation and CSV export preserve the selected scope.

## Tasks
- [x] Backend: tests for root-scoped registry, listing, bootstrap/commit isolation and unknown IDs; migration, endpoints and CLI registration. Existing unscoped routes stay compatible.
- [x] Data: tests for 91 daily points, inclusive cross-month rollups and distinct store totals. Generate coherent daily data plus monthly ancillary snapshots. Seed secondary stores insert-only; refresh main reports with backup while preserving modules.
- [x] Overview: failing tests, calendar with supported range, dynamic KPI/product rows/chart/export from daily data. Preserve safe unavailable states outside coverage.
- [x] Workspace: tests, store-scoped API calls/cache, safe remount/selection, consistent header, support links and obsolete banner removal.
- [x] Verification: backend PostgreSQL tests, generator tests, Vitest, TypeScript, scoped lint, build, real-browser cross-month period/store persistence/help-link checks.
- [x] Update local documentation with supported dates, store isolation, and remaining prepared-report limitations.

## Execution Notes
- Continue in the existing local presentation branches: new clean worktrees would omit the uncommitted presentation implementation already running here.
- This is an extension of the user-approved local presentation implementation, not a production authorization redesign.
- Main workspace modules must not be replaced by generated defaults.

## Verification Evidence

- PostgreSQL API suite: 132 passed, no skipped database tests; one existing AnyIO deprecation warning.
- Frontend Vitest: 755 passed across 67 files. Generator tests: 26 passed.
- TypeScript, scoped ESLint and presentation production build pass. The built client contains no private presentation API key.
- Browser: all 19 sections load through the local API without external traffic; populated-metric checks and desktop/mobile number layout pass.
- Store/date browser cases cover the inclusive 73-day example, all 91 days, F5, different store totals, AI header, support links and removal of the obsolete banner.
- Reviewer found reconnect could discard unsaved forms. Regression reproduced, bootstrap reconnect disabled, and the real-browser regression passes.
- Main read models refreshed with durable external backup at revision 130 -> 131, preserving all 11 modules. Subsequent AI page visits can append source snapshots normally; no restored backup overwrites them.
- Bootstrap profiling: recursive JSON conversion consumed about 3.1 seconds. Direct JSON response plus gzip reduced observed loopback response time from 4.4 to 1.3 seconds and transfer size to about 0.5 MB. Product lookups now clone only the requested slice.
- Completeness warnings ignore unrequested internal calculation operands but still report unavailable requested metrics; RED/GREEN regression added.
