# Worker service account

## Seller-side commission rollout (2026-10-07 MSK)

Release `a1de3dc` replaces the signed raw-remuneration presentation below with
the agreed seller-side method. Deployed only to worker `77.91.115.226`,
2026-10-06 21:37 UTC. The shared Python/SQL rule, finance read DTO, SKU and
both cluster constructors changed (five runtime files). No DB migration or
WB requests. Labels, configuration, bots and separate web API stay unchanged.
See [calculation policy](../../docs/WB_SELLER_COMMISSION.md).

- Source backup: `/root/wbstatistic-releases/seller-commission-worker-a1de3dc-20261006T213716Z`.
- Workbook backup/result: `/root/wbstatistic-releases/seller-commission-brandmart-20261006T213920Z`.
- Revalidated active cabinet 8 / client 11, BrandMart workbook and cluster members.
  Current SKU period is July 8 to October 6 (91 days); cluster July 8 to October 5
  (90 days). These current headers were preserved, not reset to an earlier snapshot.
- Updated only SKU commission/acquiring/total and profit/profit-per-sale rows;
  cluster commission/acquiring/total and profit row. Existing weekly and summary
  formulas, blank-cost ROI, manual costs/plans, selectors and all other cells stayed intact.
- July 8 SKU: `6916.88 + 498.41 = 7415.29`; cluster:
  `28904.68 + 2062.62 = 30967.30`. Readback verified daily/weekly/overall values.
  The daily method-2 sum retains WB's sub-cent remuneration precision until the
  aggregate is rounded; it is not the sum of individually rounded payout residuals.
- Scoped update/readback: 3.30 seconds. Constructor runs inside the repair are
  dry captures, not full Google writes. Initial inspect caught a day whose old
  apparent profit disappeared when a transport compensation was excluded; fixed
  the repair's handling of that now-empty profit before any write.
- DB fingerprints (finance, funnel, manual values), input ranges and out-of-scope
  report cells are unchanged. SQL/Python parity verified on 53,610 finance rows / 91 products.
- 534 tests passed, 3 skipped; compile checks passed. Health OK, no new observed
  ERROR/traceback, unchanged environment hash and unrelated service PIDs.

`repair_brandmart_seller_commission.py` is inspect-only unless `--apply` is given;
it uses read-only DB transactions and needs the previous repair helper beside it.
The known unrelated profit limitations are documented, not claimed fixed here.

## Signed commissions rollout (2026-10-06)

Release `41b523d` deployed to worker `77.91.115.226` at 20:57 UTC. Only
`services/storage/rnp_sku_metrics.py` and `services/sheets/rnp_cluster_builder.py`
changed; preflight matched the source hashes at `914766c`. Database import
already retained WB signs. No schema, DB data, env, bots, web API or Apps Script
changes; no WB requests were needed. The unused 614-row legacy builder is unchanged.

- Source backup: `/root/wbstatistic-releases/commission-signs-worker-41b523d-20261006T205711Z`.
- Original workbook backup: `/root/wbstatistic-releases/commission-signs-brandmart-20261006T205732Z`.
- Verified replay/result: `/root/wbstatistic-releases/commission-signs-brandmart-20261006T205902Z`.
- Revalidated BrandMart cabinet 8 / client 11 and the current workbook. Changed
  only SKU `C118:DK120`, `C125:DK126` and cluster `C133:DC135`. SKU existing profit
  and profit-per-sale values were adjusted only by the signed-commission delta;
  blank-cost ROI and cluster profit were left unchanged. This is not a complete
  payout/profit reconciliation (see the finance caveats in `sheetsStatistic/README.md`).
- Readback verified all 97 daily / 14 weekly SKU columns, 90 daily / 13 weekly
  cluster columns and their C/D summaries. July 8 cluster components are
  `-11155.27 + 2062.62 = -9092.65`; SKU `-2771.77 + 498.41 = -2273.36`.
- Initial readback flagged only the verifier's average denominator: existing
  cluster D formulas exclude zero days. Corrected the verifier, not the report
  policy; idempotent replay passed in 2.72 seconds including verification.
  An additional audit against the ORIGINAL backup confirmed no input, DB or
  out-of-scope report-cell changes during the first write either.

