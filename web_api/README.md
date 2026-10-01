# Web API: тестовый доступ к реальной БД

Профиль `readonly-pilot-2026-10-01`, версия приложения `0.1.0`.
Это первый **read-only** этап реализации
[общего контракта](../docs/WEBSITE_SHARED_CONTRACT.md), не все запланированные ручки.
Сервис самостоятельный: не импортирует worker, не запускает его scheduler,
не вызывает Google/WB и не меняет бизнес-данные. Таблицы продолжают работать прежним способом.

## Подключение

- Base URL: `https://api.primeseller.ru/api/web/v1`.
- Swagger UI: `https://api.primeseller.ru/api/web/v1/docs`.
- Машиночитаемые DTO: `https://api.primeseller.ru/api/web/v1/openapi.json`.
- Публичны только `/health`, `/meta`, документация. Бизнес-данные требуют `Authorization: Bearer <pilot-token>`.
- Для тестирования выдан один бессрочный ключ только для BrandMart (`cab_2`). Прежние два ключа отозваны.
- `expires_at: null` в файле доступа и `/auth/me`, `valid_until: null` в `/access` означают отсутствие срока, а не отсутствие проверки доступа. Ключ можно отозвать в любой момент.
- Ключ пилота НЕ является ключом WB, общим ключом worker или входом через Telegram.
- CORS разрешает любой Origin, но **без cookie credentials**. Использовать `credentials: 'omit'` / Axios `withCredentials: false`.
- Вводить тестовый ключ вручную в интерфейсе и держать в памяти вкладки. Не добавлять его в Git, `VITE_*`, URL, localStorage, аналитику или публичный bundle. В Swagger ввести только значение ключа через Authorize.
- Production-вход через новый Telegram-бот и HttpOnly cookie остаётся отдельной задачей. Тогда потребуется явный список frontend-origin; wildcard CORS нельзя переносить в cookie-auth режим.

Текущий ключ находится **вне репозитория**: на сервере `/root/primeseller-web-pilot-access.json`,
локальная защищённая копия `C:\Users\spehl\WBStatistic-Access\web-api-pilot-access.json`.
Файл содержит `base_url`, массив `accounts`: `organization_id`, `cabinet_ids`, `token`, `expires_at`.
Разработчику выдавать только один нужный тестовый scope, не весь файл и не серверные доступы.
В `accounts` один объект с `cabinet_ids: ["cab_2"]` и `expires_at: null`.
Бессрочность не делает ключ публичным: при утечке немедленно отозвать и перевыпустить.

Пример клиента (пользователь ввёл `pilotToken`, не вшивать значение в исходники):

```ts
const baseUrl = 'https://api.primeseller.ru/api/web/v1';
async function request(path: string, pilotToken: string, body?: unknown) {
  const response = await fetch(baseUrl + path, {
    method: body === undefined ? 'GET' : 'POST',
    credentials: 'omit',
    headers: {
      Authorization: `Bearer ${pilotToken}`,
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw result.error;
  return result.data;
}

const me = await request('/auth/me', pilotToken);
const org = me.organization_ids[0];
const root = `/organizations/${org}`;
const cabinets = await request(`${root}/cabinets`, pilotToken);
const cabinet = cabinets.items[0].id;
const products = await request(`${root}/cabinets/${cabinet}/products?limit=50`, pilotToken);
const report = await request(`${root}/reports`, pilotToken, {
  kind: 'rnp', cabinet_ids: [cabinet],
  period: { date_from: '2026-09-01', date_to: '2026-09-07' },
  filters: {}, group_by: ['product'], granularity: 'day',
  metric_codes: ['orders_qty', 'orders_amount', 'buyout_ratio', 'spp_ratio', 'ad_spend_all'],
});
const summary = await request(`${root}/reports/${report.id}/summary`, pilotToken);
const chart = await request(`${root}/reports/${report.id}/series?limit=200`, pilotToken);
```

Период выбирается в календаре в любом порядке, перед отправкой UI сортирует границы.
Обе даты включены, бизнес-часовой пояс `Europe/Moscow`; максимальный диапазон 366 дней.
Сначала смотрите `/sync-status`: выбранный пример периода не гарантирует наличие данных.

## Реализованные маршруты

Ниже `O=/organizations/{organization_id}`, `C=O/cabinets/{cabinet_id}`; все пути относительно Base URL.
Схемы полей, enum, обязательность и лимиты запросов опубликованы в OpenAPI.

