# Local PostgreSQL Presentation API

Isolated FastAPI + asyncpg service for synthetic presentation data. It does not
import or modify `sheetsStatistic`, `web_api`, bots, or their configuration. No WB,
Google, Telegram, payment, or remote server requests are made. This is not the
production Web API or a production multi-tenant authorization system. Local
password accounts and remembered browser sessions support the presentation flow.

## Configuration

Read from the process environment only; no `.env` or legacy config discovery:

| Variable | Meaning |
| --- | --- |
| `PRESENTATION_DATABASE_URL` | Required PostgreSQL URL, loopback host only. |
| `PRESENTATION_API_KEY` | Required nonempty ASCII token; inject server-side at the local proxy. |
| `PRESENTATION_WORKSPACE_ID` | Root workspace; defaults to `default`; letters, digits, `_`, `-`, max 128. |
| `PRESENTATION_TEST_DATABASE_URL` | Used by tests only; must name the test database. |
| `PRESENTATION_AUTH_ENABLED` | `1` requires a local account session for data routes; launcher enables it. Default `0` keeps isolated legacy tests compatible. |

## Local Authentication

All routes below still require the local proxy key and allowed origin/host checks.
Prefix: `/api/presentation/v1`. Responses have `Cache-Control: no-store`.

| Method and path | Request | Result |
| --- | --- | --- |
| `GET /auth/session` | Cookie | `{user:{id,login,display_name,role}}` or 401. |
| `GET /auth/accounts` | Optional cookie | `{items:[user],active_user_id}`; only accounts previously authenticated in this session. |
| `POST /auth/login` | `{login,password}` | `{user}`, rotated HttpOnly session cookie. Wrong credentials: 401. |
| `POST /auth/switch` | `{user_id}` | `{user}`, rotated cookie; unremembered account: 403. |
| `POST /auth/logout` | `{}` | `{ok:true}`; removes active account, retains other remembered logins. |

Errors use `{error:{code,message}}`; malformed JSON/body: 422, wrong content type:
415, missing/expired authentication: 401. Passwords never appear in DTOs or errors.
Sessions expire after 30 days, tokens are stored as SHA-256 hashes, passwords as
salted PBKDF2-SHA256 hashes with 600,000 iterations. Cookie path is
`/api/presentation/v1`, SameSite=Lax, HttpOnly; Secure is set for HTTPS, local HTTP
is allowed only under the existing loopback request guard.

Seed accounts explicitly with
`python -m presentation_api.auth_cli seed-users <external-accounts.json> --root showcase`.
File shape: `{accounts:[{login,display_name,role,password}]}`. Supported local roles:
`owner`, `admin`; both share the root's registered stores. Omit a password to preserve
an existing hash. A password change invalidates that account's remembered sessions.
No production registration, Telegram login, email reset or granular RBAC is implied.

## Atomic Enrichment

`manage refresh-workspace <seed> --workspace <id> --expected-revision <revision>
--backup-file <external-new-file>` applies a full enriched document atomically.
Use a document derived from the latest bootstrap, preserving saved input records.
The command takes the same workspace lock as API commits, writes a durable backup,
updates changed module documents/projections and reports together, and advances the
revision once. Any failure rolls back the database. Existing read-model-only refresh
retains its old semantics and never applies modules.

Only databases named **`primeseller_presentation`** and
**`primeseller_presentation_test`** are accepted. Tests accept only the latter.
URLs with a non-loopback host, another database name, query options, or fragments
are rejected before connecting. `localhost` is connected as `127.0.0.1`.
Use an explicitly configured port, such as `5544`, for a separate local cluster.
Do not supply credentials belonging to the existing application database.

Tables are in **`public` in the dedicated database**, not a configurable schema
in the worker database. Use a dedicated database owner. The service never creates
databases, users, or clusters. Credentials and exported seed JSON belong outside Git.

## Run

Run from `C:\WbStatisticRnp`, after the launcher has supplied the environment:

