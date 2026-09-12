# Cluster performance instrumentation

Each builder execution emits a `Cluster profile` JSON log with an ephemeral
correlation ID, result, wall-clock stages, Google queue/HTTP/backoff totals and
written cell/chunk/payload counts. No client names, tokens or product data are
included. Prometheus labels are bounded stage/kind/part names, not client IDs.
Stages include their awaited work, so Google durations are a breakdown, not
additional time to add to stage totals. Metrics propagate through to_thread.

Grafana production overview contains stage averages and Google time breakdown.
An exact individual request should be diagnosed from the JSON log; graphs
aggregate executions and may be empty until enough Prometheus samples exist.

Control measurement, 2026-09-12, profile 8f345887451e:
- Total 72.32 s, 2 members, 31 days, 1007 rows.
- Formula matrix write 65.10 s, 35070 cells, 3 requests.
- Overrides write 4.82 s, 29919 cells, 1 chunk (664876 JSON bytes).
- Formatting 1.28 s; DB metrics 0.084 s; formula generation 0.148 s.
- Google queue wait below 0.001 s; HTTP write time 70.93 s.

Implemented selector optimization:
- A bounded process-local cache remembers the formula layout hash only after a
  successful build. Identical fast refreshes skip the matrix write, while still
  updating member helpers, values, labels, summaries and clearing obsolete rows.
- Full/date refreshes, changed matrices or boundaries, changed headers, failed
  builds and cold starts require a matrix write. No WB request policy changes.
- Shortening a period clears stale calculated cells to the right, from row 4
  through row 1007. Rows 1-3 (notes) and physical columns are preserved. Previously
  trailing weekday headers falsely triggered a layout change on every refresh.
- Direct manual edits to generated formulas are not detected by this cache;
  a full rebuild restores them. Multiple worker processes each have a cold cache.

Production verification, 2026-09-12, profile b1597aac3f41:
- Warm identical-selector refresh: 6.409 s, matrix_reused=1, 2 Google attempts.
- Overrides: 4.633 s; matrix write skipped; rows remain at 1007.
- Calculated values A4:AZ1007 matched before/after the warm refresh.
- Weekday header now has 35 columns rather than 48 stale columns.
- Cold initialization immediately before this took 74.341 s (4b0a279b874c).
- This measures the builder, not browser latency, and does not test switching
  to a different live group. Cache tests cover changed formulas and boundaries,
  full refresh bypass, failure invalidation and workbook isolation.

Remaining optimization candidates:
1. Avoid writing formula cells that will immediately be overwritten by values.
2. Replace fixed 30-member detail blocks and padding to row 1007 with a compact
   layout, or fewer detail sections agreed with the user. This requires updating
   hardcoded row groups, summary references and the template together.
3. Coalesce group edits and skip refreshes while no group is selected.

This sample does not justify raising Google concurrency or request limits.
