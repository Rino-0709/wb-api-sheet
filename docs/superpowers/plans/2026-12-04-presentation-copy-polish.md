# Presentation Copy Polish Implementation Plan

**Goal:** Simplify presentation UI text, enlarge existing 11 px labels to 13 px,
and rename the three persisted stores without resetting data.

**Architecture:** Keep current React components and PostgreSQL workspaces.
Only hide successful completeness labels and unconditional explanatory copy;
retain genuine missing/restricted data warnings, calculation methodology and dates.

**Spec:** User's explicit heatmap and site-wide cleanup request of December 4.

## Tasks
- [x] Add failing tests for concise heatmap/metric explanations and retained error states.
- [x] Remove heatmap boilerplate and observation counts; show exceptional legend entries only when applicable.
- [x] Remove requested filter hints and metric implementation metadata; omit complete-status labels without changing source statuses.
- [x] Increase all authored 11 px text styles to 13 px; verify relevant compact layouts.
- [x] Rename registry/active read-model labels to Brandmart, Киндермаг, УютСтор; preserve IDs, modules and numerical observations; make startup retain names.
- [x] Update product documentation, run tests/build and inspect desktop/mobile presentation.

## Constraints
- Main workspace remains showcase; secondary IDs remain showcase_linen and showcase_travel.
- Do not replace saved plans, expenses, AI history or numeric analytics.
- Take external backups before editing persisted read models; use revision checks.
- Do not hide actual validation, missing-data, access-denied or persistence errors.
- Work locally; no deployment or WB/Telegram requests.

## Verification
- Full frontend Vitest suite: 761 tests passed across 69 files.
- Typography and label-only rename scripts: 6 tests passed.
- Presentation browser suite `copy-polish.spec.ts`: 4 tests passed, including reload,
  desktop/mobile heatmap, RNP and finance/unit detail panels.
- TypeScript, scoped ESLint and presentation-mode production build passed.
- Reviewed desktop 1440 px and mobile 390 px screenshots; no page-level overflow.
- Version fields remain in source models, while actual restricted/missing statuses
  still have visible explanations. The 11 px calendar caret is an icon, not text.
- Persisted rename changed 14 current labels per store; 33 saved modules, 39 cost-history
  rows and 132 mutation rows were preserved. External API/transaction backups were
  created under the local presentation data directory before CAS updates.
- Main/secondary revisions at rename: 134 -> 135, 3 -> 4, 1 -> 2.
- Existing JSDOM warnings about pseudo-element computed styles during Ant Design
  Drawer tests are non-fatal; the same drawers also passed real-browser checks.
