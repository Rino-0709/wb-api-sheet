# API сайта: реестр операций и схем

Статус: **проект, не реализовано**. Версия 0.1.0 от 18.09.2026.

Общие правила, сценарии, примеры и границы текущего backend: [WEBSITE_API.md](../WEBSITE_API.md).
Машиночитаемый контракт: [openapi.yaml](openapi.yaml). Реестр соответствует этому файлу.

Всего: 192 операций. Домен `.example` в OpenAPI является заглушкой.

В таблицах ниже указаны точные тела запросов, тип `data` ответа, права и HTTP-ошибки.
GET-списки: `data.items`, `meta.next_cursor`; все ответы, кроме 204: `data` + `meta.request_id`.
Денежные суммы передаются строками. `!` означает обязательное поле или параметр.

## Операции

### Auth

#### `GET /api/web/v1/auth/csrf`

Bootstrap CSRF token.

- Право: `session`. Авторизация: `[]`.
- Тело: `нет`. Ответ: `200`, `data: Csrf`.
- Ошибки HTTP: `400`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.

Sets HttpOnly __Host-ps_csrf cookie. Cache-Control: no-store. Validate Origin on subsequent browser writes.

#### `POST /api/web/v1/auth/telegram/challenges`

Start Telegram login.

- Право: `session`. Авторизация: `[{"CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ChallengeCreate`. Ответ: `201`, `data: Challenge`.
- Ошибки HTTP: `400`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Binds challenge to browser HttpOnly login cookie, sets same-origin return path. TTL 5 minutes; display comparison code in browser and bot.

#### `GET /api/web/v1/auth/telegram/challenges/{challenge_id}`

Poll browser-bound challenge.

- Право: `session`. Авторизация: `[{"LoginBinding": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Challenge`.
- Ошибки HTTP: `400`, `403`, `404`, `405`, `410`, `422`, `429`, `500`, `503`.
- `path.challenge_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Requires __Host-ps_login binding cookie. Unrelated browser receives 404; poll >=2 seconds.

#### `POST /api/web/v1/auth/telegram/exchange`

Consume approved challenge and create session.

- Право: `session`. Авторизация: `[{"LoginBinding": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `LoginExchange`. Ответ: `200`, `data: Session`.
- Ошибки HTTP: `400`, `403`, `404`, `405`, `409`, `410`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Requires browser binding cookie and explicit confirmation of shown Telegram identity. Rotate session, clear challenge cookie; replay handled by Idempotency-Key, never by reusing consumed challenge.

#### `GET /api/web/v1/auth/me`

Current session.

- Право: `session`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Session`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.

Current session

#### `POST /api/web/v1/auth/logout`

Revoke current session.

- Право: `session`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `422`, `428`, `429`, `500`, `503`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Revoke current session

#### `POST /api/web/v1/auth/logout-all`

Revoke all own sessions.

- Право: `session`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `422`, `428`, `429`, `500`, `503`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Revoke all own sessions

### Internal

#### `POST /api/internal/web/v1/login-approvals`

Verified web bot approves or denies login.

- Право: `web_bot.login`. Авторизация: `[{"InternalBearer": []}]`.
- Тело: `LoginApproval`. Ответ: `200`, `data: Ack`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `410`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Only web bot credential; bot verifies direct user confirmation and comparison code. Not a public Telegram webhook.

#### `POST /api/internal/web/v1/payment-events`

Apply verified normalized payment event.

- Право: `payment_adapter.events`. Авторизация: `[{"InternalBearer": []}]`.
- Тело: `PaymentEvent`. Ответ: `200`, `data: Ack`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Private adapter credential only. Verify external provider signature/status before invoking. Derive product/org from stored payment_id; reject amount/currency mismatch; dedupe provider_payment_id+event_id durably.

### Billing

#### `GET /api/web/v1/tariffs`

Public web tariffs.

- Право: `session`. Авторизация: `[]`.
- Тело: `нет`. Ответ: `200`, `data: TariffList`.
- Ошибки HTTP: `400`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Public web tariffs

#### `GET /api/web/v1/organizations/{org_id}/entitlements`

Effective product entitlements.

- Право: `organization.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Entitlements`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Effective product entitlements

#### `POST /api/web/v1/organizations/{org_id}/billing/checkouts`

Create web subscription checkout.

- Право: `billing.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CheckoutWrite`. Ответ: `201`, `data: Checkout`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `502`, `503`, `504`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Provider decides real payment flow at implementation. Price resolved server-side; return_path allowlisted, browser success never grants entitlement.

#### `GET /api/web/v1/organizations/{org_id}/billing/checkouts/{checkout_id}`

Poll checkout status.

- Право: `billing.manage`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Checkout`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.checkout_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Poll checkout status

#### `GET /api/web/v1/organizations/{org_id}/billing/subscriptions`

Web subscriptions only.

- Право: `billing.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: SubscriptionList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Web subscriptions only

#### `PATCH /api/web/v1/organizations/{org_id}/billing/subscriptions/{subscription_id}`

Set web auto-renew only.

- Право: `billing.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AutoRenew`. Ответ: `200`, `data: Subscription`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.subscription_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Set web auto-renew only

#### `GET /api/web/v1/organizations/{org_id}/billing/payments`

Web payment history.

- Право: `billing.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: PaymentList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Web payment history

### Organizations

#### `GET /api/web/v1/organizations`

My organizations.

- Право: `session`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: OrganizationList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

My organizations

#### `POST /api/web/v1/organizations`

Create organization.

- Право: `session`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `OrganizationWrite`. Ответ: `201`, `data: Organization`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create organization

#### `GET /api/web/v1/organizations/{org_id}`

Organization and effective permissions.

- Право: `organization.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Organization`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Organization and effective permissions

#### `GET /api/web/v1/organizations/{org_id}/capabilities`

Module rollout status.

- Право: `organization.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: CapabilityList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Module rollout status

#### `PATCH /api/web/v1/organizations/{org_id}`

Update organization settings.

- Право: `organization.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `OrganizationWrite`. Ответ: `200`, `data: Organization`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Update organization settings

#### `POST /api/web/v1/organizations/{org_id}/deletion-requests`

Schedule all-product organization deletion.

- Право: `organization.delete`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `DeletionRequest`. Ответ: `201`, `data: Deletion`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Owner only, authentication <=10 minutes, exact organization name; 7-day grace. Never subscription cancellation.

#### `GET /api/web/v1/organizations/{org_id}/deletion-requests/{deletion_id}`

Get deletion request.

- Право: `organization.delete`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Deletion`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.deletion_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Get deletion request

#### `DELETE /api/web/v1/organizations/{org_id}/deletion-requests/{deletion_id}`

Cancel pending deletion.

- Право: `organization.delete`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.deletion_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Cancel pending deletion

### Team

#### `GET /api/web/v1/organizations/{org_id}/members`

Organization members.

- Право: `team.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: MemberList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Organization members

#### `PATCH /api/web/v1/organizations/{org_id}/members/{member_id}`

Change member role and cabinet access.

- Право: `team.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `MemberWrite`. Ответ: `200`, `data: Member`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.member_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Cannot grant permissions not held by actor; owner role assignment restricted to owner. Cannot remove last owner.

#### `DELETE /api/web/v1/organizations/{org_id}/members/{member_id}`

Remove member.

- Право: `team.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.member_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Remove member

#### `POST /api/web/v1/organizations/{org_id}/invitations`

Invite specific Telegram user.

- Право: `team.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `InvitationWrite`. Ответ: `201`, `data: Invitation`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Invite specific Telegram user

#### `GET /api/web/v1/organizations/{org_id}/invitations`

Invitations without secret tokens.

- Право: `team.manage`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: InvitationList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Invitations without secret tokens

#### `DELETE /api/web/v1/organizations/{org_id}/invitations/{invitation_id}`

Revoke invitation.

- Право: `team.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.invitation_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Revoke invitation

#### `POST /api/web/v1/invitations/accept`

Accept invitation for signed-in identity.

- Право: `session`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `InvitationAccept`. Ответ: `200`, `data: Organization`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `410`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Accept invitation for signed-in identity

### Cabinets

#### `GET /api/web/v1/organizations/{org_id}/cabinets`

Accessible WB cabinets.

- Право: `cabinet.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: CabinetList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Accessible WB cabinets

#### `POST /api/web/v1/organizations/{org_id}/cabinets`

Validate WB key and connect cabinet.

- Право: `integration.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CabinetWrite`. Ответ: `202`, `data: Job`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `502`, `503`, `504`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

No Google spreadsheet required. Duplicate seller checked after validation; job errors use same catalog. Secret never echoed.

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}`

Cabinet status and data coverage.

- Право: `cabinet.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Cabinet`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Cabinet status and data coverage

#### `PATCH /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}`

Rename cabinet.

- Право: `cabinet.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CabinetPatch`. Ответ: `200`, `data: Cabinet`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Rename cabinet

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/key-rotations`

Validate and replace WB key.

- Право: `integration.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `KeyRotate`. Ответ: `202`, `data: Job`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `502`, `503`, `504`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

If-Match targets cabinet. Keep old key active until validated seller matches. A 202 is not confirmation of valid replacement.

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/sync-jobs`

Request quota-aware shared source refresh.

- Право: `integration.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `SyncRequest`. Ответ: `202`, `data: Job`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

No duplicate collection for sheets/web. Does not bypass WB quotas or scheduler rules. Existing compatible job may be returned.

### Products

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/products`

Product variants.

- Право: `products.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: ProductList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.q`: `{"type": "string", "maxLength": 100}`.
- `query.active`: `{"type": "boolean"}`.
- `query.group_id`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Product variants

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/products/{product_id}`

Product variant detail.

- Право: `products.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Product`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.product_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Product variant detail

#### `PATCH /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/products/{product_id}`

Edit product manual settings.

- Право: `products.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ProductPatch`. Ответ: `200`, `data: Product`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.product_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

current_cost additionally requires costs.write. Data transaction + queued sheet projection, never direct WB mutation.

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/products/batch`

Atomic batch product edit.

- Право: `products.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ProductBatch`. Ответ: `200`, `data: ProductBatchResult`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

1..50 unique products, all expected_version validated before any write. Any error rejects entire batch.

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/groups`

Groups and WB clusters.

- Право: `products.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: GroupList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Groups and WB clusters

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/groups`

Create custom group.

- Право: `products.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `GroupWrite`. Ответ: `201`, `data: Group`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create custom group

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/groups/{group_id}`

Group members.

- Право: `products.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Group`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.group_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Group members

#### `PUT /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/groups/{group_id}`

Replace custom group membership.

- Право: `products.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `GroupWrite`. Ответ: `200`, `data: Group`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.group_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Only custom groups; WB cluster membership is read-only.

#### `DELETE /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/groups/{group_id}`

Archive custom group.

- Право: `products.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.group_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Archive custom group

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/notes`

Dated notes.

- Право: `analytics.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: NoteList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.entity_id`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Dated notes

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/notes`

Create dated note.

- Право: `notes.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `NoteWrite`. Ответ: `201`, `data: Note`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create dated note

#### `PUT /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/notes/{note_id}`

Replace note.

- Право: `notes.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `NoteWrite`. Ответ: `200`, `data: Note`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.note_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Replace note

#### `DELETE /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/notes/{note_id}`

Remove note with audit.

- Право: `notes.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.note_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Remove note with audit

### Analytics

#### `GET /api/web/v1/organizations/{org_id}/metrics`

Metric definitions available to caller.

- Право: `analytics.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: MetricDefinitionList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Metric definitions available to caller

#### `POST /api/web/v1/organizations/{org_id}/reports/overview`

Overview.

- Право: `analytics.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AnalyticsQuery`. Ответ: `200`, `data: Report`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read-only report query, no WB/Google calls. Partial data returns 200 with coverage. Query/cursor/data_version must match; no unbounded result. Metric availability enforced by permissions.

#### `POST /api/web/v1/organizations/{org_id}/reports/rnp`

All RNP metrics.

- Право: `analytics.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AnalyticsQuery`. Ответ: `200`, `data: Report`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read-only report query, no WB/Google calls. Partial data returns 200 with coverage. Query/cursor/data_version must match; no unbounded result. Metric availability enforced by permissions.

#### `POST /api/web/v1/organizations/{org_id}/reports/funnel`

Funnel.

- Право: `analytics.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AnalyticsQuery`. Ответ: `200`, `data: Report`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read-only report query, no WB/Google calls. Partial data returns 200 with coverage. Query/cursor/data_version must match; no unbounded result. Metric availability enforced by permissions.

#### `POST /api/web/v1/organizations/{org_id}/reports/prices`

Prices and SPP.

- Право: `analytics.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AnalyticsQuery`. Ответ: `200`, `data: Report`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read-only report query, no WB/Google calls. Partial data returns 200 with coverage. Query/cursor/data_version must match; no unbounded result. Metric availability enforced by permissions.

#### `POST /api/web/v1/organizations/{org_id}/reports/abc-xyz`

ABC-XYZ classes.

- Право: `analytics.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AnalyticsQuery`. Ответ: `200`, `data: ABCReport`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read-only report query, no WB/Google calls. Partial data returns 200 with coverage. Query/cursor/data_version must match; no unbounded result. Metric availability enforced by permissions.

#### `POST /api/web/v1/organizations/{org_id}/reports/heatmap`

Weekday-hour demand.

- Право: `analytics.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AnalyticsQuery`. Ответ: `200`, `data: Heatmap`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read-only report query, no WB/Google calls. Partial data returns 200 with coverage. Query/cursor/data_version must match; no unbounded result. Metric availability enforced by permissions.

#### `GET /api/web/v1/organizations/{org_id}/reports/{report_id}`

Read immutable report snapshot.

- Право: `report-dependent`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: ReportSnapshot`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.report_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.

Typed snapshot of analytics, marketing, supply or finance report. Same permissions as original report plus current field-level rights. Snapshot TTL 24h; cursor bound to snapshot; no new WB request.

#### `GET /api/web/v1/organizations/{org_id}/reports/{report_id}/evidence/{evidence_id}`

Explain metric provenance.

- Право: `report-dependent`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Evidence`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.report_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.evidence_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read only evidence belonging to this report and current allowed fields/cabinets. Truncated source IDs explicitly marked; never expose keys or raw provider payloads.

### Marketing

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/ad-campaigns`

WB ad campaigns.

- Право: `marketing.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: CampaignList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

WB ad campaigns

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/ad-campaigns/{campaign_id}`

WB ad campaign detail.

- Право: `marketing.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Campaign`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.campaign_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

WB ad campaign detail

#### `POST /api/web/v1/organizations/{org_id}/reports/marketing`

Ad costs and effectiveness.

- Право: `marketing.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AnalyticsQuery`. Ответ: `200`, `data: Report`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Ad costs and effectiveness

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/external-campaigns`

List external-campaigns.

- Право: `marketing.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: ExternalCampaignList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

List external-campaigns

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/external-campaigns`

Create external-campaigns.

- Право: `marketing.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ExternalCampaignWrite`. Ответ: `201`, `data: ExternalCampaign`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create external-campaigns

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/external-campaigns/{resource_id}`

Read external-campaigns.

- Право: `marketing.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: ExternalCampaign`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read external-campaigns

#### `PUT /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/external-campaigns/{resource_id}`

Replace external placement.

- Право: `marketing.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ExternalCampaignWrite`. Ответ: `200`, `data: ExternalCampaign`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Linked posted finance is not edited implicitly. If linked finance would change, reject INVALID_STATE.

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/external-campaigns/{resource_id}/archive`

Archive/reverse external-campaigns.

- Право: `marketing.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: ExternalCampaign`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Archive/reverse external-campaigns

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/order-adjustments`

List order-adjustments.

- Право: `marketing.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: OrderAdjustmentList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

List order-adjustments

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/order-adjustments`

Create order-adjustments.

- Право: `marketing.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `OrderAdjustmentWrite`. Ответ: `201`, `data: OrderAdjustment`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create order-adjustments

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/order-adjustments/{resource_id}`

Read order-adjustments.

- Право: `marketing.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: OrderAdjustment`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read order-adjustments

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/order-adjustments/{resource_id}/reverse`

Archive/reverse order-adjustments.

- Право: `marketing.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: OrderAdjustment`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Archive/reverse order-adjustments

### Stocks

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/warehouses`

Own/WB/FBS warehouse catalog.

- Право: `stocks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: WarehouseList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Own/WB/FBS warehouse catalog

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/warehouses`

Create own warehouse or fulfillment center.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `WarehouseWrite`. Ответ: `201`, `data: Warehouse`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create own warehouse or fulfillment center

#### `PUT /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/warehouses/{warehouse_id}`

Rename own warehouse.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `WarehouseWrite`. Ответ: `200`, `data: Warehouse`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.warehouse_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

WB/FBS source warehouses read-only; kind immutable after movements.

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/warehouses/{warehouse_id}/archive`

Archive empty own warehouse.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: Warehouse`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.warehouse_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Requires zero balance, zero reservations and no open supply obligations; source WB/FBS warehouses cannot be archived manually.

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/stocks`

Stock snapshots.

- Право: `stocks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: StockList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.as_of!`: `{"type": "string", "format": "date"}`.
- `query.product_id`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.source`: `{"type": "string", "enum": ["wb", "fbs", "own"]}`.

Stock snapshots

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/stock-movements`

Own warehouse movement journal.

- Право: `stocks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: StockMovementList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Own warehouse movement journal

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/stock-movements`

Post own warehouse movement.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `StockMovementWrite`. Ответ: `201`, `data: StockMovement`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Post own warehouse movement

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/stock-movements/{movement_id}/reverse`

Reverse movement without deletion.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: StockMovement`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.movement_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Reverse movement without deletion

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/reservations`

Active and released reservations.

- Право: `stocks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: ReservationList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Active and released reservations

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/reservations`

Reserve own stock.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ReservationWrite`. Ответ: `201`, `data: Reservation`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Reserve own stock

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/reservations/{reservation_id}/release`

Release reservation.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: Reservation`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.reservation_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Release reservation

### Supply

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/supply-recommendations`

Compute supply recommendations.

- Право: `stocks.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `SupplyQuery`. Ответ: `200`, `data: SupplyReport`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Compute supply recommendations

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/supply-plans`

Supply plans.

- Право: `stocks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: SupplyPlanList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Supply plans

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/supply-plans`

Create supply draft.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `SupplyWrite`. Ответ: `201`, `data: SupplyPlan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create supply draft

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/supply-plans/{supply_id}`

Supply plan.

- Право: `stocks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: SupplyPlan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.supply_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Supply plan

#### `PUT /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/supply-plans/{supply_id}`

Replace supply draft.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `SupplyWrite`. Ответ: `200`, `data: SupplyPlan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.supply_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Replace supply draft

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/supply-plans/{supply_id}/confirm`

confirm supply plan.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: SupplyPlan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.supply_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Only local plan transition. Never sends a booking to WB; no automatic stock movements or reservations.

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/supply-plans/{supply_id}/cancel`

cancel supply plan.

- Право: `stocks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: SupplyPlan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.supply_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Only local plan transition. Never sends a booking to WB; no automatic stock movements or reservations.

### Planning

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans`

Plans and scenarios.

- Право: `plans.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: PlanList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.month`: `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]|1[0-2])$"}`.