492 backend tests passed, 3 skipped; compilation/diff checks passed. Run tests
from `sheetsStatistic` with `PYTHONPATH=.` (one existing test uses a relative path).
Health is OK; no new ERROR/CRITICAL/traceback in observed log tails. Environment
hash and unrelated service PIDs are unchanged. The scoped repair script is
`repair_brandmart_commission_signs.py`: inspect by default, `--apply` for a backed-up
write, restricted to the verified SKU/cluster and blank-cost state. Never use it
to overwrite newly entered costs or concurrent edits.

Rollback: restore only the two manifest-listed worker files with their recorded
permissions, restart only the worker and check health. For workbook rollback,
review the ORIGINAL backup's `targets`, verify no subsequent user edits, and
restore only these ranges; do not replay full report/input snapshots or DB/env.

## SKU planning and calendar rollout (2026-10-06)

Release `3060876` deployed to worker `77.91.115.226` at 20:17 UTC. Only
`services/sheets/rnp_sku_builder.py` and `scripts/build_planning_sheet.py` changed;
preflight matched both source hashes against `779578d`. No environment,
dependencies, schema, DB records, bots, web API, template or Apps Script changes.

- Source backup: `/root/wbstatistic-releases/sku-planning-worker-3060876-20261006T201729Z`.
- BrandMart backup: `/root/wbstatistic-releases/sku-planning-brandmart-20261006T201752Z`.
- Revalidated cabinet 8 / client 11 and workbook
  `1fYiBIYyfmBdV2CIpH4CxSm-srgQvS4-mD2RDk0zr2GM` before writing.
- Changed only SKU `C13:DK13` and Planning `J5:AN6`. Selected article:
  `Альгитин_1л`, nmId `412496871`. All 97 daily and 14 weekly plan values match
  independent DB snapshot/manual-overlay calculations. SKU total is 536 units
  for its existing July 1-October 5 period. July's 334 units match all daily
  values in the existing Planning row 13. Periods/selectors were not changed.
- Planning July 1, 2026 now displays `ср`, not October's `чт`. Every calendar
  cell was read back and checked. SKU row 14 recalculates from existing formulas;
  no other formulas or user-entered values were rewritten.
- One Sheets write took 0.41 seconds; write plus verification 1.84 seconds.
  Planning DB rows, snapshotted inputs and report cells outside the two target
  ranges remained unchanged. No WB requests were initiated by the repair.

SKU previously read only manual `planning_variant` rows, missing generated
`planning_snapshot_variant` plans, and searched unrelated barcode/prefix keys.
It now uses the same month snapshot + manual overlay and exact article key as
Planning/cluster; explicit zero remains zero rather than an empty cell. Missing
snapshots use the existing shared creation mechanism during normal rebuilds.
The repair refuses missing snapshots so its DB access stays read-only.

Planning's refresh path previously never rewrote the day/weekday headers.
Initial creation and refresh now use one calendar generator, including empty
product lists, structural refreshes, short months and leap years. This rollout
does not add an immediate SKU refresh after each planning edit: updated values
appear on the next SKU refresh. No bound Apps Script change is required here;
the earlier external-marketing script update below remains a separate item.

Guarded source rollout: `deploy_initial_history.py worker --rollout sku-planning
--release 3060876` (inspect), then `--apply`. One-shot source command, not safe
to repeat after later source changes. `repair_brandmart_sku_planning.py` runs from
the worker directory using its Python, inspecting by default; `--apply` takes
a private backup, rejects active sync jobs/concurrent edits and writes only
the two allowlisted ranges.

Verification: 481 backend tests passed, 3 skipped; compilation/diff checks passed.
Worker health is OK; no new ERROR/CRITICAL/traceback during observation.
Environment hash and unrelated service PIDs stayed unchanged.

Rollback: stop only the worker, restore the two manifest-listed source files
with their recorded ownership/modes, restart and health-check. Do not restore
DB/env/quota state. For workbook rollback, review `before.json` and restore only
its `targets` with `USER_ENTERED`, after checking for later user edits; never
replay entire report/input snapshots over concurrent changes.

## RNP summaries rollout (2026-10-06)