| Метод и путь | Назначение / параметры |
| --- | --- |
| `GET /health` | Доступность процесса и чтения БД |
| `GET /meta` | Режим авторизации, ограничения профиля |
| `GET /auth/me` | Текущий пользователь, организации, срок ключа |
| `GET /organizations` | Организация текущего пилотного доступа |
| `GET O` | Организация, валюта, часовой пояс |
| `GET O/access` | Доступные действия/модули, лимиты; trial означает пилотный допуск, не оплаченную подписку |
| `GET O/cabinets` | Только кабинеты данного владельца, явно разрешённые ключу |
| `GET C` | Карточка кабинета и ссылка на его таблицу |
| `GET C/sync-status` | Наблюдаемое покрытие funnel/ads/stocks/finance; не команда обновления |
| `GET C/products` | `limit`, `cursor`, `search`, `sort`, `direction`, повторяемые `product_ids`, `brand_ids`, `category_ids` |
| `GET C/products/{product_id}` | Карточка наблюдаемого товара |
| `POST O/filter-options` | `cabinet_ids`, `facet=brand/category/product`, `filters`, `search`, `limit`, `cursor` |
| `GET O/metrics` | Справочник метрик/формул/источников/availability; `limit`, `cursor`, `report_kind` |
| `GET O/report-definitions` | Разрешённые виды отчёта, группировки, метрики |
| `POST O/reports` | Создать неизменяемый снимок отчёта из одной read-only транзакции |
| `GET O/reports/{report_id}` | Параметры снимка, версия данных и расчётов, coverage, срок жизни |
| `GET O/reports/{report_id}/summary` | KPI и пять лидеров по сумме заказов |
| `GET O/reports/{report_id}/rows` | `limit`, `cursor`, `sort=label/<metric_code>`, `direction`, повторяемый `metric_codes` |
| `GET O/reports/{report_id}/series` | `limit`, `cursor`, повторяемый `metric_codes`; агрегированный ряд выбранного scope |

Успех: `{data: ..., meta: {request_id, contract_revision, implementation_profile}}`.
Списки: `data.items`, `data.next_cursor`, `data.total`. Передавать cursor без изменений,
с прежними фильтрами/сортировкой. Не строить page/offset на клиенте.
Сортировка каталога: `seller_article`, `title` (пока alias артикула), `updated_at`; направление `asc/desc`.
Текстовый поиск каталога по артикулу продавца или nm_id. Фильтры бренда/категории брать из `/filter-options`,
не конструировать ID самостоятельно. Значения facet ограничены кабинетами владельца и другими выбранными фильтрами.
Пока facet строится по каталогу, не по периоду продаж. Для аналитики передавать период в `/reports`.

Снимок создаётся синхронно: `200`, `status=ready`, `job_id=null`; POST не запускает WB-загрузку.
Живёт до часа, может быть вытеснен из ограниченного кеша и теряется при перезапуске.
Получив `410 REPORT_EXPIRED`, создать новый снимок. `Idempotency-Key` не дедуплицирует эти read-only снимки.
Все графики/таблицы одного экрана читают один `report_id`, чтобы данные совпадали.
Группировка ровно одна: `product`, `cabinet` или `date`. Granularity задаёт шаг series, не rows.
Для week/month `bucket` означает начало календарной недели/месяца; считаются только дни внутри выбранного периода.
В пилоте виды overview/rnp/prices/marketing используют одну проекцию наблюдений и явно выбранные метрики.
Сравнение периодов пока недоступно, `comparison_cells/change_cells=null`.

## Достоверность и отличия от будущего контракта

Это **не полное покрытие всех вкладок сайта**. Уже доступны реальные заказы, суммы заказов,
выкупы и их доля, отмены, воронка, СПП, наблюдаемые цены, рекламные расходы/показы/клики/CTR/CPC/CPM/ДРР
и группировка/динамика этих метрик. Вычисления находятся в `metrics.py`, версия `db-observations-2026-10-01`.
Деньги/отношения возвращаются decimal-строками, количества целыми; отношение `0.15` отображается как `15%`.
Проценты вычисляются из сумм числителя/знаменателя, не средним дневных процентов.
Выкупность относится к когорте заказов (`buyout_count / order_count`); это не кассовые продажи.
`ad_cpm_bid_*` отражает среднюю сохранённую ставку, а `ad_ecpm_all` фактические расходы на 1000 показов.
Цены и СПП: последнее наблюдение с заказами на товар в периоде; агрегат взвешивается количеством
заказов в этих наблюдениях. Это не актуальный live-прайс WB и не исторический средневзвешенный прайс за весь период.

Нельзя достоверно восстановить из текущей БД полный товарный каталог, названия/фото/варианты,
активность и склейки, текущую себестоимость O. Каталог основан на товарах, встречавшихся в `funnel_daily`.
Поэтому `title` пока артикул, `image_url/active/variant_count=null`, `group_ids=[]` не доказывает отсутствие склеек,
`source_status=observed_in_funnel`, себестоимость/прибыль/замороженные средства/планы возвращаются **null с причиной**,
если их metric code зарегистрирован, но availability=`not_ready`.
Никаких придуманных нулей или расчётов прибыли без себестоимости. Фильтры склеек/вариантов/активности возвращают 503.