Plans and scenarios

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans`

Create draft scenario.

- Право: `plans.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `PlanCreate`. Ответ: `201`, `data: Plan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create draft scenario

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans/{plan_id}`

Plan header and version.

- Право: `plans.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Plan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.plan_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Plan header and version

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans/{plan_id}/items`

Daily product plan rows.

- Право: `plans.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: PlanItemList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.plan_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Daily product plan rows

#### `PUT /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans/{plan_id}/items`

Replace up to 50 plan rows.

- Право: `plans.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `PlanItemsWrite`. Ответ: `200`, `data: Plan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.plan_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

If-Match is header Plan version. Draft only. All calendar days required; sum derives month total. All-or-nothing.

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans/{plan_id}/budgets`

Organization expense budget rows.

- Право: `plans.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: PlanBudgetList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.plan_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Organization expense budget rows

#### `PUT /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans/{plan_id}/budgets`

Replace draft expense budgets.

- Право: `plans.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `PlanBudgetsWrite`. Ответ: `200`, `data: Plan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.plan_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Replace draft expense budgets

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans/{plan_id}/validate`

Validate without publishing.

- Право: `plans.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `200`, `data: PlanValidation`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.plan_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Validate without publishing

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/plans/{plan_id}/publish`

Publish plan and queue sheet projection.

- Право: `plans.publish`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `PublishPlan`. Ответ: `200`, `data: Plan`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.plan_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Atomic active-plan pointer replacement per cabinet/month; previous publication superseded; database save does not await Google.

#### `POST /api/web/v1/organizations/{org_id}/reports/plan-fact`

Plan-fact and pace forecast.

- Право: `plans.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AnalyticsQuery`. Ответ: `200`, `data: Report`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Inclusive arbitrary date range within AnalyticsQuery limits, including partial and multiple months. Use the active published plan for each cabinet and month and sum only intersecting days. Plan and fact use identical dates; missing plans and incomplete facts are reported through metric status and coverage, never synthesized as zero. Estimates are distinctly tagged in metric definitions.

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/unit-economics/calculate`

Calculate warehouse-based unit economics.

- Право: `costs.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `UnitInput`. Ответ: `200`, `data: UnitResult`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Логистика, хранение, приёмка и комиссия рассчитываются сервером по тарифным
снимкам, габаритам, складам/долям, категории, дате и схеме. 409 DATA_INCOMPLETE
при отсутствии пригодного тарифа; 422 VALIDATION_ERROR при неверных долях,
габаритах, категории или выкупе. Возвращаются детали тарифов и все расходы.
Методика и ограничения: [карта переноса](../WEBSITE_METRIC_PARITY.md).
Пример полного запроса находится в OpenAPI requestBody этого маршрута.



#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/unit-economics/scenarios`

Saved unit scenarios.

- Право: `costs.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: UnitScenarioList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Saved unit scenarios

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/unit-economics/scenarios`

Save unit scenario.

- Право: `plans.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `UnitScenarioWrite`. Ответ: `201`, `data: UnitScenario`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Additionally costs.read required; saving does not publish a plan or change product costs.

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/unit-economics/scenarios/{scenario_id}`

Unit scenario.

- Право: `costs.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: UnitScenario`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.scenario_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Unit scenario

#### `PUT /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/unit-economics/scenarios/{scenario_id}`

Replace unit scenario.

- Право: `plans.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `UnitScenarioWrite`. Ответ: `200`, `data: UnitScenario`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.scenario_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Additionally costs.read required.

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/unit-economics/scenarios/{scenario_id}/archive`

Archive unit scenario.

- Право: `plans.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: UnitScenario`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.scenario_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Archive unit scenario

### Finance dictionaries

#### `GET /api/web/v1/organizations/{org_id}/finance/accounts`

List accounts.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AccountList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

List accounts

#### `POST /api/web/v1/organizations/{org_id}/finance/accounts`

Create accounts.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AccountWrite`. Ответ: `201`, `data: Account`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create accounts

#### `GET /api/web/v1/organizations/{org_id}/finance/accounts/{resource_id}`

Get accounts.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Account`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Get accounts

#### `PUT /api/web/v1/organizations/{org_id}/finance/accounts/{resource_id}`

Replace accounts.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AccountWrite`. Ответ: `200`, `data: Account`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Account opening balance/date immutable after any posted movement; used category accounting mapping immutable; create new category instead.

#### `POST /api/web/v1/organizations/{org_id}/finance/accounts/{resource_id}/archive`

Archive accounts.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: Account`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Archive accounts

#### `GET /api/web/v1/organizations/{org_id}/finance/counterparties`

List counterparties.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: CounterpartyList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

List counterparties

#### `POST /api/web/v1/organizations/{org_id}/finance/counterparties`

Create counterparties.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CounterpartyWrite`. Ответ: `201`, `data: Counterparty`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create counterparties

#### `GET /api/web/v1/organizations/{org_id}/finance/counterparties/{resource_id}`

Get counterparties.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Counterparty`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Get counterparties

#### `PUT /api/web/v1/organizations/{org_id}/finance/counterparties/{resource_id}`

Replace counterparties.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CounterpartyWrite`. Ответ: `200`, `data: Counterparty`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Account opening balance/date immutable after any posted movement; used category accounting mapping immutable; create new category instead.

#### `POST /api/web/v1/organizations/{org_id}/finance/counterparties/{resource_id}/archive`

Archive counterparties.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: Counterparty`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Archive counterparties

#### `GET /api/web/v1/organizations/{org_id}/finance/categories`

List categories.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: CategoryList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

List categories

#### `POST /api/web/v1/organizations/{org_id}/finance/categories`

Create categories.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CategoryWrite`. Ответ: `201`, `data: Category`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create categories

#### `GET /api/web/v1/organizations/{org_id}/finance/categories/{resource_id}`

Get categories.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Category`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Get categories

#### `PUT /api/web/v1/organizations/{org_id}/finance/categories/{resource_id}`