Release `422e0cd` deployed to worker `77.91.115.226` at 19:49 UTC. Only
`services/sheets/rnp_cluster_builder.py` and `services/sheets/rnp_sku_builder.py`
were replaced, after matching their pre-deploy hashes against `3fa74ea`.
Includes the weekly-logistics fix from `4f0926f`. No environment, dependencies,
DB records/schema, bots, web API, template or Apps Script changes.

- Source backup: `/root/wbstatistic-releases/rnp-summaries-worker-422e0cd-20261006T194917Z`.
- BrandMart backup: `/root/wbstatistic-releases/rnp-summaries-brandmart-20261006T194942Z`.
- Cabinet 8 / client 11 and workbook
  `1fYiBIYyfmBdV2CIpH4CxSm-srgQvS4-mD2RDk0zr2GM` revalidated before writing.
- Changed only SKU `C6:D126` (242 cells) and the 39 weekly logistics cells in
  cluster rows 136:138. Every changed result matched independent arithmetic over
  existing daily cells. All report cells outside those coordinates and all
  snapshotted manual inputs, selectors and periods remained unchanged.
- All 13 logistics weeks reconciled. First week: 35,755.89 + 748.89 = 36,504.78.
- SKU C18/C19 are now blank, not the meaningless 1,749.56% / 2,370.75% sums.
  D18/D19 remain 18.04% / 24.44%. Verified D44 CTR 3.72%, D47 CPC 7.92093676,
  D57 CPO 35.39990002, D58 CPS 37.23268982; the existing CPC display keeps three
  decimals. D27 DRR 3.93%, D61 organic clicks 79.54%. C112 marketing total now
  61,378.76 instead of `-`; external spend C110 remains 44,444.
- A single Sheets write, 25,488-byte JSON; write 1.08 seconds, write plus
  verification 3.11 seconds. No WB request was initiated by the repair.

Two SKU causes were fixed: the zero-fallback conversion branch incorrectly ran
before the no-total policy, and `SUMPRODUCT(ISNUMBER(values) * values)` still
multiplied text `-`, with `IFERROR` hiding the error. Numeric daily cells are now
filtered before SUM/AVERAGE. Matrix and standalone summary writers share one
policy, preserving arithmetic daily averages (including numeric zeros), not
silently changing them into weighted period ratios. D21 retains its separate
order-rubles / order-count rule. Daily SKU metrics and all weekly SKU values
were not changed. The previous bound Apps Script update remains a separate
pending item under the external-marketing rollout below.

Guarded deploy: `deploy_initial_history.py worker --rollout rnp-summaries
--release 422e0cd` (inspect), then `--apply`; one-shot source rollout.
`repair_brandmart_rnp_summaries.py` runs from the worker directory using its
Python, inspecting by default. `--apply` backs up, checks for active jobs and
concurrent edits, then changes only the allowlisted report cells. It rejects a
recreated BrandMart binding or unexpected report layout. The repair's independent
expected-value calculations have unit tests too.

Verification: 457 backend tests passed, 3 skipped; compilation/diff checks passed.
Worker health is OK, no new ERROR/traceback/429 or unexpected restarts appeared
during observation. Environment hash and unrelated service PIDs stayed unchanged.

Rollback: stop only the worker, restore the two manifest-listed source files with
their ownership/modes, restart and health-check. No new runtime module to remove;
do not restore DB/env/quota state. For a sheet rollback, review `before.json` and
restore only its `targets` ranges with `USER_ENTERED` after checking for later
user edits. Never replay the full reports/input snapshot over concurrent changes.

## External marketing rollout (2026-10-06)

Release `18d274f` deployed to worker `77.91.115.226` at 19:13 UTC. Four Python
modules and the server-side Apps Script source asset were installed. Preflight
matched the five paths against `9966b97`; no live-only changes were overwritten.
No environment, dependencies, schema, DB records, bots or web API were changed.
Worker health passed; unrelated service PIDs and the environment hash stayed
unchanged. No new ERROR/traceback/429 or unexpected restarts appeared during the
post-deploy observation. No WB requests were initiated by the repair.

- Source backup: `/root/wbstatistic-releases/external-marketing-worker-18d274f-20261006T191313Z`.
- BrandMart formula/input backup: `/root/wbstatistic-releases/external-marketing-brandmart-20261006T191534Z`.
- Binding revalidated: cabinet 8, client 11, workbook
  `1fYiBIYyfmBdV2CIpH4CxSm-srgQvS4-mD2RDk0zr2GM`.