Покрытие текущей выгрузки нельзя считать подтверждённо полным по одному факту наличия строк:
все наблюдения получают `partial`, `complete_through=null`; отсутствие строк `missing`, не 0.
`last_success_at` в пилоте означает последнее обновление сохранённой строки, не успешное завершение всей выгрузки.
`sync-status.state=unknown` и `active_job_id=null` не доказывают отсутствие запущенного scheduler.
`possibly_incomplete=true` консервативно установлен для непроверенного покрытия, а отдельная причина
выделяет такой же признак в финансовом checkpoint.
Coverage относится к кабинету/периоду в целом, не к отдельному выбранному товару.
При отсутствии знаменателя отношение `null`, status=`not_applicable`.

Пока **не реализованы**: запись планов/себестоимости/расходов, ДДС/ОПиУ, UNIT с тарифами складов,
ABC-XYZ/тепловая карта как отдельные отчёты, полноценные складские метрики, ИИ, экспорт,
сравнение периодов, карточки всех вариантов, команды синхронизации, новый Telegram-вход/оплата.
Не изображать эти функции работающими в тестовом frontend. Показывать объяснение из `/access`, а не бесконечный retry.
`version=1` у справочников является заглушкой read-only профиля, НЕ пригоден для optimistic locking будущих PATCH.
DTO организаций пока без created_at/updated_at; срок пилотного доступа может быть null (production cookie-сессии по-прежнему конечны). Использовать OpenAPI этого профиля, не старый `docs/api/openapi.yaml`.

## Ошибки и ограничения

```json
{"error":{"code":"AUTH_REQUIRED","message":"Authentication required.","request_id":"req_...","retryable":false,"field_errors":[]}}
```

| HTTP | code | Действие UI |
| --- | --- | --- |
| 400 | `MALFORMED_JSON`, `INVALID_CURSOR` | Исправить JSON; сбросить cursor и перечитать список |
| 401 | `AUTH_REQUIRED`, `SESSION_EXPIRED` | Удалить ключ из памяти, предложить новый допуск; не повторять циклически |
| 404 | `NOT_FOUND` | Ресурс отсутствует или не принадлежит scope; чужие ресурсы не различаются |
| 410 | `REPORT_EXPIRED` | Создать новый снимок и обновить его блоки вместе |
| 413 | `PAYLOAD_TOO_LARGE` | Уменьшить тело запроса до 128 KiB |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | Отправить application/json |
| 422 | `VALIDATION_ERROR`, `UNSUPPORTED_FILTER`, `UNSUPPORTED_METRIC` | Показать field_errors/ошибку фильтра, не скрывать её |
| 429 | `RATE_LIMITED` | Соблюсти Retry-After, не устраивать частый polling |
| 500 | `INTERNAL_ERROR` | Показать request_id для поддержки |
| 503 | `FEATURE_NOT_READY` | Функция ещё не реализована, не повторять автоматически |
| 503 | `SERVICE_UNAVAILABLE` | Временный сбой, ограниченный retry с задержкой |

Иные HTTP ошибки маршрутизации могут иметь `INVALID_STATE`. Внешний proxy может вернуть 502/504
или не-JSON при недоступности процесса, поэтому клиент должен иметь fallback обработки network/proxy ошибок.
Бизнес-ошибки не содержат ключи, SQL и сырой ответ WB.
Лимиты: 180 запросов/IP/мин, 120 запросов/ключ/мин, 10 созданий отчёта/ключ/мин;
одновременно максимум 2 отчёта, 3 DB-соединения, SQL timeout 10s.
Не более 20 000 наблюдений funnel+ads на отчёт, до 128 метрик, до 10 кабинетов,
до 100 значений одного фильтра; страница 1..200. При превышении размера отчёта 422, сузить выборку.
Кеш снимков ограничен 32 MiB с оценочным запасом на объекты Python.
Лимиты процесса сбрасываются при его рестарте; это не распределённый production-rate-limiter.

## Локальные проверки и дальнейшая разработка

```powershell
.venv-test/Scripts/python.exe -m pytest web_api/tests -q
.venv-test/Scripts/python.exe -m compileall -q web_api deployment/web-api
```

Установка в отдельное окружение: `pip install -r web_api/requirements.txt`.
Конфигурация в `.env.example`; запуск `uvicorn web_api.app:create_app --factory --host 127.0.0.1 --port 8011`.
Не переиспользовать `.env` и DB-роль worker. Деплой описан в [runbook](../deployment/web-api/README.md).
Следующий этап: канонический каталог и ручные данные с безопасным мостом Sheets, затем записи с версиями,
Telegram-auth/entitlements, финансовые витрины/UNIT. Для этого понадобятся отдельные миграции и тесты;
не расширять привилегии текущего read-only процесса ради обхода архитектуры.