```powershell
.\.venv-test\Scripts\python.exe -m presentation_api.manage migrate
.\.venv-test\Scripts\python.exe -m presentation_api.manage seed C:\path\outside-repo\seed.json
.\.venv-test\Scripts\python.exe -m uvicorn presentation_api.app:create_app --factory --host 127.0.0.1 --port 8100 --no-proxy-headers
```

Alternatively, `python -m presentation_api` starts the same factory on
`127.0.0.1:8100` with forwarded-header trust disabled.
`python -m presentation_api.seed --file <jsonpath> --workspace default` is also
supported. `manage seed <jsonpath> --workspace <id>` overrides the workspace env var.
Runtime dependencies are listed in `requirements.txt`; tests add
`requirements-test.txt`. Python 3.11+ and PostgreSQL 16 are used for verification.

Startup applies pending migrations, but **never seeds**. Migration SQL is tracked
in `presentation_schema_versions` with SHA-256 checksums (CRLF normalized to LF).
A transaction-scoped advisory lock serializes concurrent migration runs. An unknown
version or changed applied migration aborts startup; add a new numbered SQL file
instead of editing an applied one. There is no automatic downgrade or reset.

`manage migrate` prints `{"status":"migrated"}`. Commands return nonzero on
failure and emit sanitized errors, never connection URLs or seed contents.

## Seed Contract

The frontend exporter supplies a UTF-8 JSON object:

```json
{
  "schema_version": 1,
  "modules": {
    "manual": {"products": [], "variants": [], "groups": [], "notes": []},
    "planning": {},
    "settings": {},
    "marketing": {},
    "inventory": {},
    "unit": {},
    "finance": {},
    "organization": {},
    "ai": {},
    "imports": {},
    "exports": {}
  },
  "read_models": {}
}
```

`schema_version` is optional and must be 1 if present. `read_models` is an optional
object, defaulting to `{}`. All eleven module names are required, each containing
an object; unknown modules/top-level fields are rejected. Extra canonical fields
inside a module are preserved, including hidden records and replay metadata.
Keep BigInt values as exporter-defined decimal strings. Nonfinite numbers,
duplicate JSON keys, NUL strings, and invalid Unicode are rejected.

Seeding creates a workspace at revision **1**, its module documents, read models,
typed manual projections, and initial cost history in one transaction. Output:
`{"inserted":true,"revision":1}`. If the workspace already exists, nothing is
changed and output is `{"inserted":false,"revision":<current>}`. Concurrent seeds
also insert only once. There is no `--force` or overwrite option; an invalid first
seed rolls back entirely. CLI seed/refresh files are capped at **32 MiB** (inclusive),
independently of the unchanged **8 MiB HTTP mutation/request-body limit**.

## Scoped Store Registry

Migration `002_store_registry.sql` adds `presentation_store_registry`, keyed by
`(root_workspace_id, store_id)` with foreign keys to both root and target workspace.
It does not register or seed anything automatically, nor change existing workspace
revisions, modules, projections, read models or mutation receipts.

Seed the target workspaces explicitly before registering them. Registration is a
local CLI operation, never an HTTP endpoint. Example deployment uses the same public
and workspace IDs: `showcase`, `showcase_linen`, `showcase_travel`. With the external
environment already supplied, the registration interface is:

```powershell
.\.venv-test\Scripts\python.exe -m presentation_api.manage register-store --root showcase --store showcase --workspace showcase --name "<main display name>"
.\.venv-test\Scripts\python.exe -m presentation_api.manage register-store --root showcase --store showcase_linen --workspace showcase_linen --name "<linen display name>"
.\.venv-test\Scripts\python.exe -m presentation_api.manage register-store --root showcase --store showcase_travel --workspace showcase_travel --name "<travel display name>"
```

All four options are required; the explicit `--root` is independent of the default
workspace environment variable. Display names support Unicode; whitespace is trimmed
and the resulting name must contain 1 to 200 characters. Approved names are shown
below as JSON escapes (decode them to literal text for `--name`):