- Changed only `РНП по SKU!C110:DK110` and `РНП по склейке!E125:DC125`.
  Existing dates, selected SKU/group, products, costs, groups, external placements,
  self-buyouts and planning inputs matched before/after snapshots.
- Verified every external-spend daily cell (97 SKU + 90 cluster) and all 27 weekly
  cells against source placements, not just the totals. SKU C110 became 44,444;
  cluster C125 changed from 88,888 to 44,444. Cluster C127 became 109,533.69.
- Two Sheets writes, JSON sizes 649,925 and 1,597,574 bytes. Writes took 8.89 seconds;
  writes plus readback verification took 11.20 seconds. This is a targeted repair,
  not a full rebuild or a selector-switch benchmark.

**Pending: bound Apps Script update in BrandMart and the template.** Copying the
`.gs` source asset to the server does not update Google's bound script projects.
Current worker OAuth grants only Sheets/Drive scopes, not Apps Script project
access. The user was asked to install the reviewed `manual_storage_sync.gs` in
both projects. Until then, an old `onOpen` can overwrite SKU row 110 with zeros.
The new `MANUAL_SKU_FIELDS` excludes `Затраты на внешний маркетинг`; that row is
now formula-derived, not a separate manual input. No bound project or template
was changed or its update falsely inferred from the source asset deployment.

Reproducible source rollout: `deploy_initial_history.py worker --rollout
external-marketing --release 18d274f` (inspect), then `--apply`. It is a guarded
one-shot command, not safe to rerun after later source changes. The scoped sheet
helper is `repair_brandmart_external_marketing.py`, executed with the worker's
Python from its working directory. It inspects by default; `--apply` backs up and
writes only the two ranges. It rejects a recreated workbook, changed binding,
unexpected layout or concurrent input changes. It does not install Apps Script.

Before deploy: 415 backend tests passed, 3 skipped; 16 JavaScript tests passed.
After adding five checks for the repair verifier: 420 backend tests passed,
3 skipped; both deployment helpers passed Python compilation checks.
This patch does not resolve the separately audited profit/commission, missing
cost, stock-history, planning or unrelated summary issues.

Rollback: stop only the worker, restore manifest-listed files with their original
ownership/modes, remove only the newly introduced `services/external_marketing.py`,
then start and health-check. Do not restore DB/env/quota state. For sheet rollback,
review `before.json` and restore only its two `targets` value ranges, using
`USER_ENTERED`, after checking that current cells have not been edited since the
repair. Do not restore the input snapshot over later user edits. Rolling back
reintroduces duplicated external spend and the stale SKU row.

## SPP history repair (2026-10-06)

Release `59a106e` deployed to worker `77.91.115.226` at 18:11 UTC. Nine runtime
modules plus the guarded `scripts/repair_spp_history.py` helper were installed;
no environment, schema, dependency, bot or web API changes. Source hashes matched
`881530a` before replacement. Worker health passed; unrelated service PIDs stayed
unchanged. The reproducible source rollout is `deploy_initial_history.py worker
--rollout spp-history --release 59a106e` (inspect) / `--apply` (one-shot).

- Source backup: `/root/wbstatistic-releases/spp-history-worker-59a106e-20261006T181120Z`.
- Scoped BrandMart data/sheet backup: `/root/wbstatistic-releases/spp-brandmart-data-20261006T181116Z`.
- Active binding verified: cabinet 8, client 11, workbook
  `1fYiBIYyfmBdV2CIpH4CxSm-srgQvS4-mD2RDk0zr2GM`.
- Recovery fetched 10,779 raw orders and then `[]`: two real WB requests,
  respecting the 60-second interval. 10,485 orders belong to the initial
  July 8-October 5 window; other returned changes were also retained.
- 2,033 of 11,080 funnel rows now have buyer prices; 1,991 have positive computed
  SPP. All other funnel fields and row IDs match the backup. No fabricated prices
  for absent source records. Existing per-product last-known-price display remains.
- Selected cluster `1`: all 270 daily price/SPP cells across 90 days matched DB
  metrics. October 5: 966.67 / 32.12% / 655.33. Selected SKU also rebuilt.
