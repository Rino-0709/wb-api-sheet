# Приватный API отдельного бота сайта

Редакция `web-bot-2026-10-01`, дополнение к [общему контракту](WEBSITE_SHARED_CONTRACT.md).
**Статус: клиент и обработчики в `web_bot` готовы к интеграции; серверные ручки ниже
ещё не реализованы и не опубликованы.** Read-only API BrandMart их не обслуживает.
Меню бота работает без них, но подключение WB, вход, оплата и удаление отключены.

## Границы

База `I=/api/internal/web/v1`, НЕ публичный `/api/web/v1`.
Доступ по отдельному service Bearer key поверх HTTPS либо ограниченного loopback-туннеля.
Backend связывает service key с единственным `bot_id`, product=web и разрешёнными операциями.
Никакого доступа по постоянному пилотному токену BrandMart.
Все методы POST, персональные данные/ключи/challenge не попадают в query string.
Не подключать эти ручки к текущей публичной nginx allowlist.

Общие поля каждого запроса (дополняют таблицу login-approvals в основном контракте):

```json
{"product":"web","bot_id":123456789,"telegram_user_id":123456,"update_id":87654321}
```

Идентификатор пользователя берётся ботом только из `from_user.id` проверенного
Telegram update в личном чате. `telegram_user_id` из текста/кнопки/браузера не доверяется.
Одинаковый Telegram ID у сайта и таблиц не означает одинаковых прав/подписки.
Service auth не отменяет ownership, membership, entitlement, capability и проверку ключа WB.

`Idempotency-Key=web-bot:<bot_id>:<update_id>:<operation>`.
Backend связывает ключ с actor + product + endpoint + hash тела; точный повтор
возвращает сохранённый ответ, иное тело с тем же ключом даёт 409.
Хранить дедуп минимум 24 часа; новая кнопка оплаты не создаёт второй pending checkout
для того же actor/organization/web-offer. Повтор WB-подключения не дублирует загрузку:
использовать существующую общую seller identity и per-seller ограничения WB.
Бот не выполняет автоматические HTTP-повторы и не считает timeout подтверждением операции.

Успех: `{data: <DTO>, meta?: {...}}`, HTTP 200 (подключение/checkout могут 201).
При асинхронной работе backend сначала принимает операцию и возвращает строго
определённый DTO, например cabinet.status=connecting; пустой 202 не выдавать за успех.
Ошибки: `{error:{code,message,request_id?,retry_after_seconds?}}`.
Пользователю бот показывает свой безопасный текст по code, не сырой ответ сервера.

## Ручки

| POST I + путь | Дополнительные поля | data | Проверки/эффект |
| --- | --- | --- | --- |
| `/bot/context` | Нет | `Context` | Только web-профиль actor; никаких чужих кабинетов/офферов |
| `/bot/cabinet-connections` | `name: string(1..100)`, `wb_api_key: string(32..8192)` | `Cabinet` | Проверка read-only прав, seller ID/дубликатов, подключение web; НЕ создавать Google-таблицу |
| `/bot/cabinet-keys` | `cabinet_id`, `wb_api_key` | `{accepted:true}` | Право на секрет; только тот же seller, координация общей учётной записи |
| `/bot/checkouts` | `offer_id` | `{payment_id,confirmation_url}` | Оффер принадлежит web; цена/получатель/валюта только с сервера; никакой активации от факта создания |
| `/bot/payment-status` | `payment_id` | `{status: pending/active/cancelled/refunded}` | Сверить владельца; active только после verified payment и persisted web entitlement |
| `/bot/digest-settings` | `cabinet_id`, `enabled: boolean` | `{accepted:true}` | Изменить настройку web/bot_id, не переключать значение вслепую; не трогать рассылку Sheets |
| `/bot/cabinet-disconnections` | `cabinet_id` | `{accepted:true}` | Удалить web-link/grants; общие факты, ключ и scheduler остаются, если нужны Sheets/другому разрешённому продукту |
| `/bot/profile-deletions` | Нет | `{accepted:true}` | Удалить только web-профиль/сессии/рассылку/продления этого пользователя; не удалять общие WB-факты и Sheets |
| `/login-previews` | `challenge_token` | `{status:"pending",comparison_code,expires_at}` | Проверить случайный challenge token и TTL; не создавать сессию/не одобрять вход |
| `/login-approvals` | `challenge_token`, `decision: approve/deny` | `{accepted:true}` | Одноразовое связывание identity/decision; запрещены replay и перепривязка к другой identity |

