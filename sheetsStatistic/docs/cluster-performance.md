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
  through the final layout row. Rows 1-3 (notes) and physical columns are preserved. Previously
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

## Compact CPO/CPS layout

The builder now omits the original rows 583-612 and 614-643 (60 detail rows).
CPO stays at 582; CPS moves from 613 to 583. Original rows 644 onward move up
by 60; the blank OOS row is now 672, and the final row is 947.
Grouping, summary exclusions and obsolete-row cleanup follow the new layout.

Daily CPO is total numeric advertising spend divided by total numeric advertising
orders. CPS divides that CPO by the cluster buyout percentage / 100. Missing
data and zero denominators yield "-"; genuine zero spend remains zero.
Weekly cells retain the previous average-of-daily-costs rule including zeros;
the D-column period average retains the previous exclusion of zeros. These
values are calculated on the server, not with spreadsheet formulas.

Deployment requires the user to remove the physical detail rows from both the
template and current workbook first (delete 614-643 before 583-612 when doing
this sequentially). No automatic physical row deletion is performed by code.
The measurements above are historical, before this 60-row reduction.

## Compact advertising layout

Next reduction uses the already compact layout's row numbers: 333-362, 364-393,
395-424, 426-455, 457-486, 488-517, 519-548 and 550-580. This removes 241 rows,
including the first blank spacer before CPO. Advertising summaries are now
332-339, CPO/CPS are 341-342, blank OOS is 431 and the final row is 706.

Advertising spend, impressions, clicks, baskets and orders are summed from
numeric member metrics; the bid is the mean of available member bids. CTR is
total clicks / total impressions * 100; CPC is total spend / total clicks.
Missing values remain distinct from zero. Daily, weekly and C/D values are
written by the server using the existing aggregation rules. DRR and ROI no
longer reference the removed advertising detail cells; member advertising
spend comes from DB metrics. Sparkline visualizations are retained.

Both the template and current workbooks must use this layout before deployment.

## Compact DRR layout

From the 706-row layout remove 238-299 and 301-330 (92 rows). This removes
organic DRR and organic+artificial DRR, including their summary rows, and
buyout DRR's member details. Order DRR stays at 237; buyout DRR moves to 238.
Advertising metrics are 240-247, CPO/CPS 249-250, blank OOS 339, final row 614.
Both DRR metrics are server values: total advertising spend divided by total
order/buyout revenue * 100. Buyout DRR is now a ratio of cluster totals, not
the old unweighted mean of member percentages. Zero spend remains zero;
missing advertising data or nonpositive revenue with positive spend yields "-".
Weekly and D-column aggregation retains the existing daily-average rules.

## Selector period lower bound

The Apps Script cluster and SKU refreshes use max(first day of the selected month,
normalized Date!B2) as date_from. This prevents requesting days before analytics
started. Blank/invalid B2 falls back to the selected month's first day; the
existing end-date behavior is unchanged. Both refresh routes enable this clamp.
Install the updated manual_storage_sync.gs in the current workbook and template;
deploying worker code alone does not update bound Apps Script projects.
Test: node sheetsStatistic/tests/test_cluster_period_script.cjs from repo root.

## Column A write safety

The 614-row layout now validates every member-label range against the verified
template before any Google writes. A shifted range or a static label inside a
member block fails the build rather than overwriting metric headers. Regression
tests execute the actual builder layout and label payload construction.

Permanent metric names remain template-owned: neither selector refresh nor full
rebuild rewrites them. Existing damaged headers require a one-time repair from
the template, with a backup of the original column. Current range numbering
matches the template; the original time/cause of the historical damage has not
been established. This guard prevents layout drift, not arbitrary manual edits.

## Weekly advertising ratios

Weekly DRR (orders/buyouts), CTR, CPC and CPO are numeric ratios of daily source
totals, not averages of daily ratios. CPS uses weekly CPO divided by the weekly
buyout fraction (buyout quantity / order quantity). Only actual day columns in
the week are included; synthetic week columns are excluded. Missing required
daily sources yield "-" rather than fabricated zeros. Daily metrics and the
existing C/D summary semantics are unchanged.

Date selector handlers no longer set or consult revert flags: programmatic
setValue does not fire onEdit. Old saved flags therefore cannot swallow the next
manual date edit. Existing period restrictions remain in place. Install the
updated Apps Script in the template and current spreadsheets for this fix.
