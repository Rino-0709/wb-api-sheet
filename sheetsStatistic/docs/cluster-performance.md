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

Optimization candidates (not implemented by instrumentation):
1. Keep invariant formulas on selector-only refresh; write only changed data.
2. Avoid writing formula cells that will immediately be overwritten by values.
3. Replace fixed 30-member detail blocks and padding to row 1007 with a compact
   layout, or fewer detail sections agreed with the user. This requires updating
   hardcoded row groups, summary references and the template together.
4. Coalesce group edits and skip refreshes while no group is selected.

This sample does not justify raising Google concurrency or request limits.