Replace categories.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CategoryWrite`. Ответ: `200`, `data: Category`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Account opening balance/date immutable after any posted movement; used category accounting mapping immutable; create new category instead.

#### `POST /api/web/v1/organizations/{org_id}/finance/categories/{resource_id}/archive`

Archive categories.

- Право: `finance.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: Category`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Archive categories

### Finance operations

#### `GET /api/web/v1/organizations/{org_id}/finance/cash-transactions`

List cash-transactions.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: CashTransactionList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.date_from`: `{"type": "string", "format": "date"}`.
- `query.date_to`: `{"type": "string", "format": "date"}`.
- `query.cabinet_id`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.status`: `{"type": "string", "enum": ["draft", "posted", "reversed"]}`.

List cash-transactions

#### `POST /api/web/v1/organizations/{org_id}/finance/cash-transactions`

Create draft cash-transactions.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CashWrite`. Ответ: `201`, `data: CashTransaction`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create draft cash-transactions

#### `GET /api/web/v1/organizations/{org_id}/finance/cash-transactions/{resource_id}`

Get cash-transactions.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: CashTransaction`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Get cash-transactions

#### `PUT /api/web/v1/organizations/{org_id}/finance/cash-transactions/{resource_id}`

Replace draft cash-transactions.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CashWrite`. Ответ: `200`, `data: CashTransaction`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Replace draft cash-transactions

#### `DELETE /api/web/v1/organizations/{org_id}/finance/cash-transactions/{resource_id}`

Discard draft cash-transactions.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Draft only; remove from active journal while retaining audit. Posted/reversed rows cannot be deleted; use reversal instead. Import still committing rejects deletion.

#### `POST /api/web/v1/organizations/{org_id}/finance/cash-transactions/{resource_id}/post`

post cash-transactions.

- Право: `finance.post`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: CashTransaction`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

No silent deletion. Only draft -> posted or posted -> reversed. Reverse creates compensating immutable row linked through reversal_of; closed periods reject. Original returned with new state.

#### `POST /api/web/v1/organizations/{org_id}/finance/cash-transactions/{resource_id}/reverse`

reverse cash-transactions.

- Право: `finance.post`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: CashTransaction`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

No silent deletion. Only draft -> posted or posted -> reversed. Reverse creates compensating immutable row linked through reversal_of; closed periods reject. Original returned with new state.

#### `GET /api/web/v1/organizations/{org_id}/finance/accruals`

List accruals.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AccrualList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.date_from`: `{"type": "string", "format": "date"}`.
- `query.date_to`: `{"type": "string", "format": "date"}`.
- `query.cabinet_id`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.status`: `{"type": "string", "enum": ["draft", "posted", "reversed"]}`.

List accruals

#### `POST /api/web/v1/organizations/{org_id}/finance/accruals`

Create draft accruals.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AccrualWrite`. Ответ: `201`, `data: Accrual`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create draft accruals

#### `GET /api/web/v1/organizations/{org_id}/finance/accruals/{resource_id}`

Get accruals.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Accrual`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Get accruals

#### `PUT /api/web/v1/organizations/{org_id}/finance/accruals/{resource_id}`

Replace draft accruals.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AccrualWrite`. Ответ: `200`, `data: Accrual`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Replace draft accruals

#### `DELETE /api/web/v1/organizations/{org_id}/finance/accruals/{resource_id}`

Discard draft accruals.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Draft only; remove from active journal while retaining audit. Posted/reversed rows cannot be deleted; use reversal instead. Import still committing rejects deletion.

#### `POST /api/web/v1/organizations/{org_id}/finance/accruals/{resource_id}/post`

post accruals.

- Право: `finance.post`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: Accrual`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

No silent deletion. Only draft -> posted or posted -> reversed. Reverse creates compensating immutable row linked through reversal_of; closed periods reject. Original returned with new state.

#### `POST /api/web/v1/organizations/{org_id}/finance/accruals/{resource_id}/reverse`

reverse accruals.

- Право: `finance.post`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: Accrual`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

No silent deletion. Only draft -> posted or posted -> reversed. Reverse creates compensating immutable row linked through reversal_of; closed periods reject. Original returned with new state.

#### `PUT /api/web/v1/organizations/{org_id}/finance/accruals/{resource_id}/allocations`

Replace allocation of draft accrual.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AllocationsWrite`. Ответ: `200`, `data: Accrual`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Replace allocation of draft accrual

#### `GET /api/web/v1/organizations/{org_id}/finance/accruals/{resource_id}/allocations`

Read accrual allocations.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AllocationItemList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.resource_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Read accrual allocations

#### `GET /api/web/v1/organizations/{org_id}/finance/transfers`

Internal transfers.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: TransferList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Internal transfers

#### `POST /api/web/v1/organizations/{org_id}/finance/transfers`

Post paired own-account transfer.

- Право: `finance.post`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `TransferWrite`. Ответ: `201`, `data: Transfer`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Same organization/currency, accounts distinct; both movements atomically posted. Neither side is P&L income/expense.

#### `POST /api/web/v1/organizations/{org_id}/finance/transfers/{transfer_id}/reverse`

Reverse both transfer sides atomically.

- Право: `finance.post`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: Transfer`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.transfer_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Reverse both transfer sides atomically

#### `GET /api/web/v1/organizations/{org_id}/finance/settlements`

WB/counterparty settlements.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: SettlementList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

WB/counterparty settlements

#### `POST /api/web/v1/organizations/{org_id}/finance/settlements/{settlement_id}/matches`

Match payout without duplicate revenue.

- Право: `finance.post`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `SettlementMatch`. Ответ: `201`, `data: Settlement`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.settlement_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Check versions of settlement and cash row; amount may not exceed unmatched amount on either side.

### Imports

#### `POST /api/web/v1/organizations/{org_id}/uploads`

Upload file for scanning.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `FileBody`. Ответ: `201`, `data: Upload`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Max 10 MiB; CSV/XLSX for cash_import; PDF/PNG/JPEG for finance_attachment. No macros/execution; MIME sniff, quarantine, malware scan. No signed URL supplied by caller.

#### `GET /api/web/v1/organizations/{org_id}/uploads/{upload_id}`

Read upload scan status.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Upload`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.upload_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read upload scan status

#### `GET /api/web/v1/organizations/{org_id}/uploads/{upload_id}/download`

Download authorized ready attachment.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: DownloadLink`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `410`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.upload_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Finance attachments only; bound operation rights checked, or uploader for unattached file. Not scanning/rejected files. Short-lived URL cannot expand access.

#### `POST /api/web/v1/organizations/{org_id}/finance/imports`

Parse cash statement preview.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ImportCreate`. Ответ: `202`, `data: Job`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Only ready upload of same organization/purpose. Job result resource_type=import, resource_id points to preview. No financial writes before commit.

#### `GET /api/web/v1/organizations/{org_id}/finance/imports/{import_id}`

Read import preview.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Import`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.import_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Read import preview

#### `POST /api/web/v1/organizations/{org_id}/finance/imports/{import_id}/commit`

Commit approved preview as drafts.

- Право: `finance.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ImportCommit`. Ответ: `202`, `data: Job`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.import_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Drafts only. Chunk processing resumes by stable source IDs, not duplicate payments. Result links Import. Changed mapping/file requires new preview; hash and version required.

### Finance reports

#### `POST /api/web/v1/organizations/{org_id}/finance/reports/cashflow`

cashflow report.

- Право: `finance.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `FinanceQuery`. Ответ: `200`, `data: FinancialReport`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

cashflow uses paid_on and posted cash only; pnl uses accrual period and approved finance methodology. Currency RUB; restricted scope and missing sources explicit. <=366 days.

#### `POST /api/web/v1/organizations/{org_id}/finance/reports/pnl`

pnl report.

- Право: `finance.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `FinanceQuery`. Ответ: `200`, `data: FinancialReport`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `413`, `415`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

cashflow uses paid_on and posted cash only; pnl uses accrual period and approved finance methodology. Currency RUB; restricted scope and missing sources explicit. <=366 days.

#### `GET /api/web/v1/organizations/{org_id}/finance/reconciliation`

Period reconciliation readiness.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Reconciliation`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.period!`: `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]|1[0-2])$"}`.

Period reconciliation readiness

#### `POST /api/web/v1/organizations/{org_id}/finance/period-costs`

Create period cost estimate draft.

- Право: `finance.close`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `PeriodCostsCreate`. Ответ: `201`, `data: PeriodCosts`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Requires costs.write. Existing draft returns INVALID_STATE; reopened period may get a new draft, prior approved version retained.

#### `GET /api/web/v1/organizations/{org_id}/finance/period-costs`

Period cost estimate versions.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: PeriodCostsList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.period`: `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]|1[0-2])$"}`.

Also requires costs.read.

#### `GET /api/web/v1/organizations/{org_id}/finance/period-costs/{cost_id}/items`

Period cost estimate rows.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: PeriodCostItemList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cost_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Also requires costs.read.

#### `PUT /api/web/v1/organizations/{org_id}/finance/period-costs/{cost_id}/items`

Replace up to 50 draft cost estimates.

- Право: `finance.close`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `PeriodCostsWrite`. Ответ: `200`, `data: PeriodCosts`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cost_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Also requires costs.write. If-Match is period cost document version; atomic. Closed period rejects writes.

#### `POST /api/web/v1/organizations/{org_id}/finance/period-costs/{cost_id}/approve`

Approve complete cost estimate.

- Право: `finance.close`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: PeriodCosts`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cost_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Also requires costs.write. Required sold variants must all have explicit costs including allowed zero. Snapshot of sales/source version retained; later source changes require renewed approval.

#### `GET /api/web/v1/organizations/{org_id}/finance/period-closes`

Period close versions.

- Право: `finance.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: PeriodCloseList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Period close versions

#### `POST /api/web/v1/organizations/{org_id}/finance/period-closes`

Close verified period.

- Право: `finance.close`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CloseRequest`. Ответ: `201`, `data: PeriodClose`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Server checks fresh matching reconciliation, all required sources, approved costs and no unclassified items; never trust confirmation alone. No silent overwrite of older close.

#### `POST /api/web/v1/organizations/{org_id}/finance/period-closes/{close_id}/reopen`

Reopen with audit, retain old snapshot.

- Право: `finance.close`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: PeriodClose`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.close_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Reopen with audit, retain old snapshot

### AI

#### `GET /api/web/v1/organizations/{org_id}/ai/consent`

AI processing setting.

- Право: `organization.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AIConsent`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

AI processing setting

#### `PUT /api/web/v1/organizations/{org_id}/ai/consent`

Owner changes AI consent.

- Право: `ai.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AIConsentWrite`. Ответ: `200`, `data: AIConsent`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Disable stops new sends and queued tasks; cannot recall already transmitted provider request.

#### `POST /api/web/v1/organizations/{org_id}/ai/requests`

Queue grounded analysis.

- Право: `ai.use`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AIRequestWrite`. Ответ: `202`, `data: AIRequest`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `410`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Validate report ownership/snapshot/permissions, reserve budget atomically, no direct SQL or write tools. Do not accept model/provider URL or tenant ID from model.

#### `GET /api/web/v1/organizations/{org_id}/ai/requests`

AI analysis history.

- Право: `ai.use`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AIRequestList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

AI analysis history

#### `GET /api/web/v1/organizations/{org_id}/ai/requests/{ai_id}`

Poll AI analysis.

- Право: `ai.use`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AIRequest`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.ai_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Poll AI analysis

#### `POST /api/web/v1/organizations/{org_id}/ai/requests/{ai_id}/cancel`

Cancel queued AI analysis.

- Право: `ai.use`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `Reason`. Ответ: `200`, `data: AIRequest`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.ai_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Queued only; running returns INVALID_STATE and may incur provider cost.

#### `POST /api/web/v1/organizations/{org_id}/ai/requests/{ai_id}/feedback`

Rate AI answer.

- Право: `ai.use`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AIFeedback`. Ответ: `200`, `data: Ack`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.ai_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Rate AI answer

#### `GET /api/web/v1/organizations/{org_id}/ai/usage`

AI usage and budget.

- Право: `ai.manage`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AIUsage`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.month!`: `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]|1[0-2])$"}`.

AI usage and budget

### Collaboration

#### `GET /api/web/v1/organizations/{org_id}/tasks`

Tasks.

- Право: `tasks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: TaskList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.status`: `{"type": "string", "enum": ["open", "in_progress", "done", "cancelled"]}`.

Tasks

#### `POST /api/web/v1/organizations/{org_id}/tasks`

Create task explicitly.