```json
{
  "showcase": "\u0413\u043e\u0440\u043e\u0434\u0441\u043a\u043e\u0439 \u0441\u0442\u0438\u043b\u044c",
  "showcase_linen": "\u041b\u0451\u043d \u0438 \u0444\u043e\u0440\u043c\u0430",
  "showcase_travel": "\u0412 \u0434\u043e\u0440\u043e\u0433\u0443"
}
```

Success returns `{"registered":true,"id":"<public id>"}`. Repeating the same
root/store/workspace binding succeeds, and may update its display name. Changing
an existing binding to another workspace fails atomically, including concurrent
registrations, with a nonzero exit and sanitized `management_failed` error. The root
public ID is reserved for its own workspace. No rebinding/reset command is provided.
Deleting a root or target workspace removes its registry entries via FK cascade;
registration itself never deletes or changes workspace contents.

## Local Read-Model Refresh

For an existing workspace only, replace prepared read models without changing any
saved module documents, manual projections, cost history or mutation receipts:

```powershell
# Use the current bootstrap revision, not a guessed or automatically retried value.
# Both files are outside the repository; the backup directory must already exist.
.\.venv-test\Scripts\python.exe -m presentation_api.manage refresh-read-models C:\path\outside-repo\richer-seed.json --workspace showcase --expected-revision 7 --backup-file C:\path\outside-repo\showcase-before-refresh-r7.json
```

Replace `7` with the observed current revision. The command uses the same
loopback-only `PRESENTATION_DATABASE_URL` and environment configuration as seed;
it never discovers credentials or calls a remote service. `--workspace`,
`--expected-revision` and `--backup-file` are all required. The input uses the same
32 MiB CLI file limit, strict JSON parsing, schema version and eleven-module validation as
`seed`. Input modules are validated but **never applied or projected**. The entire
`read_models` object is replaced, not merged; `{}` (or an omitted `read_models`,
per the seed contract) clears it. Use only invented, secret-free presentation data.

The operation holds the workspace row lock shared with normal commits. It checks
the expected revision before creating a backup, then exclusively creates a UTF-8
JSON file containing the **entire old bootstrap**: `schema_version`, `revision`,
`modules`, and `read_models`. No configuration, API key or database URL is added.
The backup is flushed, fsynced and closed **before any workspace UPDATE**. The
path must be outside this repository (including resolved symlink/junction targets)
and must not already exist, even for a no-op. No directory is created for you.

Changed models return `{"changed":true,"revision":8}` for the example above;
only the workspace read models, revision and update timestamp change. Whole-value
JSONB equality ignores object key order and equivalent numeric formatting, but
preserves array order and distinguishes booleans, numbers and strings. Identical
models return `{"changed":false,"revision":7}`, with a backup but no UPDATE or
revision bump. A stale revision is rejected even if the models are identical.
Refresh does not insert a mutation receipt or alter existing receipt retry behavior.

A missing workspace, revision conflict, invalid input, existing/unsafe backup
path, or file/database failure returns nonzero; operational errors use the existing
sanitized `management_failed` envelope. No payloads or driver errors are printed.
Failures before commit roll back the DB transaction. A file already created is
retained, including a possibly incomplete file after an I/O failure. Backup files
are snapshots, **not proof that a refresh committed**. If interrupted or the outcome
is uncertain, inspect the current bootstrap and the backup before deciding whether
to retry; use a fresh backup filename and an explicitly confirmed current revision.
Never silently advance the expected revision or overwrite an earlier backup.

There is no refresh HTTP endpoint, automatic refresh on startup, reset/restore
command or change to insert-only seed behavior. This backup is a bootstrap snapshot,
not a PostgreSQL dump: it does not include relational cost history or receipts,
which the refresh leaves untouched. Its `revision` field is not a seed input field.

## HTTP Contract