Ответы принятых изменений означают **завершённое сохранение** соответствующей операции,
не «попробуем когда-нибудь». Если удаление требует отложенного job, отдельно расширить
контракт и UI, а не отвечать `{accepted:true}` при незавершённом удалении.
Для владельца общей команды/последнего owner удаления должны быть явно запрещены 409,
пока не выполнена безопасная передача владения. Отключение не означает возврат оплаты.
Полное удаление общих данных допускается только отдельным согласованным процессом,
не через legacy `/api/v1/.../delete-account`.

```ts
type Cabinet = {
  id: string; // [A-Za-z0-9_-], 1..40
  name: string; // 1..100
  status: 'connecting' | 'active' | 'paused' | 'error';
  digest_enabled: boolean;
};
type Offer = {
  id: string; title: string;
  amount: string; // decimal "2000.00", значение не зафиксировано тарифом этого документа
  currency: 'RUB'; days: number; // 1..366
};
type Context = {
  product: 'web';
  capabilities: ('cabinets' | 'connect' | 'key' | 'subscription' | 'checkout' |
    'digest' | 'disconnect' | 'profile_delete' | 'login')[];
  cabinets: Cabinet[]; // максимум 20, только доступные actor
  subscription_status: 'none' | 'trial' | 'active' | 'grace' | 'expired';
  valid_until: string | null; // ISO 8601 с часовым поясом
  offers: Offer[]; // максимум 5
};
```

Сейчас один web-profile/organization на actor в боте; выбор организации и пагинацию
кабинетов необходимо добавить перед поддержкой нескольких организаций/более 20 кабинетов.
Backend не должен выбирать произвольную первую организацию или молча обрезать список:
до расширения контракта возвращает FEATURE_NOT_READY для неоднозначного scope/превышения.
Это ограничение бота, не отказ от multi-tenant модели сайта.

При логине ссылка Telegram `?start=login_<token>`: случайный base64url token 32..58
символов (с prefix укладывается в 64); не хранить token в логах/кнопках.
Код сравнения 4..16 символов A-Z/0-9/дефис, expiry ISO 8601 с timezone.
Бот показывает подтверждение/отказ, связывает кнопку с FSM nonce и сроком 5 минут.
Авторизующая cookie выдаётся **только** browser-bound `/auth/telegram/exchange`,
после явного выбора identity; отправка /start и approve не заменяют exchange.
FSM исчезает при рестарте, backend TTL/idempotency остаются обязательными.

## Ошибки

| HTTP | code | Поведение |
| --- | --- | --- |
| 401/403 | AUTH_REQUIRED / FORBIDDEN | Нет service access/прав; пользователь не получает технические ключи |
| 404 | NOT_FOUND | Отсутствующий/чужой кабинет, платёж, challenge не различаются |
| 409 | CABINET_ALREADY_CONNECTED / SELLER_MISMATCH / INVALID_STATE | Не создавать дубль, не заменять чужой ключ, не повторять завершённую операцию |
| 410 | CHALLENGE_EXPIRED | Начать вход заново на сайте |
| 422 | INVALID_WB_KEY / VALIDATION_ERROR | Проверить данные/права WB; никаких сырых ключей в ответе |
| 429 | RATE_LIMITED / WB_IDENTITY_RATE_LIMITED | Подождать; никакого цикла запросов к WB |
| 503 | FEATURE_NOT_READY | Операция ещё не подключена, не предлагать фиктивную оплату/успех |
| 500/502/503/504 | SERVICE_UNAVAILABLE / прочее | Безопасное сообщение «не подтверждено», проверить состояние позже |

Провайдер оплаты/тарифы/отдельные команды напоминаний ещё требуют подключения.
Сводки: отдельный backend outbox с bot_id/product=web, claim/ack, ретраями Telegram
и отзывом подписки при блокировке бота. Рабочий outbox/delivery-loop в эту реализацию
не входит; нельзя запускать старый daily_digest поверх таблиц под новым токеном.