- Право: `tasks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `TaskWrite`. Ответ: `201`, `data: Task`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create task explicitly

#### `GET /api/web/v1/organizations/{org_id}/tasks/{task_id}`

Task detail.

- Право: `tasks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Task`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.task_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Task detail

#### `PATCH /api/web/v1/organizations/{org_id}/tasks/{task_id}`

Update task.

- Право: `tasks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `TaskPatch`. Ответ: `200`, `data: Task`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.task_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Update task

#### `GET /api/web/v1/organizations/{org_id}/tasks/{task_id}/comments`

Task comments.

- Право: `tasks.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: CommentList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.task_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Task comments

#### `POST /api/web/v1/organizations/{org_id}/tasks/{task_id}/comments`

Comment on task.

- Право: `tasks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CommentWrite`. Ответ: `201`, `data: Comment`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.task_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Comment on task

#### `PUT /api/web/v1/organizations/{org_id}/tasks/{task_id}/comments/{comment_id}`

Edit own comment.

- Право: `tasks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `CommentWrite`. Ответ: `200`, `data: Comment`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.task_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.comment_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Author only; audit retained.

#### `DELETE /api/web/v1/organizations/{org_id}/tasks/{task_id}/comments/{comment_id}`

Delete own comment.

- Право: `tasks.write`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.task_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.comment_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Author or organization admin; audit retained.

#### `GET /api/web/v1/organizations/{org_id}/alert-rules`

Configured alert rules.

- Право: `alerts.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AlertRuleList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Configured alert rules

#### `POST /api/web/v1/organizations/{org_id}/alert-rules`

Create threshold rule.

- Право: `alerts.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AlertRuleWrite`. Ответ: `201`, `data: AlertRule`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create threshold rule

#### `PUT /api/web/v1/organizations/{org_id}/alert-rules/{rule_id}`

Replace threshold rule.

- Право: `alerts.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `AlertRuleWrite`. Ответ: `200`, `data: AlertRule`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.rule_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Only allowed metric, cabinet and unit; incomplete data does not trigger misleading zero-based alerts.

#### `DELETE /api/web/v1/organizations/{org_id}/alert-rules/{rule_id}`

Delete threshold rule.

- Право: `alerts.manage`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.rule_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Delete threshold rule

#### `GET /api/web/v1/organizations/{org_id}/alerts`

Rule-based alerts.

- Право: `alerts.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AlertList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Rule-based alerts

#### `POST /api/web/v1/organizations/{org_id}/alerts/{alert_id}/acknowledge`

Acknowledge alert.

- Право: `alerts.read`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Alert`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.alert_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Acknowledge alert

#### `GET /api/web/v1/organizations/{org_id}/notification-settings`

Own notification preferences.

- Право: `session`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: NotificationSettings`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Own notification preferences

#### `PUT /api/web/v1/organizations/{org_id}/notification-settings`

Replace own preferences.

- Право: `session`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `NotificationSettingsWrite`. Ответ: `200`, `data: NotificationSettings`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Replace own preferences

#### `GET /api/web/v1/organizations/{org_id}/saved-views`

Own saved views.

- Право: `session`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: SavedViewList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.

Own saved views

#### `POST /api/web/v1/organizations/{org_id}/saved-views`

Create own saved view.

- Право: `session`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `SavedViewWrite`. Ответ: `201`, `data: SavedView`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Create own saved view

#### `PUT /api/web/v1/organizations/{org_id}/saved-views/{view_id}`

Replace own saved view.

- Право: `session`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `SavedViewWrite`. Ответ: `200`, `data: SavedView`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.view_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Replace own saved view

#### `DELETE /api/web/v1/organizations/{org_id}/saved-views/{view_id}`

Delete own saved view.

- Право: `session`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `нет`. Ответ: `204`, без тела.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `412`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.view_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.
- `header.If-Match!`: `{"type": "string", "pattern": "^\"v[1-9][0-9]*\"$"}`. ETag read from current resource; no wildcard.

Delete own saved view

#### `GET /api/web/v1/organizations/{org_id}/audit-events`

Redacted audit events.

- Право: `audit.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: AuditEventList`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `query.limit`: `{"type": "integer", "minimum": 1, "maximum": 200, "default": 50}`.
- `query.cursor`: `{"type": "string", "maxLength": 1024}`.
- `query.sort`: `{"type": "string", "enum": ["created_at", "-created_at", "id", "-id"]}`. Default -created_at, stable id tie-breaker.
- `query.date_from`: `{"type": "string", "format": "date"}`.
- `query.date_to`: `{"type": "string", "format": "date"}`.

Redacted audit events

### Exports

#### `POST /api/web/v1/organizations/{org_id}/exports`

Queue snapshot export.

- Право: `export.create`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ExportWrite`. Ответ: `202`, `data: Export`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `410`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

All rows of snapshot, not just visible page. Column permissions checked; CSV/XLSX formula injection escaped; no secrets or hidden fields.

#### `GET /api/web/v1/organizations/{org_id}/exports/{export_id}`

Export status and short-lived link.

- Право: `export.create`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Export`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `410`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.export_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Export status and short-lived link

### Jobs

#### `GET /api/web/v1/organizations/{org_id}/jobs/{job_id}`

Poll authorized background job.

- Право: `resource-dependent`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Job`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.job_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

Organization membership alone insufficient; same cabinet and operation permissions as initiating resource.

### Sheets bridge

#### `GET /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/spreadsheet`

Bound spreadsheet and delivery status.

- Право: `sheets.read`. Авторизация: `[{"Session": []}]`.
- Тело: `нет`. Ответ: `200`, `data: Projection`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `422`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.

404 if no binding; website still functional. No API keys returned.

#### `POST /api/web/v1/organizations/{org_id}/cabinets/{cabinet_id}/spreadsheet/projections`

Queue changed blocks delivery.

- Право: `sheets.sync`. Авторизация: `[{"Session": [], "CsrfCookie": [], "CsrfHeader": []}]`.
- Тело: `ProjectionRequest`. Ответ: `202`, `data: Job`.
- Ошибки HTTP: `400`, `401`, `403`, `404`, `405`, `409`, `413`, `415`, `422`, `428`, `429`, `500`, `503`.
- `path.org_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `path.cabinet_id!`: `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}`.
- `header.Idempotency-Key!`: `{"type": "string", "minLength": 16, "maxLength": 128}`. Unique per logical mutation; retain >=24h; reuse only for identical retries.

Requires sheets entitlement; does not create/delete a file, alter selectors or trigger WB collection.

## Схемы

JSON Schema из OpenAPI определяет типы, длины, enum и nullable. Для каждого объекта запрещены неизвестные поля.
Отсутствие поля отличается от null. PUT заменяет редактируемые поля целиком; PATCH меняет только переданные.

### FieldError



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `pointer` | да | `{"type": "string", "description": "JSON Pointer, e.g. /items/0/value; /query/limit for query errors"}` |
| `code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `message` | да | `{"type": "string", "maxLength": 2000}` |

### Error



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `message` | да | `{"type": "string", "maxLength": 2000}` |
| `request_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `retryable` | да | `{"type": "boolean"}` |
| `field_errors` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/FieldError"}, "minItems": 0, "maxItems": 100}` |
| `current_version` | нет | `{"type": "integer", "minimum": 1}` |
| `retry_after_seconds` | нет | `{"type": "integer", "minimum": 1}` |

### ErrorEnvelope



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `error` | да | `{"$ref": "#/components/schemas/Error"}` |

### Meta



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `request_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `next_cursor` | нет | `{"anyOf": [{"type": "string", "maxLength": 1024}, {"type": "null"}]}` |

### Coverage



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `dataset` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `status` | да | `{"type": "string", "enum": ["complete", "partial", "missing", "stale", "not_applicable"]}` |
| `available_from` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `available_to` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `missing_dates` | да | `{"type": "array", "items": {"type": "string", "format": "date"}, "minItems": 0, "maxItems": 366}` |
| `updated_at` | да | `{"anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]}` |

### ReportMeta



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `request_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `report_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `data_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `calculation_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `as_of` | да | `{"type": "string", "format": "date-time"}` |
| `timezone` | да | `{"type": "string", "enum": ["Europe/Moscow"]}` |
| `coverage` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Coverage"}, "minItems": 0, "maxItems": 20}` |
| `warnings` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 30}` |
| `next_cursor` | да | `{"anyOf": [{"type": "string", "maxLength": 1024}, {"type": "null"}]}` |

### Link



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `resource_type` | да | `{"type": "string", "enum": ["product", "group", "report", "cash_transaction", "accrual", "supply_plan", "plan", "cabinet", "import", "export", "ai_request"]}` |
| `resource_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |

### Job



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `kind` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `status` | да | `{"type": "string", "enum": ["queued", "running", "succeeded", "failed", "cancelled"]}` |
| `progress` | да | `{"type": "integer", "minimum": 0, "maximum": 100}` |
| `created_at` | да | `{"type": "string", "format": "date-time"}` |
| `finished_at` | да | `{"anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]}` |
| `result` | да | `{"anyOf": [{"$ref": "#/components/schemas/Link"}, {"type": "null"}]}` |
| `error` | да | `{"anyOf": [{"$ref": "#/components/schemas/Error"}, {"type": "null"}]}` |
| `next_poll_after_seconds` | да | `{"type": "integer", "minimum": 2, "maximum": 60}` |

### AsyncAccepted



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `job` | да | `{"$ref": "#/components/schemas/Job"}` |

### Permission

Empty cabinet_ids means organization scope only, never all cabinets implicitly.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `cabinet_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 50}` |

### User



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `display_name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `telegram_id` | да | `{"type": "string", "pattern": "^[0-9]+$"}` |

### Session



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `user` | да | `{"$ref": "#/components/schemas/User"}` |
| `expires_at` | да | `{"type": "string", "format": "date-time"}` |
| `organization_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 100}` |

### Csrf



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `csrf_token` | да | `{"type": "string", "minLength": 32, "maxLength": 256}` |
| `expires_at` | да | `{"type": "string", "format": "date-time"}` |

### ChallengeCreate



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `return_path` | нет | `{"type": "string", "description": "Same-origin relative path only.", "pattern": "^/[^/].*$", "maxLength": 300}` |

### Challenge



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `status` | да | `{"type": "string", "enum": ["pending", "approved", "denied", "consumed", "expired"]}` |
| `bot_url` | да | `{"type": "string", "format": "uri"}` |
| `comparison_code` | да | `{"type": "string", "pattern": "^[0-9]{6}$"}` |
| `expires_at` | да | `{"type": "string", "format": "date-time"}` |
| `user` | да | `{"anyOf": [{"$ref": "#/components/schemas/User"}, {"type": "null"}]}` |

### LoginExchange



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `challenge_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `expected_telegram_id` | да | `{"type": "string", "pattern": "^[0-9]+$"}` |

### LoginApproval



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `event_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `challenge_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `telegram_id` | да | `{"type": "string", "pattern": "^[0-9]+$"}` |
| `display_name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `decision` | да | `{"type": "string", "enum": ["approve", "deny"]}` |
| `comparison_code` | да | `{"type": "string", "pattern": "^[0-9]{6}$"}` |

### OrganizationWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `timezone` | да | `{"type": "string", "enum": ["Europe/Moscow"]}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |

### Organization



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `timezone` | да | `{"type": "string", "enum": ["Europe/Moscow"]}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |
| `permissions` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Permission"}, "minItems": 0, "maxItems": 60}` |

### MemberWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `role` | да | `{"type": "string", "enum": ["owner", "admin", "analyst", "financier", "viewer"]}` |
| `cabinet_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 50}` |
| `permissions` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 60}` |

### Member



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `user` | да | `{"$ref": "#/components/schemas/User"}` |
| `role` | да | `{"type": "string", "enum": ["owner", "admin", "analyst", "financier", "viewer"]}` |
| `cabinet_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 50}` |
| `permissions` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 60}` |

### InvitationWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `role` | да | `{"type": "string", "enum": ["admin", "analyst", "financier", "viewer"]}` |
| `cabinet_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 50}` |
| `permissions` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 60}` |
| `telegram_id` | да | `{"type": "string", "pattern": "^[0-9]+$"}` |

### Invitation



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `status` | да | `{"type": "string", "enum": ["pending", "accepted", "revoked", "expired"]}` |
| `token` | нет | `{"type": "string", "description": "Only returned on creation, not list/read.", "maxLength": 256}` |
| `expires_at` | да | `{"type": "string", "format": "date-time"}` |

### InvitationAccept



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `token` | да | `{"type": "string", "minLength": 32, "maxLength": 256}` |

### CabinetWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `wb_api_key` | да | `{"type": "string", "description": "Write-only, redact from logging.", "minLength": 20, "maxLength": 8192, "writeOnly": true}` |

### CabinetPatch



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |

### KeyRotate



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `wb_api_key` | да | `{"type": "string", "minLength": 20, "maxLength": 8192, "writeOnly": true}` |

### Cabinet



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `marketplace` | да | `{"type": "string", "enum": ["wb"]}` |
| `seller_sid` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |
| `status` | да | `{"type": "string", "enum": ["validating", "syncing", "ready", "partial", "key_required", "disabled"]}` |
| `coverage` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Coverage"}, "minItems": 0, "maxItems": 20}` |
| `spreadsheet_connected` | да | `{"type": "boolean"}` |