All data endpoints require `x-presentation-key`. The root is fixed by server-side
`PRESENTATION_WORKSPACE_ID`; browser-supplied `store` IDs can select only bindings
registered under that root, not arbitrary existing workspaces.

`GET /api/presentation/v1/stores` returns:

```json
{"default_id":"showcase","items":[{"id":"showcase","name":"<main display name>"},{"id":"showcase_linen","name":"<linen display name>"},{"id":"showcase_travel","name":"<travel display name>"}]}
```

Only public `id` and `name` are exposed per item. The root is first; remaining
registered IDs are sorted by ID. The root is always listed/selectable, falling back
to its ID as its display name when no root registration exists. An empty registry
therefore returns just the root and does not silently seed a workspace.

Both `GET /api/presentation/v1/bootstrap?store=<public id>` and
`POST /api/presentation/v1/commit?store=<public id>` resolve against this root-scoped
registry before reading/writing. Omitting `store`, or explicitly selecting the root
ID, preserves the existing root behavior and response shapes. Unknown/unregistered,
empty, invalid, and duplicate selectors return 404 `store_not_found`; existence in
the workspace table or registration under another root does not authorize access.
Store selection never changes global/default state. CAS revisions, projections and
mutation receipts remain isolated per resolved workspace; retries must retain both
the original body and the same store selector.

`GET /api/presentation/v1/health` (also `/health`) returns `{"status":"ok"}`
without authentication. This is **liveness**, not a database readiness check.
It exposes no connection, workspace, credential, or migration details.

`GET /api/presentation/v1/bootstrap` returns a consistent database snapshot:

```json
{"schema_version":1,"revision":1,"modules":{},"read_models":{}}
```

The example abbreviates `modules`; a seeded workspace contains all eleven modules.
An unseeded workspace returns 503 `workspace_not_seeded`, never browser fixtures.
Responses of at least 1 KiB support gzip when the client advertises `Accept-Encoding:
gzip`; the JSON contract is unchanged. Bootstrap responses may exceed 8 MiB: that
limit applies to incoming HTTP bodies, not outgoing read models. Gzip does not enable
compressed mutation requests; the existing request-encoding rejection remains.

`POST /api/presentation/v1/commit` accepts:

```json
{
  "expected_revision": 1,
  "mutation_id": "7895de8f-a3ae-4f59-b416-43759dd49de6",
  "modules": {"settings": {"example": true}}
}
```

Returns `{"revision":2}` only after the transaction commits. Revision is a strict
nonnegative integer (not a boolean/string), below JavaScript's maximum safe integer.
`mutation_id` must be a UUID. `modules` must be nonempty and may contain any subset
of the known modules. Each supplied module **replaces that entire module document**;
omitted modules remain unchanged. Send canonical unfiltered state, not UI snapshots.
Related module changes, such as finance plus imports, belong in one request.
`read_models` cannot be changed through HTTP commit; only initial seed or the
explicit local refresh CLI can write them.

The workspace row is locked throughout revision checking, document writes,
projections, history, and the idempotency receipt. Retries with the same mutation ID
and same payload return the original revision, even after later writes. The payload
identity includes `expected_revision` and `modules`; object key order is ignored.
Changed payload with the same ID returns 409 `mutation_id_reused`. A new ID with a
stale revision returns 409 `revision_conflict`. Both leave all data unchanged.
Keep the exact original request for uncertain-outcome retries; do not regenerate its
ID or update its expected revision. Receipts are retained without automatic expiry.

Errors have the coordinator-compatible form:

```json
{"error":{"code":"revision_conflict","message":"Workspace changed; reload before saving again."}}
```

Other errors include 401 `unauthorized`, 400 `invalid_host`, 403 `invalid_origin`,
413 `body_too_large`, 415 `unsupported_media_type` / `unsupported_encoding`,
404 `store_not_found`, 422 `invalid_document`, 500 `internal_error`, and
503 `database_unavailable`.
Do not treat a network timeout or unavailable response as a successful save.

