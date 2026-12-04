# Presentation Accounts and Data Polish

> **For agentic workers:** Use superpowers:executing-plans or superpowers:subagent-driven-development, with focused tests before implementation.

**Goal:** Prepare the existing local presentation for a complete walkthrough with owner/Anna accounts, seven products, irregular daily figures and varied AI history.

**Architecture:** Keep the existing React repositories backed by local FastAPI/PostgreSQL. Add a separate cookie-authenticated local account service; retain the proxy API key. Enrich saved workspaces additively, with backups and revision checks, rather than resetting user data.

**Tech Stack:** React, TypeScript, Ant Design, TanStack Query, FastAPI, asyncpg, PostgreSQL.

**Spec:** User request of 2026-12-04: remove static presentation caveats, add account switching and password login, four products, irregular daily series and diverse AI history. Marketing corrections remain adjustments for self-buyouts, not edits sent to WB.

## Constraints
- Local computer only; no production servers, WB requests, payments or external AI calls.
- Preserve existing saved plans, costs, expenses and settings.
- Remove boilerplate banners, not genuine errors or unsaved-state warnings.
- Never claim an external operation succeeded when it was not performed.
- Passwords and backups stay outside Git; saved password hashes and sessions live in PostgreSQL.
- Owner and Anna (administrator) share access to the three presentation stores.

## Implementation
- [x] Add password/session/remembered-account API, migration, seed CLI and authentication tests.
- [x] Add frontend login, remembered accounts, current account menu, protected workspace and persistence-safe switch; test transport and UI.
- [x] Remove redundant static banners and read-only badges from visible pages; preserve action/error semantics and update tests.
- [x] Add four products and seeded irregular daily data plus varied AI history; test determinism, totals, preservation and idempotence.
- [x] Back up local workspaces, migrate/auth-seed, enrich data with revision checks, restart only the local API.
- [x] Verify owner/Anna login, invalid password, remembered switching, logout/reload, seven products, arbitrary dates and AI history in the browser; run backend/frontend checks.
- [x] Document launch and account workflow.

## Verification
- Backend: 162 tests passed against the isolated PostgreSQL test database; compile checks passed.
- Frontend: 801 tests passed in the full Vitest run; after the final saved-history copy adjustment, all 24 focused copy tests passed again. TypeScript, ESLint and the production build passed.
- Dataset: 27 autumn, additive-enrichment and supporting-data tests passed, including exact financial reconciliation, preservation and repeat-run safety.
- Browser: real local login, wrong-password rejection, remembered owner/Anna switching, logout, seven-product catalogue, varied AI history, all-tab copy, arbitrary periods, store isolation and persistence were checked.
- Regression: a background session-check failure no longer unmounts an unsaved financial form. Recovery, save, reload and removal of the test draft passed.
- Changes to the local database used an external pg_dump plus per-store bootstrap/transaction backups. No remote services or existing spreadsheets were changed.

## Delivery
Commit and push only this task's backend files under repository rules. The separately maintained frontend contains pre-existing edits; do not stage that entire worktree or discard its changes.

## Review Focus
- A remembered account can be selected only after a successful login in this browser session.
- Failed saves must block switching; data belonging to the previous store must not linger after navigation.
- Invalid credentials must not become an authenticated UI through a fallback.
- Existing business inputs must survive enrichment; repeat runs must not add duplicates.
- Daily financial components and aggregate totals must remain consistent after chart irregularity changes.