### SyncRequest



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `datasets` | да | `{"type": "array", "items": {"type": "string", "enum": ["funnel", "ads", "stocks", "finance", "orders", "sales"]}, "minItems": 1, "maxItems": 6}` |
| `date_from` | да | `{"type": "string", "format": "date"}` |
| `date_to` | да | `{"type": "string", "format": "date"}` |

### ProductPatch

Omitted field unchanged; null clears only nullable fields; at least one field required.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `current_cost` | нет | `{"anyOf": [{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}, {"type": "null"}]}` |
| `active` | нет | `{"type": "boolean"}` |
| `group_ids` | нет | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 20}` |
| `units_per_box` | нет | `{"anyOf": [{"type": "integer", "minimum": 1, "maximum": 100000}, {"type": "null"}]}` |
| `supplier_days` | нет | `{"type": "integer", "minimum": 0, "maximum": 365}` |
| `delivery_days` | нет | `{"type": "integer", "minimum": 0, "maximum": 365}` |
| `decision_days` | нет | `{"type": "integer", "minimum": 0, "maximum": 90}` |

### Product

One sellable variant. Sensitive current_cost requires costs.read; null plus permission warning if omitted by policy.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `cabinet_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `nm_id` | да | `{"type": "string", "pattern": "^[0-9]+$"}` |
| `vendor_code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `barcode` | да | `{"anyOf": [{"type": "string", "maxLength": 64}, {"type": "null"}]}` |
| `size` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |
| `brand` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `category` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `image_url` | да | `{"anyOf": [{"type": "string", "format": "uri"}, {"type": "null"}]}` |
| `current_cost` | да | `{"anyOf": [{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}, {"type": "null"}]}` |
| `active` | да | `{"type": "boolean"}` |
| `group_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 20}` |
| `units_per_box` | да | `{"anyOf": [{"type": "integer", "minimum": 1, "maximum": 100000}, {"type": "null"}]}` |
| `supplier_days` | да | `{"type": "integer", "minimum": 0, "maximum": 365}` |
| `delivery_days` | да | `{"type": "integer", "minimum": 0, "maximum": 365}` |
| `decision_days` | да | `{"type": "integer", "minimum": 0, "maximum": 90}` |

### ProductBatchItem



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `expected_version` | да | `{"type": "integer", "minimum": 1}` |
| `changes` | да | `{"$ref": "#/components/schemas/ProductPatch"}` |

### ProductBatch



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/ProductBatchItem"}, "minItems": 1, "maxItems": 50}` |

### ProductBatchResult



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Product"}, "minItems": 1, "maxItems": 50}` |
| `projection_status` | да | `{"type": "string", "enum": ["not_connected", "pending"]}` |

### GroupWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `product_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 500}` |

### Group



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `kind` | да | `{"type": "string", "enum": ["custom", "wb_cluster"]}` |
| `product_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 500}` |

### NoteWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `entity_type` | да | `{"type": "string", "enum": ["product", "group", "cabinet"]}` |
| `entity_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `report_date` | да | `{"type": "string", "format": "date"}` |
| `text` | да | `{"type": "string", "maxLength": 4000}` |

### Note



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `entity_type` | да | `{"type": "string", "enum": ["product", "group", "cabinet"]}` |
| `entity_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `report_date` | да | `{"type": "string", "format": "date"}` |
| `text` | да | `{"type": "string", "maxLength": 4000}` |
| `author_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `updated_at` | да | `{"type": "string", "format": "date-time"}` |

### AnalyticsQuery

Defaults: granularity=day, group_by=none, active_only=false, limit=50. Date range inclusive <=366 days. Comparison dates must be paired. Response cursor binds complete query and snapshot.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `cabinet_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 1, "maxItems": 50}` |
| `date_from` | да | `{"type": "string", "format": "date"}` |
| `date_to` | да | `{"type": "string", "format": "date"}` |
| `compare_from` | нет | `{"type": "string", "format": "date"}` |
| `compare_to` | нет | `{"type": "string", "format": "date"}` |
| `product_ids` | нет | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 100}` |
| `group_ids` | нет | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 20}` |
| `brands` | нет | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 20}` |
| `categories` | нет | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 20}` |
| `active_only` | нет | `{"type": "boolean"}` |
| `metrics` | нет | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 1, "maxItems": 40}` |
| `granularity` | нет | `{"type": "string", "enum": ["day", "week", "month", "total"]}` |
| `group_by` | нет | `{"type": "string", "enum": ["cabinet", "product", "group", "campaign", "warehouse", "none"]}` |
| `drr_basis` | нет | `{"type": "string", "enum": ["orders", "buyouts", "organic_orders"]}` |
| `abc_basis` | нет | `{"type": "string", "enum": ["margin", "buyout_revenue", "order_revenue"]}` |
| `data_version` | нет | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `limit` | нет | `{"type": "integer", "minimum": 1, "maximum": 200}` |
| `cursor` | нет | `{"type": "string", "maxLength": 1024}` |

### Metric



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `value` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `unit` | да | `{"type": "string", "enum": ["rub", "count", "ratio", "days", "score", "liters"]}` |
| `status` | да | `{"type": "string", "enum": ["ok", "partial", "missing", "undefined", "restricted"]}` |
| `comparison_value` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `delta` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `delta_ratio` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `evidence_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |

### ReportRow



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `entity_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `label` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `date` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `metrics` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Metric"}, "minItems": 0, "maxItems": 40}` |

### Report



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `totals` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Metric"}, "minItems": 0, "maxItems": 40}` |
| `rows` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/ReportRow"}, "minItems": 0, "maxItems": 200}` |
| `meta` | да | `{"$ref": "#/components/schemas/ReportMeta"}` |

### MetricDefinition



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `unit` | да | `{"type": "string", "enum": ["rub", "count", "ratio", "days", "score", "liters"]}` |
| `formula` | да | `{"type": "string", "maxLength": 2000}` |
| `aggregation` | да | `{"type": "string", "enum": ["sum", "last", "ratio_of_sums", "weighted", "custom"]}` |
| `required_datasets` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 20}` |
| `calculation_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `required_permission` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |

### Evidence



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `report_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `metric_code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `entity_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `date_from` | да | `{"type": "string", "format": "date"}` |
| `date_to` | да | `{"type": "string", "format": "date"}` |
| `value` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `unit` | да | `{"type": "string", "enum": ["rub", "count", "ratio", "days", "score", "liters"]}` |
| `formula` | да | `{"type": "string", "maxLength": 2000}` |
| `source_datasets` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 20}` |
| `source_record_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 100}` |
| `sources_truncated` | да | `{"type": "boolean"}` |
| `data_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `calculation_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `limitations` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 20}` |

### ABCRow



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `abc_margin` | да | `{"anyOf": [{"type": "string", "enum": ["A", "B", "C"]}, {"type": "null"}]}` |
| `abc_buyouts` | да | `{"anyOf": [{"type": "string", "enum": ["A", "B", "C"]}, {"type": "null"}]}` |
| `abc_orders` | да | `{"anyOf": [{"type": "string", "enum": ["A", "B", "C"]}, {"type": "null"}]}` |
| `xyz` | да | `{"anyOf": [{"type": "string", "enum": ["X", "Y", "Z"]}, {"type": "null"}]}` |
| `cv` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `reason_codes` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 10}` |

### ABCReport



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `rows` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/ABCRow"}, "minItems": 0, "maxItems": 200}` |
| `meta` | да | `{"$ref": "#/components/schemas/ReportMeta"}` |

### HeatCell



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `weekday` | да | `{"type": "integer", "minimum": 1, "maximum": 7}` |
| `hour` | да | `{"type": "integer", "minimum": 0, "maximum": 23}` |
| `value` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `observed_days` | да | `{"type": "integer", "minimum": 0}` |
| `status` | да | `{"type": "string", "enum": ["ok", "partial", "missing"]}` |

### Heatmap



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `metric` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `unit` | да | `{"type": "string", "enum": ["rub", "count"]}` |
| `cells` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/HeatCell"}, "minItems": 168, "maxItems": 168}` |
| `meta` | да | `{"$ref": "#/components/schemas/ReportMeta"}` |

### ExternalCampaignWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `channel` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `starts_on` | да | `{"type": "string", "format": "date"}` |
| `ends_on` | да | `{"type": "string", "format": "date"}` |
| `blogger_order_date` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `product_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 1, "maxItems": 50}` |
| `cost` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `url` | да | `{"anyOf": [{"type": "string", "format": "uri"}, {"type": "null"}]}` |
| `product_ordered` | да | `{"type": "boolean"}` |
| `product_gifted` | да | `{"type": "boolean"}` |
| `note` | да | `{"type": "string", "maxLength": 2000}` |

### ExternalCampaign



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `channel` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `starts_on` | да | `{"type": "string", "format": "date"}` |
| `ends_on` | да | `{"type": "string", "format": "date"}` |
| `blogger_order_date` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `product_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 1, "maxItems": 50}` |
| `cost` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `url` | да | `{"anyOf": [{"type": "string", "format": "uri"}, {"type": "null"}]}` |
| `product_ordered` | да | `{"type": "boolean"}` |
| `product_gifted` | да | `{"type": "boolean"}` |
| `note` | да | `{"type": "string", "maxLength": 2000}` |
| `finance_link_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `status` | да | `{"type": "string", "enum": ["active", "archived"]}` |

### OrderAdjustmentWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `date` | да | `{"type": "string", "format": "date"}` |
| `quantity` | да | `{"type": "integer", "minimum": 1, "maximum": 1000000}` |
| `kind` | да | `{"type": "string", "enum": ["artificial_order", "giveaway"]}` |
| `note` | да | `{"type": "string", "maxLength": 2000}` |

### OrderAdjustment



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `date` | да | `{"type": "string", "format": "date"}` |
| `quantity` | да | `{"type": "integer", "minimum": 1, "maximum": 1000000}` |
| `kind` | да | `{"type": "string", "enum": ["artificial_order", "giveaway"]}` |
| `note` | да | `{"type": "string", "maxLength": 2000}` |
| `status` | да | `{"type": "string", "enum": ["active", "reversed"]}` |

### Reason



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `reason` | да | `{"type": "string", "minLength": 3, "maxLength": 1000}` |

### Campaign



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `campaign_type` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `product_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 500}` |
| `wb_status` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `updated_at` | да | `{"type": "string", "format": "date-time"}` |

### Stock



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `warehouse_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `warehouse_name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `source` | да | `{"type": "string", "enum": ["wb", "fbs", "own"]}` |
| `as_of` | да | `{"type": "string", "format": "date-time"}` |
| `on_hand` | да | `{"type": "integer", "minimum": 0}` |
| `reserved` | да | `{"type": "integer", "minimum": 0}` |
| `available` | да | `{"type": "integer", "minimum": 0}` |
| `in_transit` | да | `{"type": "integer", "minimum": 0}` |
| `days_cover` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `status` | да | `{"type": "string", "enum": ["ok", "stale", "missing"]}` |

### WarehouseWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `kind` | да | `{"type": "string", "enum": ["own", "fulfillment"]}` |

### Warehouse



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `kind` | да | `{"type": "string", "enum": ["own", "fulfillment", "wb", "fbs"]}` |
| `external_id` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |
| `status` | да | `{"type": "string", "enum": ["active", "archived"]}` |

### StockMovementWrite

Nonzero signed quantity: receipt positive; shipment/writeoff negative; adjustment signed. Never directly alters WB snapshots.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `warehouse_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `occurred_on` | да | `{"type": "string", "format": "date"}` |
| `kind` | да | `{"type": "string", "enum": ["receipt", "shipment", "writeoff", "adjustment"]}` |
| `quantity` | да | `{"type": "integer", "minimum": -1000000, "maximum": 1000000}` |
| `note` | да | `{"type": "string", "maxLength": 2000}` |