## Typed Manual Projections

The DTO shape was inspected directly in
`C:\PrimeSellerFrontend\src\entities\manual\fixtures.ts` and `schema.ts`.
Manual contains `products`, `variants`, `groups`, and `notes` arrays. Product IDs and
variant IDs are unique within their arrays; every variant references a product.
Other fields in the canonical document are retained, even when not projected.

- `presentation_cabinets`: workspace-scoped cabinet identity derived from products.
- `presentation_products`: cabinet, product ID, NM ID, seller article, title, activity.
- `presentation_variants`: product, variant/CHRT identity, size, activity, barcodes, cost status, cost.
- `presentation_cost_history`: identity snapshot, previous/new cost, event, revision, mutation UUID, timestamp.

Workspace/cabinet identity adapts the existing `ClientAccount` ownership concept;
no worker account rows, secrets, or spreadsheet identifiers are copied. Cost history
adapts `NmCostHistory` to per-variant revisions, nullable exact **NUMERIC**, and audit
timestamps rather than legacy sheet/effective-date semantics. IDs remain text to
avoid loss of precision for marketplace identifiers.

Costs arrive as nonnegative decimal strings or `null`. Booleans, JSON numeric
costs, exponent notation, negative values, and nonfinite values are rejected.
`cost_status=restricted` requires null. Initial variants receive a `created` audit;
subsequent numeric changes receive `changed`, including null-to-zero and zero-to-null.
Formatting-only cost changes do not add a cost event. Removed variants receive a
`deleted` event, and their prior history survives. Seed, projections and audit are
transactional; failures cannot advance a revision or leave a partial receipt.

Read models remain prepared seed fixtures, not recalculated reports. No live
analytics or external synchronization is implied. For an explicit SQL current-cost
average, PostgreSQL `avg(cost)` ignores null and includes zero; the service does not
silently recalculate the frontend's prepared reports.

## Local Security

Keep the API on loopback and use the local frontend proxy; never put the API key in
browser assets. Only loopback hosts and `testserver` are allowed. Origins are
restricted to HTTP `localhost`, `127.0.0.1`, or `[::1]` on ports 5173 and 5175.
Missing Origin is allowed for CLI/proxy clients. No wildcard/public CORS or cookies.
Host and Origin checks apply to health too. Request guards reject oversize streamed
bodies before JSON parsing and use constant-time key comparison. Docs/OpenAPI are
disabled. A service key authorizes the configured root and its registered stores;
this catalog is not multi-user authorization. Frontend role toggles are not service
authorization. Neither a query parameter nor workspace existence expands the catalog.

## Verification

Supply `PRESENTATION_TEST_DATABASE_URL` externally, without printing it, then run:

```powershell
.\.venv-test\Scripts\python.exe -m pytest presentation_api/tests -q
.\.venv-test\Scripts\python.exe -m compileall -q presentation_api
```

Database tests use real PostgreSQL, never SQLite or mocked SQL. They create only
UUID-named workspaces in `primeseller_presentation_test` and delete those workspaces
afterward. They never truncate the database or touch the `default` presentation
workspace or running `showcase`. Refresh tests use synthetic snapshots in external
pytest temporary directories and cover preservation, CAS races, no-op behavior,
input/path validation, file-flush failure and database-update rollback. HTTP restart
tests start and stop only their own ephemeral-port server.
Without the test URL, database tests are explicitly skipped, not reported verified.

When service start/stop is prohibited, use `-k 'not test_http_restart_persists_committed_state'`
to exclude that process lifecycle test. Store tests use real CLI registration and
PostgreSQL to check cross-root reads/writes, independent CAS/receipts/projections,
same-binding retries, rebinding races, Unicode names and both registry foreign keys.
File-budget tests accept exactly 32 MiB, reject 32 MiB + 1 byte, and verify that a
12 MiB bootstrap can be read with gzip while HTTP mutations still stop at 8 MiB.