- Cluster input/active flags/costs/planning values, selected SKU/group and dates
  match before/after snapshots. No workbook recreation or template changes.
- Recovery completed at 18:13:54 UTC. Cluster refresh took 52.27 seconds with a
  cold formula cache, not a warmed-cache switch benchmark. No observed WB 429,
  new worker errors or unexpected restarts during verification.

Checks before deploy: 388 backend tests passed (3 skipped), 40 disposable-PostgreSQL
tests passed, compile checks passed. The live check covers BrandMart, not a fresh
onboarding/nightly cycle for every cabinet. Existing legacy one-day order caches
are upgraded during their next background preparation; BrandMart is already fixed.

Rollback: stop only the worker, restore manifest-listed runtime sources and their
ownership/modes, remove only the newly added repair helper, then start and health
check the worker. Keep the recovered raw orders/SPP and quota state; do not restore
the entire DB or old environment. Rolling source back reintroduces the old SPP
collection/overwrite bug, so avoid rollback unless a new regression requires it.

## Empty ads and single-cabinet deletion (2026-10-06)

Release `a009f33` deployed at 08:25-08:26 UTC to the same worker and spreadsheet
client bot. Only two worker modules (`api/endpoints/sheets.py`,
`services/wildberries/client.py`) and three bot modules were replaced. Existing
source matched `8cbe488`; no configuration, schema or dependency changes.

Guarded helper: `deploy_initial_history.py COMPONENT --rollout cabinet-delete
--release a009f33`; inspect first, then bot `--apply --defer-start`, worker
`--apply`, bot `--start`. The allowlisted file sets and before/after hashes are
checked independently on both hosts. This is a one-shot rollout, not a command
to rerun against later server versions.

Backups, on their respective hosts:

- Worker: `/root/wbstatistic-releases/cabinet-delete-worker-a009f33-20261006T082557Z`.
- Client bot: `/root/wbstatistic-releases/cabinet-delete-bot-a009f33-20261006T082554Z`.

For a source rollback, stop the client bot and worker, restore only the five
manifest-listed files with their recorded permissions, start/health-check the
worker, then start the bot. No file was newly introduced by this patch. Do not
restore env/DB/quota state. Source rollback cannot undo a user-confirmed cabinet
deletion and restores the old pending-null behavior for future responses; already
completed checkpoints are not reversed.

Post-deploy health, scoped bot API/DB access and Telegram identity passed. The new
private route rejected invalid IDs (`0`) with 422 and an invalid key with 403;
no real cabinet deletion was called. All six cabinets, including BrandMart,
remained present and active. Old cached null packets stopped blocking the running
advertising streams: two legacy initial jobs completed and two more passed ads
during observation. This is not a fresh 90-day end-to-end benchmark.