### StockMovement



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `warehouse_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `occurred_on` | да | `{"type": "string", "format": "date"}` |
| `kind` | да | `{"type": "string", "enum": ["receipt", "shipment", "writeoff", "adjustment"]}` |
| `quantity` | да | `{"type": "integer", "minimum": -1000000, "maximum": 1000000}` |
| `note` | да | `{"type": "string", "maxLength": 2000}` |
| `status` | да | `{"type": "string", "enum": ["posted", "reversed"]}` |

### ReservationWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `warehouse_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `quantity` | да | `{"type": "integer", "minimum": 1, "maximum": 1000000}` |
| `supply_plan_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |

### Reservation



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `warehouse_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `quantity` | да | `{"type": "integer", "minimum": 1, "maximum": 1000000}` |
| `supply_plan_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `status` | да | `{"type": "string", "enum": ["active", "released"]}` |

### SupplyItem



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `warehouse_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `quantity` | да | `{"type": "integer", "minimum": 1, "maximum": 1000000}` |
| `boxes` | да | `{"type": "integer", "minimum": 1, "maximum": 100000}` |
| `ship_on` | да | `{"type": "string", "format": "date"}` |
| `expected_on` | да | `{"type": "string", "format": "date"}` |
| `estimated_cost` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |

### SupplyWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/SupplyItem"}, "minItems": 1, "maxItems": 200}` |
| `basis_report_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |

### SupplyPlan



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/SupplyItem"}, "minItems": 1, "maxItems": 200}` |
| `basis_report_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `status` | да | `{"type": "string", "enum": ["draft", "confirmed", "cancelled"]}` |
| `external_booking` | да | `{"type": "string", "enum": ["not_sent"]}` |

### SupplyQuery



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `date_from` | да | `{"type": "string", "format": "date"}` |
| `date_to` | да | `{"type": "string", "format": "date"}` |
| `coverage_days` | да | `{"type": "integer", "minimum": 1, "maximum": 180}` |
| `safety_days` | да | `{"type": "integer", "minimum": 0, "maximum": 90}` |
| `product_ids` | нет | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 100}` |
| `budget` | нет | `{"anyOf": [{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}, {"type": "null"}]}` |

### SupplyRecommendation



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `warehouse_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `quantity` | да | `{"type": "integer", "minimum": 0}` |
| `boxes` | да | `{"type": "integer", "minimum": 0}` |
| `stockout_on` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `ship_on` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `estimated_cost` | да | `{"anyOf": [{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}, {"type": "null"}]}` |
| `reason_codes` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 20}` |

### SupplyReport



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/SupplyRecommendation"}, "minItems": 0, "maxItems": 200}` |
| `meta` | да | `{"$ref": "#/components/schemas/ReportMeta"}` |

### PlanCreate



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `month` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `scenario` | да | `{"type": "string", "enum": ["base"], "description": "Compatibility field only. No scenario chooser or bulk scenario action in planning."}` |
| `copy_from_plan_id` | нет | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |

### Plan



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `month` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `scenario` | да | `{"type": "string", "enum": ["base"], "description": "Compatibility field only; versions are drafts and publications, not alternative scenarios."}` |
| `status` | да | `{"type": "string", "enum": ["draft", "published", "superseded"]}` |
| `published_at` | да | `{"anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]}` |

### PlanDay



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `date` | да | `{"type": "string", "format": "date"}` |
| `quantity` | да | `{"type": "integer", "minimum": 0, "maximum": 100000000}` |

### PlanItem

Exactly all real dates of plan month, unique. month_quantity is derived, never a conflicting input.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `days` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PlanDay"}, "minItems": 28, "maxItems": 31}` |
| `average_price` | да | `{"anyOf": [{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}, {"type": "null"}]}` |
| `buyout_ratio` | да | `{"anyOf": [{"type": "number", "minimum": 0, "maximum": 1}, {"type": "null"}]}` |
| `internal_ads_budget` | да | `{"anyOf": [{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}, {"type": "null"}]}` |
| `external_ads_budget` | да | `{"anyOf": [{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}, {"type": "null"}]}` |

### PlanItemsWrite

Atomic replacement of listed product rows only; unlisted rows untouched.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PlanItem"}, "minItems": 1, "maxItems": 50}` |

### PlanBudget



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `category_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |

### PlanBudgetsWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PlanBudget"}, "minItems": 0, "maxItems": 100}` |

### PublishPlan

Null/null only if month has no published plan. Conflict if publication changed.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `expected_active_plan_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `expected_active_plan_version` | да | `{"anyOf": [{"type": "integer", "minimum": 1}, {"type": "null"}]}` |

### PlanValidation



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `valid` | да | `{"type": "boolean"}` |
| `errors` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/FieldError"}, "minItems": 0, "maxItems": 100}` |
| `warnings` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 30}` |
| `month_quantity` | да | `{"type": "integer", "minimum": 0}` |

### UnitWarehouseAllocation

Элемент `UnitInput.warehouses`: `warehouse_id` (обязательный ID доступного склада),
`share` (обязательное JSON-число >0 и <=1). От 1 до 6 уникальных складов, сумма
долей =1 с допуском 1e-6; проверка суммы серверная, не только JSON Schema.

### UnitTariffBreakdown

Элемент `UnitResult.tariff_breakdown`, от 1 до 6 записей. Все поля обязательны:
`warehouse_id`, `snapshot_id`, `tariff_date` (YYYY-MM-DD), `fetched_at` (date-time),
`share` (>0…1), `forward_per_attempt`, `return_per_attempt`, `storage_per_day`,
`acceptance_per_unit` (неотрицательные деньги в RUB decimal-строках до 6 дробных знаков; UnitRate),
`acceptance_coefficient` (число >=0), `commission_ratio` (число 0…1),
`coefficients_included` (boolean), `source` (`wb_tariffs` или `demo`).
Ставки до взвешивания долями. Снимок хранит также исходные базы, предмет и схему.
Production не заменяет ошибку источника фиктивным снимком `demo`.

### UnitRate

Неотрицательная десятичная строка RUB без экспоненты, до 6 дробных знаков.
Пример: `"0.125"`. Округлять денежный итог, не промежуточную дневную ставку.

### UnitInput

Proposed template-compatible estimate, not tax accounting. sale_price must be positive. Category must uniquely resolve to a WB subject available in this cabinet. Unique warehouses, positive shares summing to 1 within 1e-6, same cabinet scope. Logistics, storage, acceptance and commission are calculated server-side from immutable tariff snapshots, never supplied as costs by the client. Missing/stale/inapplicable tariffs return 409 DATA_INCOMPLETE, not zeros. See ../WEBSITE_METRIC_PARITY.md for formulas, limitations and release approval requirements.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `sale_price` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `unit_cost` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `category` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `mode` | да | `{"type": "string", "enum": ["FBO", "FBS"]}` |
| `tariff_date` | да | `{"type": "string", "format": "date"}` |
| `delivery_to_wb` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `packaging` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `width_cm` | да | `{"type": "number", "exclusiveMinimum": 0, "maximum": 1000}` |
| `length_cm` | да | `{"type": "number", "exclusiveMinimum": 0, "maximum": 1000}` |
| `height_cm` | да | `{"type": "number", "exclusiveMinimum": 0, "maximum": 1000}` |
| `warehouses` | да | `{"type": "array", "minItems": 1, "maxItems": 6, "items": {"$ref": "#/components/schemas/UnitWarehouseAllocation"}}` |
| `logistics_index` | да | `{"type": "number", "exclusiveMinimum": 0, "maximum": 100}` |
| `irp_ratio` | да | `{"type": "number", "minimum": 0, "maximum": 1}` |
| `storage_days` | да | `{"type": "integer", "minimum": 0, "maximum": 3650}` |
| `acquiring_ratio` | да | `{"type": "number", "minimum": 0, "maximum": 1}` |
| `buyout_ratio` | да | `{"type": "number", "exclusiveMinimum": 0, "maximum": 1}` |
| `spp_ratio` | да | `{"type": "number", "minimum": 0, "maximum": 1}` |
| `drr_ratio` | да | `{"type": "number", "minimum": 0, "maximum": 1}` |
| `tax_ratio` | да | `{"type": "number", "minimum": 0, "maximum": 1}` |
| `quantity` | да | `{"type": "integer", "minimum": 1, "maximum": 10000000}` |
| `formula_version` | да | `{"type": "string", "enum": ["template_unit_v1"]}` |

### UnitResult



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `inputs` | да | `{"$ref": "#/components/schemas/UnitInput"}` |
| `metrics` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Metric"}, "minItems": 0, "maxItems": 40}` |
| `tariff_breakdown` | да | `{"type": "array", "minItems": 1, "maxItems": 6, "items": {"$ref": "#/components/schemas/UnitTariffBreakdown"}}` |
| `formula_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `warnings` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 20}` |
| `meta` | да | `{"$ref": "#/components/schemas/ReportMeta"}` |

### UnitScenarioWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `inputs` | да | `{"$ref": "#/components/schemas/UnitInput"}` |

### UnitScenario



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `inputs` | да | `{"$ref": "#/components/schemas/UnitInput"}` |
| `status` | да | `{"type": "string", "enum": ["draft", "archived"]}` |

### AccountWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |
| `opening_date` | да | `{"type": "string", "format": "date"}` |
| `opening_balance` | да | `{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}` |

### Account



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |
| `opening_date` | да | `{"type": "string", "format": "date"}` |
| `opening_balance` | да | `{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}` |
| `status` | да | `{"type": "string", "enum": ["active", "archived"]}` |

### CounterpartyWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `external_ref` | да | `{"anyOf": [{"type": "string", "maxLength": 100}, {"type": "null"}]}` |

### Counterparty



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `external_ref` | да | `{"anyOf": [{"type": "string", "maxLength": 100}, {"type": "null"}]}` |
| `status` | да | `{"type": "string", "enum": ["active", "archived"]}` |

### CategoryWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `cashflow_section` | да | `{"type": "string", "enum": ["operating", "investing", "financing", "internal"]}` |
| `pnl_section` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |
| `recognition` | да | `{"type": "string", "enum": ["cash_only", "accrual_only", "linked"]}` |
| `requires_allocation` | да | `{"type": "boolean"}` |

### Category



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `cashflow_section` | да | `{"type": "string", "enum": ["operating", "investing", "financing", "internal"]}` |
| `pnl_section` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |
| `recognition` | да | `{"type": "string", "enum": ["cash_only", "accrual_only", "linked"]}` |
| `requires_allocation` | да | `{"type": "boolean"}` |
| `status` | да | `{"type": "string", "enum": ["active", "archived"]}` |

### CashWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `account_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `cabinet_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `paid_on` | да | `{"type": "string", "format": "date"}` |
| `direction` | да | `{"type": "string", "enum": ["in", "out"]}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `category_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `counterparty_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `description` | да | `{"type": "string", "maxLength": 2000}` |
| `settlement_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `attachment_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 10}` |

### CashTransaction



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `account_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `cabinet_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `paid_on` | да | `{"type": "string", "format": "date"}` |
| `direction` | да | `{"type": "string", "enum": ["in", "out"]}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `category_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `counterparty_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `description` | да | `{"type": "string", "maxLength": 2000}` |
| `settlement_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `attachment_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 10}` |
| `status` | да | `{"type": "string", "enum": ["draft", "posted", "reversed"]}` |
| `reversal_of` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |

### AccrualWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `cabinet_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `period` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `kind` | да | `{"type": "string", "enum": ["income", "expense"]}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `category_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `counterparty_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `description` | да | `{"type": "string", "maxLength": 2000}` |
| `source_type` | да | `{"type": "string", "enum": ["manual", "external_campaign"]}` |
| `source_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `attachment_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 10}` |

### Accrual



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `cabinet_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `period` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `kind` | да | `{"type": "string", "enum": ["income", "expense"]}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `category_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `counterparty_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `description` | да | `{"type": "string", "maxLength": 2000}` |
| `source_type` | да | `{"type": "string", "enum": ["manual", "external_campaign"]}` |
| `source_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `attachment_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 10}` |
| `status` | да | `{"type": "string", "enum": ["draft", "posted", "reversed"]}` |
| `reversal_of` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |

### TransferWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `from_account_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `to_account_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `paid_on` | да | `{"type": "string", "format": "date"}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `description` | да | `{"type": "string", "maxLength": 2000}` |

### Transfer



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `from_account_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `to_account_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `paid_on` | да | `{"type": "string", "format": "date"}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `description` | да | `{"type": "string", "maxLength": 2000}` |
| `outgoing_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `incoming_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `status` | да | `{"type": "string", "enum": ["posted", "reversed"]}` |

### AllocationItem



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `cabinet_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |

### AllocationsWrite

Amounts sum to accrual amount; only draft accrual; unique cabinets.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/AllocationItem"}, "minItems": 1, "maxItems": 50}` |

