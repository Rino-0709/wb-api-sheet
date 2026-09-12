# Partial advertising and midnight catch-up

Advertising fullstats accepts up to 50 IDs in statuses 7/9/11, for up to
31 days. Basic tokens retain the durable one-hour endpoint interval.
A JSON null is not proof of zero spending: keep an uncertain-page marker,
process untried batches first, then retry uncertain batches oldest-first.
Successful pages remain replayable across restarts. Partially received rows
are upserted without deleting existing data or marking dates fully fetched.
Only a complete result replaces the period. Uncertain batches keep the stream
incomplete and visible in its checkpoint, but no longer block other batches.

The first 30-day funnel period retains its cursor when midnight passes.
The coordinator records the newer target and starts its 14-day refresh after
that funnel cursor finishes, independently of advertising and other initial
streams. It also recovers this transition after restart. Longer gaps extend
the refresh start so missing days are not discarded. Seller request budgets
are never reset. Normal active-client updates remain night-only; initial
catch-up continues under initial-load rules, including workbook rebuilds.

The eight-hour link deadline is independent of full data readiness.