No new ERROR/traceback, HTTP 429 or service restarts appeared in the observed logs.
Other service PIDs and `.env` hashes remained unchanged. Tests: backend 329 passed
/ 3 skipped, cabinet/scheduler integration 43 passed, bot 31 passed; deletion
cases rerun after adding scoped replay-cache cleanup: 5 passed. All DB tests used
disposable local PostgreSQL, not production. See the current contract in
[backend README](../../sheetsStatistic/README.md#api-кабинетов).

## Initial 90-day history rollout (2026-10-06)

Release `8cbe488` was installed at 07:49 UTC on `77.91.115.226` together with
the spreadsheet client bot on `193.109.69.88`. The guarded source-only helper is
`deploy_initial_history.py`: 11 worker files and 5 client-bot files, verified
against Git before replacement. The inventory found four files still at
`5b951e3`; the release also installs their previously prepared identity-retry
message handling. No live-only edits were overwritten.

The bot was stopped first, updated without starting, then the worker was updated
and health-checked; only then was the bot started. Configuration, credentials,
dependencies, database schema and stored quota deadlines were not changed.
PostgreSQL, web API, admin bot, website bot and tunnel PIDs stayed unchanged.

Root-only source backups (each includes `manifest.json`, hashes and log offsets):

- Worker: `/root/wbstatistic-releases/initial-history-worker-8cbe488-20261006T074949Z`.
- Client bot: `/root/wbstatistic-releases/initial-history-bot-8cbe488-20261006T074939Z` on the bot host.

The helper automatically restores that component's source on an apply failure.
For a later coordinated rollback, stop the client bot and worker, restore only
the manifest-listed source files and their original permissions from these
backups, and remove only the newly introduced `services/initial_load.py` after
verifying its path under the worker root. Start/health-check the worker before
starting the bot. Do not restore `.env`, DB snapshots, checkpoints or quota state.
Review new onboarding records first: reverting code also reverts readiness
semantics and is not a database/workflow rollback. Do not rerun this one-shot
deployer on an already updated or modified server; use its read-only inventory.

Google OAuth, template copy permission, destination folder write permission and
all seven required tabs were revalidated without creating a spreadsheet. Public
HTTPS health, scoped bot API/DB access and Telegram getMe passed. Dispatcher is
10 seconds, reduced-mode tariff job absent. A read-only runtime check returned
90 completed days, 2026-07-08 through 2026-10-05, and withheld links for incomplete
initial jobs. See [load report](../../docs/WB_90_DAY_LOAD_ESTIMATE.md) for test
coverage and the unresolved advertising `HTTP 200 / JSON null` readiness risk.
A full new-client WB/Google/Telegram cycle is still required; deployment success
is not proof that all clients can finish initial loading without delays.

## WB service traffic (2026-10-05)

Worker patch `a173081` is deployed on `77.91.115.226`, with
`WB_SERVICE_LIMITS_ENABLED=true` and the service secret stored only in its `.env`.
Basic seller tokens use service authentication; BrandMart's Personal token does
not send `X-Client-Secret`. The dispatcher ticks every 10 seconds; stored quota
deadlines and workbook rebuild frequency were preserved. Bots and separate web
API were not restarted. See [audit and rollout](../../docs/WB_SERVICE_LIMITS_AUDIT.md)
for verification limits, the exact backup path and rollback instructions.

## Public API domain (2026-09-20)

Apps Script now uses `https://api.primeseller.ru/sheets-api`. The worker setting
and both existing workbook URL cells were updated; credentials were not rotated.
The IP-based endpoint remains live for compatibility. Bot/admin API routes are
still private behind the SSH tunnel. See [DOMAIN.md](DOMAIN.md) for configuration,
certificate renewal, checks and rollback. Historical setup notes below describe
the initial IP deployment; do not rerun `enable-sheets-api.py` to switch domains.

## Current installation (2026-09-11)

- Confirmed server: `77.91.115.226`, Ubuntu 24.04, PostgreSQL 16.
- Application: `/opt/wbstatistic/sheetsStatistic`; systemd: `wb-sheets-worker`.
- Database: `wbstatistic`; app role: `wbstatistic_app` (not a superuser).
- API listens on `127.0.0.1:8000`; PostgreSQL on `127.0.0.1:5432`.
- Firewall allows SSH only. Password SSH is disabled; fail2ban is enabled.
- SSH key: `~/.ssh/wb_rnp_prod_2026`; no key material belongs in Git.
- Runtime configuration was generated from `.env.example`, not a legacy `.env`.
- Root-only recovery secrets: `/root/wbstatistic-bootstrap-secrets.txt`.
- Google OAuth access was verified for template
  `1WfX6tytRmS6IT3vsJufHv04wX4Yhm3GTLpfFTgEzpuU` and folder
  `1S1J0UIPD7KUPfmrGHqShLO5QO7ItuHOJ`. No test client tables were created.
- Bots are installed separately on `193.109.69.88`; see `deployment/bots`.
- Bot credentials and restricted SSH networking are configured. An encrypted
  off-server backup is retained on that host; restore was verified.
- Public HTTPS and an actual end-to-end client provisioning test remain pending.

Check health without exposing credentials over public HTTP:

```bash
ssh -i ~/.ssh/wb_rnp_prod_2026 root@77.91.115.226 \
  'curl --fail http://127.0.0.1:8000/health'
```

For local API access, keep this SSH tunnel open (local port 18000):

```bash
ssh -N -i ~/.ssh/wb_rnp_prod_2026 -L 127.0.0.1:18000:127.0.0.1:8000 root@77.91.115.226
```

## Fresh server helpers

After installing PostgreSQL, Python venv support, and extracting tracked files
to `/opt/wbstatistic`, `bootstrap-fresh.py` creates random runtime secrets,
the unprivileged role/user, writable directories, and rotates the root password.
Verify key-based SSH independently BEFORE running it. It refuses existing
configuration/databases and is NOT a migration or a repair command.

Create the venv and install `sheetsStatistic/requirements.txt`. From the
`sheetsStatistic` directory run `../deployment/worker/initialize-empty-schema.py`
with this venv as `wbstatistic`, before starting the service. This creates the
current model schema only in an EMPTY database and stamps Alembic HEAD as the
fresh-install baseline. It does not claim historical migrations were executed;
legacy migration scripts are not a complete empty-database bootstrap.
For existing databases, inspect the revision and run reviewed migrations instead.

Upload OAuth files separately, never via a tracked release archive.
`google_token.json` must be owned by `wbstatistic:wbstatistic`, mode 0640;
the OAuth client file and `.env` by `root:wbstatistic`, mode 0640.
Run `configure-google.py TEMPLATE_ID FOLDER_ID` from the app directory with the
venv as the deployment administrator. It validates resource types, trash status
and permissions before writing IDs to `.env`. Reapply `.env` ownership/mode
afterwards because dotenv may replace the file. Restart the worker after changes.

Install `worker-postgresql.conf` into the PostgreSQL cluster's `conf.d` and
restart PostgreSQL. Install `00-wb-key-only.conf` into `/etc/ssh/sshd_config.d`,
validate with `sshd -t`, reload SSH, and verify a second key login.
Install `worker-logrotate.conf` into `/etc/logrotate.d/wbstatistic-worker`;
the two append-output log files must be owned by `wbstatistic:wbstatistic`.

Install and enable the service below, plus the units in `deployment/database-backup`.
Host timezone is Europe/Moscow. The backup timer tries from 06:00 to 10:00 MSK,
skipping after that day's successful backup. The bot host separately pulls one
encrypted copy; see `deployment/database-backup/README.md`. A manual backup was
restored successfully into a separate temporary database during provisioning.

## Role maintenance

Production runs the worker as the unprivileged Linux user `wbstatistic` and
connects to PostgreSQL as the non-superuser role `wbstatistic_app`.

Create or rotate the database role:

```bash
sudo -u postgres psql \
  --dbname=wbstatistic \
  --set=app_role=wbstatistic_app \
  --set=app_password='REPLACE_WITH_A_RANDOM_PASSWORD' \
  --file=deployment/worker/provision-app-role.sql
```

The application directory stays owned by `root:wbstatistic`. Only `logs`,
`.cache`, `tmp`, and `google_token.json` are writable by the worker.

### Public Sheets API and NL notification delivery

Run `deployment/bots/worker-notifications.sql` as PostgreSQL administrator after
creating the scoped bot roles, before updating the client bot and worker. This
additive migration preserves existing data. It gives the client bot only SELECT
and UPDATE access to the worker outbox; it cannot insert arbitrary notifications.
The worker queues messages in PostgreSQL. Only the NL client bot calls Telegram,
polling via the existing SSH database tunnel every minute. Delivery retries are
persistent; sent message bodies are cleared. Delivery is at-least-once: a crash
after Telegram accepted a message but before DB commit can produce a duplicate.

For the current IP-based HTTPS setup, run `enable-sheets-api.py` using the worker
venv as root and restart `wb-sheets-worker`. It includes `sheets-api.nginx.conf`
inside the existing TLS virtual host and configures
`SHEETS_API_BASE_URL=https://77.91.115.226/sheets-api`. Only the listed Apps Script
POST endpoints and health check are exposed; bot/admin routes remain private.
Each copied workbook receives its own signed credential. Existing workbook
configs are not rewritten by this deployment. Sharing remains anyone-with-link
edit access, by product decision. Do not put shared bot/master credentials in a
workbook. Full Google/WB validation is deferred to the first test client.

Install the unit:

```bash
install -o root -g root -m 0644 \
  deployment/worker/wb-sheets-worker.service \
  /etc/systemd/system/wb-sheets-worker.service
systemctl daemon-reload
systemctl restart wb-sheets-worker
systemctl status wb-sheets-worker
```