### Settlement



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `counterparty_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `cabinet_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `expected_amount` | да | `{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}` |
| `matched_amount` | да | `{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}` |
| `difference` | да | `{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}` |
| `source_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 200}` |

### SettlementMatch



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `cash_transaction_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `expected_cash_version` | да | `{"type": "integer", "minimum": 1}` |

### FinanceQuery

Defaults: all permitted cabinets, include_unallocated=true only for finance org readers, granularity=month. Report states actual included scope.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `date_from` | да | `{"type": "string", "format": "date"}` |
| `date_to` | да | `{"type": "string", "format": "date"}` |
| `cabinet_ids` | нет | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 50}` |
| `include_unallocated` | нет | `{"type": "boolean"}` |
| `account_ids` | нет | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 50}` |
| `granularity` | нет | `{"type": "string", "enum": ["month", "quarter", "year"]}` |
| `mode` | да | `{"type": "string", "enum": ["operational", "management"]}` |
| `close_id` | нет | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |

### FinancialRow

period is bucket start month; period_from/to are actual inclusive bucket boundaries, clipped to query; parent rows are subtotals, not additive to their children.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `label` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `parent_code` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |
| `period` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `period_from` | да | `{"type": "string", "format": "date"}` |
| `period_to` | да | `{"type": "string", "format": "date"}` |
| `amount` | да | `{"anyOf": [{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}, {"type": "null"}]}` |
| `source_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 0, "maxItems": 100}` |
| `status` | да | `{"type": "string", "enum": ["ok", "partial", "missing"]}` |

### FinancialReport



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `rows` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/FinancialRow"}, "minItems": 0, "maxItems": 500}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |
| `mode` | да | `{"type": "string", "enum": ["operational", "management"]}` |
| `close_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `meta` | да | `{"$ref": "#/components/schemas/ReportMeta"}` |

### ReportSnapshot



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `kind` | да | `{"type": "string", "enum": ["overview", "rnp", "funnel", "prices", "abc_xyz", "heatmap", "marketing", "supply", "plan_fact", "cashflow", "pnl", "unit", "reconciliation"]}` |
| `result` | да | `{"oneOf": [{"$ref": "#/components/schemas/Report"}, {"$ref": "#/components/schemas/ABCReport"}, {"$ref": "#/components/schemas/Heatmap"}, {"$ref": "#/components/schemas/SupplyReport"}, {"$ref": "#/components/schemas/FinancialReport"}, {"$ref": "#/components/schemas/UnitResult"}, {"$ref": "#/components/schemas/Reconciliation"}]}` |

### PeriodCostItem



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `product_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `unit_cost` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `source_note` | да | `{"type": "string", "minLength": 3, "maxLength": 1000}` |

### PeriodCostsWrite

Replace listed rows of draft only; product IDs unique and all belong to organization. Does not change current_cost or historical RNP.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PeriodCostItem"}, "minItems": 1, "maxItems": 50}` |

### PeriodCosts



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `period` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `status` | да | `{"type": "string", "enum": ["draft", "approved", "superseded"]}` |
| `approved_at` | да | `{"anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]}` |

### Reconciliation



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `period` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `ready_to_close` | да | `{"type": "boolean"}` |
| `issues` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/FieldError"}, "minItems": 0, "maxItems": 100}` |
| `meta` | да | `{"$ref": "#/components/schemas/ReportMeta"}` |

### CloseRequest



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `period` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `reconciliation_report_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `data_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `cost_policy` | да | `{"type": "string", "enum": ["confirmed_period_estimate"]}` |
| `confirmation` | да | `{"type": "string", "enum": ["close_period"]}` |

### PeriodClose



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `period` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `status` | да | `{"type": "string", "enum": ["closed", "reopened"]}` |
| `data_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `calculation_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `closed_at` | да | `{"type": "string", "format": "date-time"}` |
| `cost_policy` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |

### Upload



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `content_type` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `size_bytes` | да | `{"type": "integer", "minimum": 1, "maximum": 10485760}` |
| `status` | да | `{"type": "string", "enum": ["scanning", "ready", "rejected"]}` |
| `expires_at` | да | `{"anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]}` |

### DownloadLink

Issued only after resource permissions recheck; signed URL TTL <=60 seconds; never logged.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `url` | да | `{"type": "string", "format": "uri"}` |
| `expires_at` | да | `{"type": "string", "format": "date-time"}` |

### ImportCreate



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `upload_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `account_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `column_map` | да | `{"type": "object", "additionalProperties": false, "properties": {"date": {"type": "string", "minLength": 1, "maxLength": 100}, "amount": {"type": "string", "minLength": 1, "maxLength": 100}, "direction": {"type": "string", "minLength": 1, "maxLength": 100}, "description": {"type": "string", "minLength": 1, "maxLength": 100}, "external_id": {"type": "string", "minLength": 1, "maxLength": 100}}, "required": ["date", "amount", "direction"]}` |
| `date_format` | да | `{"type": "string", "enum": ["YYYY-MM-DD", "DD.MM.YYYY"]}` |
| `decimal_separator` | да | `{"type": "string", "enum": [".", ","]}` |

### Import



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `status` | да | `{"type": "string", "enum": ["queued", "preview", "committing", "committed", "failed"]}` |
| `rows_total` | да | `{"type": "integer", "minimum": 0}` |
| `rows_valid` | да | `{"type": "integer", "minimum": 0}` |
| `rows_duplicate` | да | `{"type": "integer", "minimum": 0}` |
| `errors` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/FieldError"}, "minItems": 0, "maxItems": 100}` |
| `preview_rows` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/CashWrite"}, "minItems": 0, "maxItems": 100}` |
| `preview_hash` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |

### ImportCommit



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `preview_hash` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `duplicate_policy` | да | `{"type": "string", "enum": ["skip_confirmed_duplicates"]}` |

### Entitlements



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `products` | да | `{"type": "array", "items": {"type": "string", "enum": ["web", "sheets"]}, "minItems": 0, "maxItems": 2}` |
| `features` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 50}` |
| `cabinet_limit` | да | `{"type": "integer", "minimum": 0}` |
| `seat_limit` | да | `{"type": "integer", "minimum": 0}` |
| `ai_budget_remaining` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `web_state` | да | `{"type": "string", "enum": ["trial", "active", "grace", "expired", "none"]}` |

### Tariff



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `product` | да | `{"type": "string", "enum": ["web"]}` |
| `price` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |
| `period_months` | да | `{"type": "integer", "minimum": 1, "maximum": 12}` |
| `features` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 50}` |
| `cabinet_limit` | да | `{"type": "integer", "minimum": 1}` |
| `seat_limit` | да | `{"type": "integer", "minimum": 1}` |

### CheckoutWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `tariff_code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `return_path` | да | `{"type": "string", "pattern": "^/[^/].*$", "maxLength": 300}` |

### Checkout



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `status` | да | `{"type": "string", "enum": ["pending", "paid", "failed", "expired"]}` |
| `url` | да | `{"type": "string", "format": "uri"}` |
| `expires_at` | да | `{"type": "string", "format": "date-time"}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |

### Subscription



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `product` | да | `{"type": "string", "enum": ["web"]}` |
| `tariff_code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `state` | да | `{"type": "string", "enum": ["trial", "active", "grace", "expired", "cancelled"]}` |
| `expires_at` | да | `{"type": "string", "format": "date-time"}` |
| `auto_renew` | да | `{"type": "boolean"}` |

### AutoRenew



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `enabled` | да | `{"type": "boolean"}` |

### Payment



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `product` | да | `{"type": "string", "enum": ["web"]}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |
| `status` | да | `{"type": "string", "enum": ["pending", "succeeded", "failed", "refunded"]}` |
| `created_at` | да | `{"type": "string", "format": "date-time"}` |

### PaymentEvent

Internal normalized event only after provider verification. Client does not choose organization or product.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `event_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `payment_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `provider_payment_id` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `status` | да | `{"type": "string", "enum": ["succeeded", "failed", "refunded"]}` |
| `amount` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `currency` | да | `{"type": "string", "enum": ["RUB"]}` |
| `occurred_at` | да | `{"type": "string", "format": "date-time"}` |

### Ack



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `accepted` | да | `{"type": "boolean"}` |

### AIConsentWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `enabled` | да | `{"type": "boolean"}` |
| `policy_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |

### AIConsent



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `enabled` | да | `{"type": "boolean"}` |
| `policy_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `updated_at` | да | `{"type": "string", "format": "date-time"}` |

### AIRequestWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `question` | да | `{"type": "string", "minLength": 3, "maxLength": 2000}` |
| `report_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `kind` | да | `{"type": "string", "enum": ["explain_change", "weekly_summary", "abc", "stocks", "plan_fact"]}` |
| `conversation_id` | нет | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |

### AIFact



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `text` | да | `{"type": "string", "maxLength": 2000}` |
| `evidence_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 1, "maxItems": 20}` |

### AIAnswer



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `summary` | да | `{"type": "string", "maxLength": 2000}` |
| `facts` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/AIFact"}, "minItems": 0, "maxItems": 20}` |
| `hypotheses` | да | `{"type": "array", "items": {"type": "string", "maxLength": 2000}, "minItems": 0, "maxItems": 10}` |
| `checks` | да | `{"type": "array", "items": {"type": "string", "maxLength": 2000}, "minItems": 0, "maxItems": 10}` |
| `limitations` | да | `{"type": "array", "items": {"type": "string", "maxLength": 2000}, "minItems": 0, "maxItems": 20}` |

### AIRequest



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `conversation_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `status` | да | `{"type": "string", "enum": ["queued", "running", "succeeded", "failed", "cancelled"]}` |
| `job_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `report_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `data_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `answer` | да | `{"anyOf": [{"$ref": "#/components/schemas/AIAnswer"}, {"type": "null"}]}` |
| `error` | да | `{"anyOf": [{"$ref": "#/components/schemas/Error"}, {"type": "null"}]}` |
| `created_at` | да | `{"type": "string", "format": "date-time"}` |
| `stale` | да | `{"type": "boolean"}` |
| `usage_tokens` | да | `{"type": "integer", "minimum": 0}` |
| `cost` | да | `{"anyOf": [{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}, {"type": "null"}]}` |

### AIUsage



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `month` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |
| `requests` | да | `{"type": "integer", "minimum": 0}` |
| `input_tokens` | да | `{"type": "integer", "minimum": 0}` |
| `output_tokens` | да | `{"type": "integer", "minimum": 0}` |
| `spent` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `budget` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |
| `remaining` | да | `{"type": "string", "description": "Nonnegative RUB amount with two fractional digits.", "pattern": "^(0&#124;[1-9][0-9]*)\\.[0-9]{2}$"}` |

### AIFeedback



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `helpful` | да | `{"type": "boolean"}` |
| `comment` | нет | `{"type": "string", "maxLength": 1000}` |

### TaskWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `title` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `description` | да | `{"type": "string", "maxLength": 2000}` |
| `cabinet_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `assignee_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `due_on` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `related` | да | `{"anyOf": [{"$ref": "#/components/schemas/Link"}, {"type": "null"}]}` |

### Task



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `title` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `description` | да | `{"type": "string", "maxLength": 2000}` |
| `cabinet_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `assignee_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `due_on` | да | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `related` | да | `{"anyOf": [{"$ref": "#/components/schemas/Link"}, {"type": "null"}]}` |
| `status` | да | `{"type": "string", "enum": ["open", "in_progress", "done", "cancelled"]}` |

### TaskPatch



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `title` | нет | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `description` | нет | `{"type": "string", "maxLength": 2000}` |
| `assignee_id` | нет | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `due_on` | нет | `{"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}` |
| `status` | нет | `{"type": "string", "enum": ["open", "in_progress", "done", "cancelled"]}` |

### Alert



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `cabinet_id` | да | `{"anyOf": [{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, {"type": "null"}]}` |
| `code` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `title` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `severity` | да | `{"type": "string", "enum": ["info", "warning", "critical"]}` |
| `status` | да | `{"type": "string", "enum": ["new", "acknowledged"]}` |
| `created_at` | да | `{"type": "string", "format": "date-time"}` |
| `related` | да | `{"anyOf": [{"$ref": "#/components/schemas/Link"}, {"type": "null"}]}` |

### AlertRuleWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `cabinet_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 1, "maxItems": 50}` |
| `metric` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `operator` | да | `{"type": "string", "enum": ["gt", "lt"]}` |
| `threshold` | да | `{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}` |
| `window_days` | да | `{"type": "integer", "minimum": 1, "maximum": 90}` |
| `enabled` | да | `{"type": "boolean"}` |

### AlertRule



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `cabinet_ids` | да | `{"type": "array", "items": {"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}, "minItems": 1, "maxItems": 50}` |
| `metric` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `operator` | да | `{"type": "string", "enum": ["gt", "lt"]}` |
| `threshold` | да | `{"type": "string", "description": "Exact decimal, dot separator, no exponent. Percentages are ratios (0.15 = 15%).", "pattern": "^-?(0&#124;[1-9][0-9]*)(\\.[0-9]{1,6})?$"}` |
| `window_days` | да | `{"type": "integer", "minimum": 1, "maximum": 90}` |
| `enabled` | да | `{"type": "boolean"}` |

### CommentWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `text` | да | `{"type": "string", "minLength": 1, "maxLength": 4000}` |

### Comment



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `text` | да | `{"type": "string", "maxLength": 4000}` |
| `author_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `created_at` | да | `{"type": "string", "format": "date-time"}` |

### Capability



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `module` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `status` | да | `{"type": "string", "enum": ["available", "pilot", "planned", "disabled"]}` |
| `required_feature` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |

### NotificationSettings



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `telegram_enabled` | да | `{"type": "boolean"}` |
| `daily_digest` | да | `{"type": "boolean"}` |
| `weekly_digest` | да | `{"type": "boolean"}` |
| `quiet_from` | да | `{"type": "string", "pattern": "^([01][0-9]&#124;2[0-3]):[0-5][0-9]$"}` |
| `quiet_to` | да | `{"type": "string", "pattern": "^([01][0-9]&#124;2[0-3]):[0-5][0-9]$"}` |

### NotificationSettingsWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `telegram_enabled` | да | `{"type": "boolean"}` |
| `daily_digest` | да | `{"type": "boolean"}` |
| `weekly_digest` | да | `{"type": "boolean"}` |
| `quiet_from` | да | `{"type": "string", "pattern": "^([01][0-9]&#124;2[0-3]):[0-5][0-9]$"}` |
| `quiet_to` | да | `{"type": "string", "pattern": "^([01][0-9]&#124;2[0-3]):[0-5][0-9]$"}` |

### SavedViewWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `screen` | да | `{"type": "string", "enum": ["overview", "analytics", "marketing", "stocks", "plan_fact"]}` |
| `query` | да | `{"$ref": "#/components/schemas/AnalyticsQuery"}` |
| `columns` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 40}` |

### SavedView



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `screen` | да | `{"type": "string", "enum": ["overview", "analytics", "marketing", "stocks", "plan_fact"]}` |
| `query` | да | `{"$ref": "#/components/schemas/AnalyticsQuery"}` |
| `columns` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 40}` |
| `owner_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |

### AuditEvent



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `actor_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `action` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `resource_type` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `resource_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `created_at` | да | `{"type": "string", "format": "date-time"}` |
| `changed_fields` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 0, "maxItems": 100}` |
| `request_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |

### ExportWrite



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `report_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `format` | да | `{"type": "string", "enum": ["csv", "xlsx"]}` |
| `columns` | да | `{"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "minItems": 1, "maxItems": 40}` |

### Export



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `status` | да | `{"type": "string", "enum": ["queued", "running", "ready", "failed", "expired"]}` |
| `job_id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `download_url` | да | `{"anyOf": [{"type": "string", "description": "Short-lived authorized relative URL or signed URL.", "maxLength": 2000}, {"type": "null"}]}` |
| `expires_at` | да | `{"anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]}` |

### Projection



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `spreadsheet_url` | да | `{"type": "string", "format": "uri"}` |
| `apps_script_configured` | да | `{"type": "boolean"}` |
| `status` | да | `{"type": "string", "enum": ["idle", "pending", "running", "failed"]}` |
| `source_version` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `delivered_version` | да | `{"anyOf": [{"type": "string", "minLength": 1, "maxLength": 100}, {"type": "null"}]}` |
| `updated_at` | да | `{"anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]}` |

### ProjectionRequest



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `blocks` | да | `{"type": "array", "items": {"type": "string", "enum": ["products", "planning", "rnp", "external_ads"]}, "minItems": 1, "maxItems": 4}` |

### DeletionRequest

Owner, recent authentication, explicit all-product confirmation. Never called for cancellation of web subscription.

| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `confirmation_name` | да | `{"type": "string", "minLength": 1, "maxLength": 100}` |
| `reason` | да | `{"type": "string", "minLength": 3, "maxLength": 1000}` |

### Deletion



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `id` | да | `{"type": "string", "description": "Opaque ID. Never derive authorization from its value.", "pattern": "^[a-z][a-z0-9_]{2,79}$"}` |
| `version` | да | `{"type": "integer", "minimum": 1}` |
| `status` | да | `{"type": "string", "enum": ["scheduled", "cancelled", "running", "completed"]}` |
| `execute_after` | да | `{"type": "string", "format": "date-time"}` |

### TariffList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Tariff"}, "minItems": 0, "maxItems": 200}` |

### OrganizationList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Organization"}, "minItems": 0, "maxItems": 200}` |

### CapabilityList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Capability"}, "minItems": 0, "maxItems": 200}` |

### MemberList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Member"}, "minItems": 0, "maxItems": 200}` |

### InvitationList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Invitation"}, "minItems": 0, "maxItems": 200}` |

### CabinetList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Cabinet"}, "minItems": 0, "maxItems": 200}` |

### ProductList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Product"}, "minItems": 0, "maxItems": 200}` |

### GroupList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Group"}, "minItems": 0, "maxItems": 200}` |

### NoteList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Note"}, "minItems": 0, "maxItems": 200}` |

### MetricDefinitionList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/MetricDefinition"}, "minItems": 0, "maxItems": 200}` |

### CampaignList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Campaign"}, "minItems": 0, "maxItems": 200}` |

### ExternalCampaignList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/ExternalCampaign"}, "minItems": 0, "maxItems": 200}` |

### OrderAdjustmentList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/OrderAdjustment"}, "minItems": 0, "maxItems": 200}` |

### WarehouseList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Warehouse"}, "minItems": 0, "maxItems": 200}` |

### StockList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Stock"}, "minItems": 0, "maxItems": 200}` |

### StockMovementList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/StockMovement"}, "minItems": 0, "maxItems": 200}` |

### ReservationList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Reservation"}, "minItems": 0, "maxItems": 200}` |

### SupplyPlanList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/SupplyPlan"}, "minItems": 0, "maxItems": 200}` |

### PlanList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Plan"}, "minItems": 0, "maxItems": 200}` |

### PlanItemList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PlanItem"}, "minItems": 0, "maxItems": 200}` |

### PlanBudgetList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PlanBudget"}, "minItems": 0, "maxItems": 200}` |

### UnitScenarioList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/UnitScenario"}, "minItems": 0, "maxItems": 200}` |

### AccountList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Account"}, "minItems": 0, "maxItems": 200}` |

### CounterpartyList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Counterparty"}, "minItems": 0, "maxItems": 200}` |

### CategoryList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Category"}, "minItems": 0, "maxItems": 200}` |

### CashTransactionList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/CashTransaction"}, "minItems": 0, "maxItems": 200}` |

### AccrualList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Accrual"}, "minItems": 0, "maxItems": 200}` |

### AllocationItemList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/AllocationItem"}, "minItems": 0, "maxItems": 200}` |

### TransferList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Transfer"}, "minItems": 0, "maxItems": 200}` |

### SettlementList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Settlement"}, "minItems": 0, "maxItems": 200}` |

### FileBody



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `file` | да | `{"type": "string", "format": "binary"}` |
| `purpose` | да | `{"type": "string", "enum": ["cash_import", "finance_attachment"]}` |

### PeriodCostsCreate



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `period` | да | `{"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]&#124;1[0-2])$"}` |

### PeriodCostsList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PeriodCosts"}, "minItems": 0, "maxItems": 200}` |

### PeriodCostItemList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PeriodCostItem"}, "minItems": 0, "maxItems": 200}` |

### PeriodCloseList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/PeriodClose"}, "minItems": 0, "maxItems": 200}` |

### SubscriptionList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Subscription"}, "minItems": 0, "maxItems": 200}` |

### PaymentList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Payment"}, "minItems": 0, "maxItems": 200}` |

### AIRequestList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/AIRequest"}, "minItems": 0, "maxItems": 200}` |

### TaskList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Task"}, "minItems": 0, "maxItems": 200}` |

### CommentList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Comment"}, "minItems": 0, "maxItems": 200}` |

### AlertRuleList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/AlertRule"}, "minItems": 0, "maxItems": 200}` |

### AlertList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/Alert"}, "minItems": 0, "maxItems": 200}` |

### SavedViewList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/SavedView"}, "minItems": 0, "maxItems": 200}` |

### AuditEventList



| Поле | Обязательное | Тип и ограничения |
| --- | --- | --- |
| `items` | да | `{"type": "array", "items": {"$ref": "#/components/schemas/AuditEvent"}, "minItems": 0, "maxItems": 200}` |

## Машинные коды ошибок

| HTTP | error.code | Значение |
| --- | --- | --- |
| 400 | `MALFORMED_JSON` | Malformed JSON or invalid encoding |
| 400 | `INVALID_CURSOR` | Cursor malformed or belongs to a different query |
| 401 | `AUTH_REQUIRED` | Missing or expired session/service credential |
| 403 | `PERMISSION_DENIED` | Resource accessible but action not permitted |
| 403 | `CSRF_FAILED` | Origin/token validation failed |
| 403 | `SUBSCRIPTION_REQUIRED` | Web product/feature not active |
| 403 | `AI_CONSENT_REQUIRED` | Organization has not enabled AI |
| 404 | `NOT_FOUND` | Resource missing or outside authorized organization/cabinet scope |
| 405 | `METHOD_NOT_ALLOWED` | Route exists but HTTP method is not supported |
| 409 | `VERSION_CONFLICT` | Body expected_version conflict |
| 409 | `IDEMPOTENCY_CONFLICT` | Same key with different request |
| 409 | `REQUEST_IN_PROGRESS` | Same mutation is still running |
| 409 | `INVALID_STATE` | Operation invalid for current state |
| 409 | `SELLER_MISMATCH` | Replacement key identifies another seller |
| 409 | `CABINET_ALREADY_CONNECTED` | Seller connection already exists in the service; never disclose the existing owner or their resources |
| 409 | `PLAN_PUBLICATION_CONFLICT` | Published plan changed |
| 409 | `PERIOD_CLOSED` | Financial period closed |
| 409 | `DATA_INCOMPLETE` | Data not complete for finalization |
| 409 | `SYNC_SOURCE_LOCKED` | Editing still assigned to spreadsheet |
| 409 | `DUPLICATE_SOURCE` | Business source was already posted |
| 409 | `AI_BUDGET_EXCEEDED` | Organization AI budget exhausted |
| 409 | `LAST_OWNER` | Cannot remove last owner |
| 409 | `INSUFFICIENT_STOCK` | Available own stock insufficient |
| 409 | `INTEGRATION_IN_USE` | Disconnect would affect another active product |
| 410 | `CHALLENGE_EXPIRED` | Login challenge expired/consumed |
| 410 | `INVITATION_EXPIRED` | Invitation expired or revoked |
| 410 | `SNAPSHOT_EXPIRED` | Report/cursor snapshot expired |
| 410 | `DOWNLOAD_EXPIRED` | Export expired |
| 412 | `ETAG_MISMATCH` | If-Match differs from current resource |
| 413 | `PAYLOAD_TOO_LARGE` | Request/file limit exceeded |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | Unsupported request/upload type |
| 422 | `VALIDATION_ERROR` | Field/range/uniqueness validation failed |
| 422 | `UNSUPPORTED_METRIC` | Metric or dimension unsupported by report |
| 422 | `INVALID_PERIOD` | Invalid dates or unsupported range |
| 422 | `ALLOCATION_MISMATCH` | Allocation sums do not match |
| 422 | `CURRENCY_UNSUPPORTED` | Only RUB supported |
| 422 | `WB_KEY_INVALID` | WB explicitly rejected key/permissions |
| 428 | `PRECONDITION_REQUIRED` | If-Match missing |
| 428 | `IDEMPOTENCY_KEY_REQUIRED` | Mutation requires idempotency key |
| 429 | `RATE_LIMITED` | Local rate limit |
| 429 | `UPSTREAM_QUOTA` | External quota temporarily exhausted |
| 500 | `INTERNAL_ERROR` | Unexpected failure; no stack trace in client response |
| 502 | `UPSTREAM_ERROR` | Unexpected external response |
| 503 | `SERVICE_UNAVAILABLE` | Temporary service/queue unavailable |
| 503 | `FEATURE_NOT_READY` | Declared module not yet enabled |
| 504 | `UPSTREAM_TIMEOUT` | External timeout; mutation outcome requires reconciliation |
