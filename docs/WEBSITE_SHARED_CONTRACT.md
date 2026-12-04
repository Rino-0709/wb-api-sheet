# Prime Seller Web: общий контракт frontend и backend

## Локальное дополнение от 04.12.2026

Презентационный профиль отдельно от production-контракта: `GET /api/presentation/v1/stores`,
`GET /api/presentation/v1/bootstrap?store=<id>` и `POST /api/presentation/v1/commit?store=<id>`.
Список магазинов ограничен реестром корневого пространства; отсутствующий магазин даёт 404.
Модули, ревизии и история записей изолированы по магазину. Все изменения подтверждаются БД.
Названия локальных магазинов: Brandmart (`showcase`, основной), Киндермаг
(`showcase_linen`) и УютСтор (`showcase_travel`). Переименование не меняет идентификаторы.
Статус `complete` остаётся в DTO, но не выводится как «Данные полные» в интерфейсе.
Версии методик сохраняются в данных без технических подписей в карточках показателей;
реальные ограничения `missing`, `restricted` и ошибки сохранения остаются видимыми.
Подготовленные дневные данные поддерживают включительные периоды 01.09–30.11.2026,
а даты в отчёте и экспорте должны совпадать с реально выбранным диапазоном.
Месячные финансовые/ИИ-срезы не считаются автоматически пересчитанными при смене дат.
Описание запуска и точные границы: [LOCAL_PRESENTATION.md](LOCAL_PRESENTATION.md).

Редакция **web-2026-09-27**. Статус: проектный контракт для согласования и
поэтапной реализации. Ручки ниже **не объявляются уже существующими**.
Парный документ: [промпт frontend](WEBSITE_FRONTEND_PROMPT.md).

Отдельный клиентский бот сайта подготовлен в `web_bot`.
Его [приватный контракт и статус подключения](WEBSITE_BOT_API.md) дополняют раздел 6:
это не публичные ручки работающего read-only API; до реализации private backend
бот работает только как меню/инструкции/поддержка, без реальных оплат и входа.

Реализация на 01.10.2026: [read-only pilot](../web_api/README.md),
`meta.implementation_profile=readonly-pilot-2026-10-01`.
Он реализует только описанное по ссылке подмножество, с одним пилотным Bearer-ключом только для BrandMart (`cab_2`, `expires_at=null`, доступ отзываемый),
без cookie-входа и записей. Отличия DTO/покрытия перечислены там; production-контракт ниже
не отменяется. Для текущего подключения использовать OpenAPI работающего пилота.

Как читать: продукт и перенос листов в разделах 1–4; общие правила API в 5;
вход/кабинеты в 6–7; отчёты и каталоги в 8–9; редактирование и расчёты в 10–13;
файлы, настройки и ИИ в 14–15; примеры, безопасность и приёмка в 16–18.
Разработчик frontend сначала читает парный промпт, backend начинает с 3–7.

## 1. Область и источники

Документ задаёт продукт, границы расчётов, модель данных, взаимодействие сторон,
HTTP-контракт и критерии готовности. Он является единой точкой согласования
для нового frontend и его backend. Старые `WEBSITE_PRODUCT_SPEC.md`,
`WEBSITE_API.md`, `WEBSITE_METRIC_PARITY.md`, `WEBSITE_FRONTEND_INTEGRATION.md`
и `docs/api/openapi.yaml` сохраняются как предыдущие материалы. При конфликте
проектных решений использовать эту редакцию, не смешивать два набора DTO.
Действующие API таблиц от этого не меняются. Их адаптеры мигрируют отдельно.

Проверены при подготовке:

| Источник | Что из него взято | Ограничение |
| --- | --- | --- |
| `AGENTS.md` | Рабочая копия, текущая себестоимость O, отсутствие налога в сокращённом РНП | Правила текущего проекта, не всеобщая бухгалтерская методика |
| `services/sheets/client_template.py`, `requirements_rnp_*.txt`, `requirements_dependent_sheets_date.txt` в `sheetsStatistic` | Набор листов, состав показателей, интерфейсные зависимости | Старые подписи/описания местами расходятся с кодом |
| `services/storage/rnp_sku_metrics.py`, builders SKU/склейки, модели БД, API ручного ввода и тесты `sheetsStatistic` | Реальные источники, расходы, стоимость, batch планов, идентичность | Не означает наличие полноценного web API |
| `website-demo/public/rnp.js`, документация сайта и интеграции | Уже задуманные экраны и покрытие метрик | Демо-формулы и числа не production-методика |
| Локальный `WB Статистика 1 магазин (6).xlsx` | В том числе заполненная `UNIT-экономика`, тарифные зависимости, финансы | Исторический экспорт; не текущие тарифы WB |
| Локальный `Копия WB Статистика 1 магазин.xlsx` | Полный набор листов, ABC-XYZ, план-факт, склад, операции | Экспорт, не проверка текущего онлайн-документа |

В первом экспорте одновременно есть пустая «Юнит-экономика» и заполненная
«UNIT-экономика». Нельзя заключать, что калькулятор не был предусмотрен.
Выгрузки могут содержать историю Q:AX и процентные бюджеты старого шаблона:
их не возвращаем в нынешний продукт. Живые таблицы, production-БД и серверы
при подготовке этих двух файлов не изменялись.

### 1.1. Уже зафиксировано

- WB, RUB и русский интерфейс в первой версии; новые маркетплейсы/мультивалюта не реализуются заранее.
- Общие факты, ручные значения и расчётный сервис для сайта и Google Sheets; сайт работает и без созданной таблицы.
- Новый отдельный Telegram-бот сайта для подписки и входа. Доступы `web` и `sheets` раздельны.
- Нет страниц подписки, задач/уведомлений и сценариев планирования. Есть контекстные предупреждения, версии планов и сохранённые расчёты.
- Диапазон дат в любом порядке с подсветкой включённых дней; планирование без исчезновения grid.
- Все показатели полного шаблона должны иметь место в продукте; отсутствие источника отображается явно, а не нулём.
- Backend определяет бизнес-расчёты; frontend только вводит, валидирует для UX, форматирует и отображает.

### 1.2. Что это меняет относительно старого draft API

Сохраняется будущая база `/api/web/v1`, но эта редакция является **несовместимым
уточнением ещё не выпущенного web-контракта**. Нельзя направлять старый
`website-demo/api.html` на новый backend без адаптации. Метаданные сообщают
`contract_revision: "web-2026-09-27"`; production клиент проверяет поддержку.

Удаляются `/tasks`, browser checkout/subscription CRUD, `/unit-economics/scenarios`,
поле `Plan.scenario`, техническое `base`, spreadsheet entity keys и A1 ranges.
Отчёты создаются через единый `/reports` с типизированным `kind`, страницы
читаются по `report_id`, а не повторным POST с непрозрачной смесью cursor/version.
Товар-карточка и вариант/размер разделены. Лимиты ниже продуктовые, а не Apps Script.
Старый OpenAPI обновляется разработчиком backend отдельной задачей **после**
согласования этой редакции; в текущую поставку третьим файлом не входит.

## 2. От листов к рабочим разделам

| Лист / функция шаблона | Раздел сайта | Web-представление и действие |
| --- | --- | --- |
| РНП по кабинету | Обзор; Аналитика / Кабинет | KPI, тренды, вклад товаров, водопад результата; полный отчёт по блокам |
| РНП по SKU | Товар; Аналитика / Товары | Карточка товара, динамика, воронка, все показатели, размеры |
| РНП по склейке | Аналитика / Группы | Группа, вклад участников и динамика; без повторного учёта пересечений |
| Мои товары | Товары | Каталог карточек/вариантов, стоимость, активность, группы, параметры поставки |
| ABC Анализ | Аналитика / ABC-XYZ | Матрица, сравнение периодов, список вклада и объяснение классификации |
| Динамика СПП | Аналитика / Цены и СПП | Две цены и СПП на графике с исторической доступностью |
| Тепловая карта | Аналитика / Тепловая карта | Цветовая матрица + точные значения; дата/бренд/артикул/категория/группа |
| Рекламные расходы, Динамика ДРР | Маркетинг | График расходов и эффективности, кампании/товары/тип рекламы |
| Внешняя реклама и самовыкупы | Маркетинг / Ручные данные | Размещения и аналитические корректировки с ID и привязкой, не две половины строки |
| Складской учет | Склад и поставки / Остатки | Остатки WB/FBS/свои, транзит, размеры, срок запаса, дефициты |
| План поставок | Склад и поставки / Поставки | Региональный спрос, рекомендации, партии и сроки; не оформление поставки в WB |
| Планирование | Планирование / Планы | Месячные количества/бюджеты, раскрытие реальных дней, редактирование по вариантам |
| ПланФакт / План/Факт | Планирование / План-факт | Выполнение к дате, отклонение, график темпа и прогноз с методикой |
| UNIT-экономика / Юнит-экономика | Планирование / Юнит-экономика | Форма параметров и прозрачная калькуляция по складам, единице и партии |
| Операции | Финансы / Операции | Реестр денег и начислений, мастер ввода, импорт, проведение/сторно |
| ДДС | Финансы / Движение денег | Остатки и потоки по счетам/видам деятельности, провал до документа |
| ОПиУ - P&L | Финансы / Прибыль и убытки | Раскрываемые статьи, сравнение, сверка, статус периода |
| Тарифы и комиссии WB | Юнит-экономика; Настройки / Источники | Справочник с датой, областью действия, источником и полнотой |
| AI Менеджер, Персональный AI, AI склада | ИИ-аналитик; контекстное «Разобрать» | Один сервис разбора текущих фактов, не отдельный AI в каждой ячейке |
| Дата | Общий календарь и фильтры | Персональный URL-state; изменение одним сотрудником не меняет экран другого |
| _Технический, __service_config | Не пользовательские страницы | Адаптер таблиц/серверная конфигурация; секреты в браузер не передаются |

Заметки к товару/группе/дате становятся отдельными записями. Автоматический
AI-текст не хранится как редактируемая финансовая метрика.
Внешние расходы и корректировки самовыкупов нужны для корректности аналитики,
не для автоматизации искусственных заказов на маркетплейсе.

### 2.1. Убираем технические ограничения, сохраняем бизнес-смысл

| Было ради Google Sheets | Вместо этого |
| --- | --- |
| Общий переключатель SKU/месяца в ячейке, rebuild всего листа | URL и пользовательский контекст; независимые запросы, устойчивый UI |
| Дни горизонтально, обязательные пустые строки, объединённые ячейки | Графики/блоки/раскрытие дней; плотная сетка только где полезно |
| ID из IMAGE URL, строки `row_0005`, barcode внутри составного ключа | Стабильные `product_id`, `variant_id`, ID документов; исходные ключи только в адаптере |
| 50 строк, шесть складов, 21 фиксированная складская строка, всегда 31 день | Обоснованные серверные batch limits, динамические склады, календарные дни |
| Проценты как формат ячейки, `IFERROR(...,0)` | Типы данных, единицы, null с причиной, версия методики |
| Apps Script triggers/DocumentLock/меню «Включить» | Серверная транзакция, версии, идемпотентность, очередь доставки |
| Дубли колонок «прошлый/текущий/%» | Сравнение периодов и drill-down на одном срезе |
| Отдельный ручной ввод одной суммы в нескольких листах | Один канонический документ с проекциями в нужные отчёты |
| Ожидание выпуска таблицы до доступа к данным | Доступ к уже собранным данным с показом неполноты |

Не убираются реальные лимиты WB, права токена, бюджеты фоновых задач и ограничения
объёма ответов. Сайт не ускоряет сбор обходом ограничений источников.

## 3. Общая модель данных и границы ответственности

```text
Browser -> Web API -> domain services -> canonical PostgreSQL facts/manual data
                                    -> calculation/report service
                                    -> outbox -> Google Sheets adapter
WB scheduler -> seller-scoped request budget -> WB -> facts + coverage
Web bot -> private identity/payment handlers -> sessions/product entitlements
AI worker -> permission-filtered report snapshot -> GigaChat -> structured answer
```

Начать с модулей существующего backend, PostgreSQL и ограниченных очередей.
Не требовать микросервисы, отдельные базы на UI, Kafka или новый сборщик WB.
Изоляция задач и лимитов обязательна независимо от способа запуска процессов.

| Сущность | Идентичность и правило |
| --- | --- |
| Organization | Клиентская организация, граница доступа/документов/бюджетов |
| Membership | Пользователь + организация + роли/разрешённые кабинеты |
| Cabinet | Наш стабильный ID и проверенный WB seller ID; не токен и не spreadsheet ID |
| Product | Карточка в кабинете, WB nm_id; seller_article не гарантированно уникален |
| Variant | Размер/вариант карточки, chrt_id/barcodes; штрихкоды только строки |
| ProductGroup | Пользовательское множество карточек; пересечения допустимы, итог кабинета дедуплицирован |
| CurrentCost | Значение текущей стоимости варианта, nullable, version; нет effective_date |
| Plan | Кабинет + календарный месяц; один опубликованный план и редактируемый черновик |
| PlanRow | План варианта: количество по датам, плановый чек/выкуп, рублёвые бюджеты |
| MarketingEntry / OrderAdjustment | Внешнее размещение / ручная корректировка с источником и аудитом |
| OwnStock / SupplyPlan | Ручной остаток отдельно от FBS; рекомендация/план без отправки в WB |
| CashEntry / AccrualEntry | Денежная операция и начисление; связаны, но не одна автоматически дублируемая сумма |
| PeriodClose | Неизменяемая версия закрытого финансового периода и её доказательная база |
| Report / Job / Export | Срез данных, фоновая операция, защищённая выгрузка |
| UnitCalculation / AIAnalysis | Сохранённая оценка / объяснение фактов, не запись факта WB |

### 3.1. Переход от нынешней БД

Сейчас присутствуют `user_sheets`, `client_account`, `client_spreadsheet`,
`client_secret`, подписки/платежи/задания клиента, `manual_input_value`, воронка,
реклама, складские снимки, finance facts/log, сырьевые заказы/продажи и тарифы.
Часть фактов привязана к `spreadsheet_id`, часть значений читается из листа.
Этого недостаточно для заявления «web уже использует канонические данные».

Порядок backend-работ: добавить кабинетную идентичность и mappings; backfill
с проверкой уникальности; выделить типизированный ручной ввод; подключить общий
расчётный сервис; сверить чтение; лишь потом разрешить запись сайта.
Не удалять таблицы, не массово переименовывать ключи и не запускать повторный
сбор истории ради миграции. Изображение/номер строки не источник идентичности.

Проверенный seller ID уникален глобально в модели подключения. Повторный токен
того же владельца связывается с существующим кабинетом/сбором. Для чужого
владельца общее `CABINET_ALREADY_CONNECTED`, без имени/контактов другого клиента.
Фингерпринт токена не заменяет проверку seller ID: два разных токена могут быть
одним кабинетом. Параллельное подключение защищается ограничением БД.

Для каждой области ручного ввода backend публикует `write_source`:
`sheets | web | shared_versioned`. Пока старый Apps Script не умеет версии,
одновременно писать из обоих интерфейсов **нельзя**. Либо мост гарантирует CAS
и единый порядок, либо только один интерфейс пишет, второй показывает причину
блокировки. DocumentLock не защищает от web-запросов и серверных пересборок.

Успех web-сохранения означает commit БД. Доставка в Google отдельная:
`not_linked | queued | delivered | failed`; сбой Google не откатывает сохранение.
Outbox идемпотентен, не заменяет более новую ручную запись старой проекцией.
Удаление/истечение подписки одного продукта не удаляет общий кабинет/факты
другого продукта. Legacy destructive paths проверяются до включения web.

## 4. Метрики: полнота и методика

### 4.1. Нормативный каталог покрытия

Коды ниже новые публичные API-коды, не механическое переименование полей демо.
`{all,manual,unified}` означает три реально опубликованных кода с заменой
фигурной части, а не строку wildcard в запросе. `stock` = склады WB + FBS,
`transit` = оба направления. Ручной own/FF не прибавляется к FBS второй раз.

| Источник SKU / область | Коды и смысл |
| --- | --- |
| 6–11 | `orders_qty`, `orders_amount`, `artificial_orders_qty`, `artificial_orders_amount`, `organic_orders_qty`, `organic_orders_amount` |
| 13–14 | `plan_orders_qty`, `plan_orders_amount` |
| 16,18–19 | `carts_qty`, `cart_conversion`, `order_conversion` |
| 21–23,25 | `price_before_spp`, `spp_ratio`, `price_after_spp`, `rating_last_10` |
| 27–30 | `drr_orders`, `drr_organic`, `drr_organic_and_artificial`, `drr_buyouts` |
| 32–55 | `ad_spend_{all,manual,unified}`, `ad_cpm_bid_{all,manual,unified}`, `ad_impressions_{all,manual,unified}`, `ad_clicks_{all,manual,unified}`, `ad_ctr_{all,manual,unified}`, `ad_cpc_{all,manual,unified}`, `ad_carts_{all,manual,unified}`, `ad_orders_{all,manual,unified}` |
| Уточнение рекламной эффективности | `ad_ecpm_all`, `ad_cpo`, `ad_cps_estimated`, `cpo_all_orders`, `cps_all_buyouts`, `orders_per_1000_ad_impressions` |
| 61–63 | `organic_click_share`, `card_opens_qty`, `organic_card_opens_qty` |
| 65–67 | `buyout_ratio`, `buyouts_qty`, `buyouts_amount`; дополнительно `cancellations_qty`, если доступен корректный источник |
| 69–70,71–91 | `stock_fbs_qty`, `stock_wb_qty`; остаток по складам как измерение, не отдельный код каждого склада |
| 92–96 | `transit_qty`, `transit_to_customer_qty`, `transit_return_qty`, `stock_cover_days`, `available_sizes_qty` |
| Ручной склад / ФФ | `own_stock_qty`, отдельная сущность и признак пересечения с FBS |
| 98–100 | `frozen_cost_total`, `frozen_cost_stock`, `frozen_cost_transit` |
| 102–104 | `frozen_revenue_total`, `frozen_revenue_stock`, `frozen_revenue_transit` |
| 106–108 | `potential_profit_total`, `potential_profit_stock`, `potential_profit_transit` |
| 110,112,114–116 | `external_marketing_amount`, `marketing_total_amount`, `marketing_plan_ratio`, `marketing_budget_amount`, `marketing_budget_variance` |
| 117–120 | `current_unit_cost`, `commission_amount`, `acquiring_amount`, `fees_amount` |
| 121–123 | `logistics_forward_amount`, `logistics_return_amount`, `logistics_total_amount`, отдельно `logistics_per_buyout` |
| Расшифровка результата | `storage_amount`, `acceptance_amount`, `cogs_amount`, `operational_margin` |
| 124–126 | `operational_roi`, `operational_profit_per_buyout`, `operational_profit` |
| Дополнительно кабинет | `average_order_value`; top-5 по `orders_amount` с количеством/суммой и изменением состава |
| Дополнительно склейка | `group_unit_cost_sum`; «капитализация остатков» = alias `frozen_revenue_stock`, «денег в товаре» = alias `frozen_revenue_total` |
| Плановые итоги | `plan_buyouts_qty`, `plan_buyouts_amount`, `plan_cogs_amount`, `plan_internal_ads_amount`, `plan_external_ads_amount`, `plan_operational_profit`, `plan_margin`, `plan_roi`, `plan_completion`, `plan_expected_to_date_qty`, `forecast_orders_qty` |

Последние плановые расчёты доступны только с опубликованной методикой и нужными
затратами. Нельзя дорисовать прибыль как «выручка минус рекламный бюджет».
План-факт содержит количество/деньги/чек, выполнение, ожидаемое выполнение к дате,
отклонение и прогноз. ABC сохраняет три основания: маржинальный результат,
выручка выкупов, сумма заказов; XYZ и динамика воронки доступны отдельно.
Состав `AAA-Z` из старого шаблона не теряется при упрощении экранной матрицы.

### 4.2. Правила расчёта и известные расхождения

1. Потоки суммируются за даты; остатки/цены/капитал являются снимком на дату,
   не суммой дневных снимков. Если снимок старше границы, явно сообщить дату
   и stale, не называть сегодняшним. Ratio пересчитывается из баз, не средним процентов.
2. Current cost = среднее всех заполненных размеров, включая ноль и неактивные
   варианты. Пустые игнорируются. Если все пустые, стоимость неизвестна.
   Изменение O влияет на прошлый **операционный** РНП; история Q:AX не возвращается.
3. Замороженная стоимость = (WB + FBS + оба транзита) × текущая стоимость.
   Замороженная выручка использует цену **до СПП**. Разность есть потенциал
   **до комиссий/доставки/налога**, а не заработанная прибыль.
   В рабочем источнике цена до СПП для этой оценки берётся из среднего
   `order_sum/order_count` воронки, а не восстановлением цены по нынешней скидке.
   Цена карточки, средняя цена заказов и реальная сумма выкупов не взаимозаменяемы.
   Для ряда цен показывать дату/базу наблюдения; метод усреднения за период
   фиксируется метрикой/M1, нельзя называть latest snapshot исторической ценой.
4. Рабочий SKU-код берёт `buyout_count/buyout_sum` из воронки с привязкой к
   дате заказа; когорта дозревает. Текущий buyout = buyouts/orders этой когорты,
   а не автоматически buyouts/(buyouts+cancellations), как в демо.
   API указывает `date_basis=order_cohort` и `maturity`. События реализации
   по дате продажи/начисления являются другим отчётом, а не заменой числа молча.
5. Операционный результат текущего РНП: выручка выкупов из воронки минус стоимость
   выкупов, комиссия, эквайринг, прямая/обратная логистика, хранение, приёмка,
   внутренняя/внешняя реклама. **Без налога**. В текущем коде источники затрат
   могут иметь событийные даты, поэтому это оценка, не закрытый ОПиУ.
6. Комиссия/эквайринг/общая логистика в строках 118/119/123 фактически суммы ₽,
   хотя подписи шаблона местами говорили о процентах/единице. Единицы исправить.
7. `ad_cpm_bid_*` сохраняет смысл средней рекламной ставки из текущего источника.
   `ad_ecpm_all = spend/impressions*1000` отдельный показатель. Не заменять
   первый вторым под старым названием. Аналогично CPO кабинета от всех заказов
   и CPO рекламы от атрибутированных заказов имеют разные коды.
8. CPS из рекламных заказов и оценочного выкупа называется оценкой; фактическая
   стоимость выкупа требует атрибуции. Органические переходы по вычитанию
   рекламных кликов тоже оценка, возможное несовпадение источников не скрывается.
9. Текущий ROI имеет fallback на стоимость единицы при отсутствии стоимости
   продаж. Для новой унифицированной методики предлагается ratio от COGS без
   fallback, с null при нуле. Это **изменение методики**, требует решения M1 ниже,
   единой версии расчётов и сверки обеих проекций, не односторонней правки UI.
10. Запас в днях использует серверную скорость по окнам 30/7/3/1 с весами
    15/30/45/10%. Недостаток истории помечается; предполагаемые сроки поставки
    и страховой запас не становятся фактическими остатками.
11. Скрытые расходы/стоимость запрещают выдавать выводимые из них прибыль,
    ROI и замороженную стоимость. Frontend не восстанавливает restricted число
    через разность остальных показателей. Группы не суммируются повторно.
12. Текущие float/abs/нулевые fallback в legacy не становятся автоматически
    нормативом финансового ledger. Decimal, знак возвратов/корректировок и
    полнота проходят отдельные контрольные примеры. Расхождение не маскируется округлением.

Каждое определение метрики содержит `calculation_version`, единицу,
`aggregation=sum|snapshot|ratio|weighted|distinct`, допустимые измерения,
человекочитаемую формулу, источники, `date_basis`, разрешения и ограничения.
Нулевая база = null/`zero_denominator`; ноль с полными данными = настоящее 0.
Неизвестная себестоимость не даёт права объявить завышенный результат точным:
partial value с объяснением либо null, в зависимости от методики метрики.

## 5. Правила HTTP и данных

### 5.1. Адреса, значения, конверты

Будущий публичный API: same-origin `/api/web/v1` за HTTPS.
`O` ниже = `/organizations/{organization_id}`, `C` = `O/cabinets/{cabinet_id}`;
база добавляется к каждому пути. `I` = отдельный приватный `/api/internal/web/v1`.
Не использовать общий `X-API-Key` Google-таблиц в браузере.

Типы в следующих разделах являются схемами JSON, а не реализацией backend.
Поле без `?` обязательно; nullable обозначено `| null`. PATCH меняет только
перечисленные поля, отсутствие оставляет прежнее, null очищает лишь nullable.
Неизвестные поля отклоняются 422. PUT replacement всего ресурса не используется.

```ts
type Id = string;         // opaque, scoped by organization; never an array index
type DateKey = string;    // YYYY-MM-DD, a valid calendar date
type MonthKey = string;   // YYYY-MM
type Instant = string;    // RFC3339 UTC
type Decimal = string;    // no exponent, dot separator; never NaN/Infinity
type Money = Decimal;    // RUB, scale <= 2 on input; signed only where permitted
type Ratio = Decimal;    // 0.15 means 15%; may exceed 1 for ROI/DRR/completion
type Version = number;   // positive safe integer
type Period = { date_from: DateKey; date_to: DateKey };
type Entity = { id: Id; version: Version; created_at: Instant; updated_at: Instant };
type Option = { id: Id; label: string };
type Page<T> = { items: T[]; next_cursor: string | null; total: number | null };
type Response<T> = {
  data: T;
  meta: { request_id: string; contract_revision: "web-2026-09-27" };
};
type ApiError = {
  error: {
    code: string; message: string; request_id: string; retryable: boolean;
    field_errors: { pointer: string; code: string; message: string }[];
    current_version?: Version; retry_after_seconds?: number;
  };
};
```

Money input: абсолютное значение <= `999999999999.99`, неотрицательно кроме
явных signed opening balances/корректировок; precision ответов описывает метрика.
Доли входных выкупа/СПП/складов 0..1 (для расчёта юнита выкуп >0), не 0..100.
Размеры в см, объём в литрах, продолжительность в днях; counts целые >=0,
безопасные для JSON integer. Агрегированная дробная скорость/среднее = Decimal.
Все WB IDs, barcodes, Telegram ID строки. Часовой пояс аналитики `Europe/Moscow`;
границы дат включены, UTC применяется только к timestamps. Валюта API фиксирована RUB.

### 5.2. Пагинация, фильтры, объём

GET списков: `limit=50` (1..200), `cursor`, `search` <=200 символов,
`sort` из allowlist конкретного ресурса, `direction=asc|desc`.
Указанные endpoint-фильтры дополняют это, остальные отклоняются.
Cursor непрозрачен и привязан к tenant/фильтрам/сортировке; стабильный tie-breaker ID.
Для живых каталогов изменение данных может сдвинуть выдачу, для отчётов snapshot
заморожен. `total=null` означает «не вычисляли», а не ноль.

Общие product filters: `product_ids`, `variant_ids`, `brand_ids`, `category_ids`,
`group_ids`, `active=all|true|false`, `search`; пустой список = без фильтра внутри
уже авторизованного scope. Смешение чужих ID = 404, не молчаливое расширение выборки.
Для GET массивы повторяют ключ query; в JSON обычные массивы.
Facet справочники tenant-specific с поиском/пагинацией, не тысячи опций в HTML.

Начальные проектные bounds: JSON <=1 MiB; batch <=200 элементов, план <=2000
изменённых дневных значений за один commit; <=20 складов калькулятора;
отчёт <=366 дней, <=128 метрик и <=100 ID каждого фильтра; экспорт асинхронно.
Это не заявленные квоты WB и не гарантии нагрузки. Сервер возвращает ограничения
в capabilities; повышение только после измерений, изменение документируется.
Крупную вставку UI предлагает явно разделить, не сохраняет первые N строк молча.

### 5.3. Сохранение, версии и повторы

Все изменяющие POST/PATCH/DELETE требуют `Idempotency-Key` (UUID) и CSRF.
Исключения: приватные машинные ручки имеют собственную аутентификацию;
чистые POST отчётов/preview/calculate требуют CSRF, но не Idempotency-Key.
GET никогда не проводит документы, не включает сбор и не создаёт платежи.

GET одиночного изменяемого ресурса отдаёт `ETag: "v7"`. PATCH/DELETE/действия
с версионируемым ресурсом требуют `If-Match: "v7"`; batch отдельных сущностей
содержит `expected_version` каждого элемента. План меняется по одной версии
родителя. Создание без If-Match; POST чистого preview без него, но явно несёт
входную версию где это необходимо. Auth-действия и отзыв непогашенного приглашения
не используют ETag: они защищены проверкой состояния/одноразовости и idempotency.

Backend хранит результат мутации >=24 часов по user+tenant+method+path+key,
с hash тела и If-Match. При точном повторе возвращает тот же результат **до**
повторной проверки старого If-Match, но **после** актуальной авторизации.
Тот же ключ с другим содержимым = 409. Платёжный event ID дополнительно уникален
долгосрочно. Сетевой timeout не доказывает провал записи.

Batch атомарен: либо все поля/строки валидны и версии совпадают, либо изменений
нет; ошибки содержат pointer элемента. Не использовать 207 для частичной записи.
На конфликте backend возвращает текущую версию, не делает last-write-wins.
UI сохраняет черновик, предлагает загрузить актуальное/сравнить/применить заново.

```ts
type Mutation<T> = {
  resource: T;
  projection: { sheets: "not_linked" | "queued" | "delivered" | "failed" };
  recalculation: "not_needed" | "queued" | "ready";
  job_id: Id | null;
};
type Job = {
  id: Id; kind: "report" | "recalculation" | "sync" | "connection" | "export" | "import" | "ai";
  status: "queued" | "running" | "waiting_quota" | "succeeded" | "failed";
  progress: number | null; retry_at: Instant | null;
  result: { resource_type: string; resource_id: Id } | null;
  error: ApiError["error"] | null; created_at: Instant; updated_at: Instant;
};
```

Обычная запись = 200 `Mutation<T>`, создание = 201 `Mutation<T>` + Location,
архивация/действие = 200 `Mutation<T>`, отзыв сессии/удаление черновика = 204.
Долгая команда = 202 `Job` + Location. GET Job = 200, но `failed` не успех задачи.
Проверка очереди по `Retry-After`, по умолчанию 3 секунды, без перекрытия запросов.
Смена вкладки не отменяет уже принятую серверную запись.

### 5.4. Общие ошибки

Каждая ручка наследует этот набор в применимых случаях; разделы ниже добавляют
доменные коды. Не нужно дублировать 401/403/500 у каждого запроса.

| HTTP | Код | Смысл и реакция frontend |
| --- | --- | --- |
| 400 | `MALFORMED_JSON`, `INVALID_CURSOR` | Исправить запрос; не автоматический retry |
| 401 | `AUTH_REQUIRED`, `SESSION_EXPIRED` | Скрыть защищённые данные; вход, без повтора mutation после входа автоматически |
| 403 | `PERMISSION_DENIED`, `SUBSCRIPTION_REQUIRED`, `CSRF_INVALID`, `AI_CONSENT_REQUIRED` | Показать конкретное ограничение; это не отсутствие сессии |
| 404 | `NOT_FOUND` | Не найдено или недоступно; не раскрывать существование чужого объекта |
| 409 | `VERSION_CONFLICT`, `INVALID_STATE`, `IDEMPOTENCY_CONFLICT`, `WRITE_SOURCE_LOCKED` | Не потерять локальный ввод; сверка/перечитывание/смена источника |
| 409 | `DATA_INCOMPLETE`, `PERIOD_CLOSED`, `PLAN_ALREADY_PUBLISHED`, `CABINET_ALREADY_CONNECTED` | Нужен доменный следующий шаг; не повторять бесконечно |
| 409 | `REPORT_NOT_READY`, `AI_BUDGET_EXCEEDED` | Дождаться задачи / показать лимит, не покупать автоматически |
| 410 | `CHALLENGE_EXPIRED`, `REPORT_EXPIRED`, `PREVIEW_EXPIRED`, `EXPORT_EXPIRED` | Начать новую сессию входа/срез/preview/экспорт явно |
| 412 | `ETAG_MISMATCH` | Одиночный ресурс изменился; показать конфликт; batch использует 409 |
| 413 | `PAYLOAD_TOO_LARGE` | Разделить или уменьшить ввод, ничего не сохранено |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | Неподдерживаемый JSON/тип файла |
| 422 | `VALIDATION_ERROR`, `UNSUPPORTED_FILTER`, `UNSUPPORTED_METRIC` | field_errors рядом с полями |
| 428 | `PRECONDITION_REQUIRED` | Нет If-Match/expected_version/Idempotency-Key там, где обязательны |
| 429 | `RATE_LIMITED` | API limit; Retry-After и явное время следующего действия |
| 500 | `INTERNAL_ERROR` | Нейтральное сообщение и request ID, без traceback |
| 502 | `UPSTREAM_ERROR` | Сбой зависимости, безопасный повтор по признаку retryable |
| 503 | `SERVICE_UNAVAILABLE`, `FEATURE_NOT_READY` | Модуль/сервис пока недоступен, не демо-ответ вместо факта |
| 504 | `UPSTREAM_TIMEOUT` | Результат записи может быть неизвестен, повтор той же операции |

Ответ об ошибке содержит `field_errors: []`, если полевых ошибок нет.
Retry-After обязателен для 429, для 503 если сервер знает срок.
Детали исходного WB HTTP не выдаются как необработанный текст пользователю.
HTTP200 с JSON null провайдера, локальное ожидание quota и реальный upstream429
разные причины в диагностике. Отсутствие явного 429 не доказывает полноту данных.

## 6. Вход, права, подписка и команда

### 6.1. Вход через нового бота

Cookie сессии `__Host-ps_session`: Secure, HttpOnly, Path=/, без Domain,
SameSite=Lax. Browser-binding challenge также HttpOnly. CSRF token только в памяти,
передача `X-CSRF-Token`; backend проверяет Origin и точный разрешённый host.
Разрешены только локальные `return_path`, без `//host`, схем и внешних redirect.
Сессия не хранится в localStorage. Отдельный access/refresh flow пока не нужен.

| Метод / путь | Вход | Ответ | Особенности |
| --- | --- | --- | --- |
| `GET /auth/csrf` | Нет | 200 `{token, expires_at}` | Работает до входа, no-store |
| `POST /auth/telegram/challenges` | `{return_path: string}` | 201 `LoginChallenge` | Idempotency-Key, browser binding, TTL 5 минут |
| `GET /auth/telegram/challenges/{id}` | Только bound browser | 200 `LoginChallenge` | Poll >=2,5 с, 404 чужой challenge, 410 expired |
| `DELETE /auth/telegram/challenges/{id}` | Без тела | 204 | Отмена pending/approved, не отзыв уже выданной сессии |
| `POST /auth/telegram/exchange` | `{challenge_id, expected_telegram_id}` | 200 `Session` + cookie | Одноразовый, сверка identity/binding/срока; 409 invalid state |
| `GET /auth/me` | Cookie | 200 `Session` | Только 401 трактовать как «не вошёл» |
| `POST /auth/logout` | `{}` | 204 | Отзыв текущей сессии; локально убрать защищённые данные |
| `POST /auth/logout-all` | `{}` | 204 | Отзыв всех сессий пользователя |
| `POST I/login-approvals` | `{challenge_token, telegram_user_id, decision: approve\|deny, update_id}` | 200 `{accepted: true}` | Только бот, service auth; identity из проверенного Telegram update |

```ts
type LoginChallenge = {
  id: Id; status: "pending" | "approved" | "denied" | "consumed";
  comparison_code: string; bot_url: string; expires_at: Instant;
  approved_identity: { telegram_id: string; display_name: string } | null;
};
type Session = {
  user: { id: Id; display_name: string; telegram_id: string };
  organization_ids: Id[]; expires_at: Instant;
};
```

На странице код сравнения, подтверждение в боте, затем явное «Войти как …»
в браузере. До exchange не создавать авторизованную сессию. Exchange exact retry
после потери ответа безопасно возвращает ту же identity/сессию для bound browser
в пределах TTL идемпотентности; не создаёт бесконечную цепочку новых сессий.
Бот не принимает Telegram ID из браузера как доказательство личности.

### 6.2. Организация и capabilities

```ts
type Grant = { action: string; scope: "organization" | "cabinets"; cabinet_ids: Id[] };
type Organization = Entity & { name: string; timezone: "Europe/Moscow"; currency: "RUB" };
type Capability = {
  key: string; state: "ready" | "read_only" | "unavailable";
  reason: string | null; write_source: "web" | "sheets" | "shared_versioned" | null;
};
type Access = {
  grants: Grant[]; capabilities: Capability[];
  entitlements: { product: "web" | "sheets"; state: "trial" | "active" | "grace" | "expired" | "none";
    valid_until: Instant | null }[];
  bot_url: string | null;
  limits: { batch_items: number; plan_cells: number; report_days: number;
    report_metrics: number; unit_warehouses: number; json_bytes: number };
};
```

Пустой `cabinet_ids` при scope=cabinets даёт **ноль** кабинетов, не все.
Основные actions: `analytics.read`, `catalog.read`, `catalog.write`, `costs.read`,
`costs.write`, `planning.read/write/publish`, `marketing.read/write`,
`inventory.read/write`, `finance.read/write/post/close`, `ai.read/run`,
`cabinet.manage`, `team.manage`, `settings.manage`, `export.create`, `audit.read`.
Роли как начальные пресеты: owner, admin, analyst, operator, accountant.
Owner имеет всё; admin без ownership transfer; analyst только разрешённое
чтение; operator ручной ввод без банков/стоимости по умолчанию; accountant
финансы и стоимость без управления секретами. API отдаёт effective grants,
frontend не вычисляет их из названия роли. Последний owner не удаляется.

Capabilities для модулей отдельно от прав и оплаты: `reports`, `planning`,
`unit_economics`, `finance`, `period_close`, `ai`, `imports`, `sync_request`.
Оплаченный, но ещё не реализованный модуль не выглядит работающим.
Доступ к данным web требует одновременно членство, effective grant, capability
и серверно действующий entitlement `web` в trial/active/grace. Grace имеет
конечный серверный срок и предупреждение. Expired/none не мешает войти,
прочитать `/auth/me`, список своих организаций и `/access`, выйти или перейти
в бота, но не открывает отчёты. Оплата `sheets` сама по себе не даёт web-доступ.

| Метод / путь | Вход / фильтры | Ответ | Доступ |
| --- | --- | --- | --- |
| `GET /organizations` | list | 200 `Page<Organization>` | Session |
| `GET O` | Нет | 200 `Organization` | Membership |
| `GET O/access` | Нет | 200 `Access` | Membership, даже при истёкшем web |
| `PATCH O` | `{name?: string}` | 200 `Mutation<Organization>` | settings.manage + If-Match |
| `GET O/members` | list, sort=display_name | 200 `Page<Member>` | team.manage |
| `POST O/invitations` | `{role, cabinet_ids, expires_in_days: 1..7}` | 201 `Invitation` | team.manage; нельзя выдать больше своих прав |
| `POST /invitations/accept` | `{token}` | 200 `Member` | Session; одноразовый токен, явное вступление |
| `PATCH O/members/{id}` | `{role?, cabinet_ids?}` | 200 `Mutation<Member>` | team.manage + If-Match |
| `DELETE O/members/{id}` | Нет | 204 | team.manage + If-Match; проверка последнего owner |
| `DELETE O/invitations/{id}` | Нет | 204 | team.manage; отзыв непогашенного приглашения |

`Member = Entity + {user_id, display_name, role, cabinet_ids}`.
`Invitation = {id, role, cabinet_ids, expires_at, invitation_url}`; URL выдаётся
один раз, token в fragment, не в access log/query. Browser меняет fragment на
POST body, удаляет из адреса. Роль owner через приглашение не назначается.
Role enum для приглашений/PATCH: admin|analyst|operator|accountant.
Права/роль членства меняются только в границах прав инициатора; изменение
последнего owner через общий PATCH также запрещено. Смена владельца не входит
в этот CRUD. Удаление membership немедленно влияет на доступ существующих сессий.

### 6.3. Покупка доступа

Browser не создаёт payment, не отправляет `paid=true`, не активирует подписку.
По доверенной ссылке открывается новый бот сайта; после покупки `GET O/access`.
Проверенное событие от платёжного контура обрабатывается приватно:
`POST I/payment-events` с `{event_id, provider, provider_payment_id,
organization_id, product:"web", offer_id, amount:Money, currency:"RUB",
status:"paid"|"refunded", occurred_at}` → 200 `{accepted:true}`.
Service auth не заменяет сверку server-to-server с провайдером/его подписью;
сумма, валюта, оффер и получатель сверяются с заказом сервера. Не принимать
произвольные сроки подписки из события. Дедуп по event ID и payment ID/state,
переупорядоченные refund/paid не должны вернуть отозванный доступ.
Выбор провайдера/офферов и политика grace/refund согласуются отдельно.

## 7. Кабинеты, состояние источников и задания

```ts
type Cabinet = Entity & {
  name: string; seller_id: string; status: "connecting" | "active" | "paused" | "error";
  linked_sheet: { url: string; status: string } | null;
};
type DatasetCoverage = {
  dataset: "catalog" | "funnel" | "ads" | "stocks" | "finance" | "tariffs" | "manual";
  available_from: DateKey | null; available_to: DateKey | null;
  last_success_at: Instant | null; complete_through: DateKey | null;
  status: "complete" | "partial" | "missing" | "stale" | "restricted";
  missing_periods: Period[]; possibly_incomplete: boolean;
  reason: string | null; next_attempt_at: Instant | null;
};
type SyncStatus = {
  cabinet_id: Id; state: "idle" | "queued" | "running" | "waiting_quota" | "failed";
  active_job_id: Id | null; next_allowed_at: Instant | null;
  datasets: DatasetCoverage[];
};
```

| Метод / путь | Вход / фильтры | Ответ | Доступ / ошибки |
| --- | --- | --- | --- |
| `GET O/cabinets` | list, sort=name | 200 `Page<Cabinet>` | Membership, только разрешённые |
| `GET C` | Нет | 200 `Cabinet` | Разрешённый кабинет |
| `POST O/cabinet-connections` | `{wb_token, display_name?}` | 202 `Job` | cabinet.manage; 409 duplicate, 422 invalid token |
| `PATCH C` | `{name?:string, status?:active\|paused}` | 200 `Mutation<Cabinet>` | cabinet.manage + If-Match; connecting не активируется вручную |
| `POST C/token-rotations` | `{wb_token}` | 202 `Job` | cabinet.manage + If-Match; проверить тот же seller ID |
| `GET C/sync-status` | Нет | 200 `SyncStatus` | analytics.read |
| `POST C/sync-requests` | `{datasets: DatasetCoverage["dataset"][]}` | 202 `Job` | cabinet.manage, capability sync_request; существующая работа переиспользуется |
| `GET O/jobs/{id}` | Нет | 200 `Job` | Проверить область и право на исходную операцию |

`wb_token` write-only, редактируется в защищённой форме, не возвращается/логируется/
сохраняется frontend. При vendor-validation delay создаётся waiting_quota job,
а не сообщение «не удалось создать таблицу» или «неверный ключ».
Пауза web не должна незаметно остановить сбор, нужный оплаченной таблице:
status=paused выключает web-triggered demand, scheduler учитывает оба продукта.
Удаление кабинета с общей историей не входит в публичный CRUD первой версии.

`done` сборщика не означает complete dataset. Особенно финансовая выгрузка
с остановленной пагинацией/`possibly_incomplete` не допускает закрытие периода.
Кнопка обновления лишь ставит заявку в существующий seller-scoped scheduler,
не сбрасывает budget и не вызывает WB из HTTP-запроса интерфейса.

## 8. Отчёты, фильтры и детализация

Один механизм среза, но специализированный UI каждого отчёта. Это не один
универсальный экран-таблица. DTO отчёта не содержит HTML, формулы для выполнения
в браузере или инструкции произвольных API-вызовов.

```ts
type Filters = {
  product_ids?: Id[]; variant_ids?: Id[]; brand_ids?: Id[];
  category_ids?: Id[]; group_ids?: Id[]; active?: "all" | "true" | "false";
  search?: string;
};
type ReportKind = "overview" | "rnp" | "prices" | "marketing" | "abc_xyz" |
  "heatmap" | "inventory" | "supply_needs" | "plan_fact" | "cashflow" | "pnl" | "reconciliation";
type Dimension = "cabinet" | "product" | "variant" | "group" | "warehouse" |
  "campaign" | "region" | "date" | "weekday" | "hour" | "category" | "cash_account";
type ReportInput = {
  kind: ReportKind; cabinet_ids: Id[]; period: Period; comparison_period?: Period;
  filters?: Filters; metric_codes?: string[]; group_by: Dimension[];
  granularity: "day" | "week" | "month"; options?: ReportOptions;
};
type ReportOptions =
  | { kind: "abc_xyz"; abc_basis: "margin" | "buyouts" | "orders";
      classification_version: string }
  | { kind: "heatmap"; x: "date" | "weekday" | "hour";
      y: "product" | "category" | "weekday"; metric_code: string }
  | { kind: "inventory"; as_of: DateKey }
  | { kind: "supply_needs"; as_of: DateKey; horizon_days: number; safety_days: number }
  | { kind: "marketing"; campaign_ids: Id[]; ad_type: "all" | "manual" | "unified" }
  | { kind: "plan_fact"; plan_source: "published"; as_of: DateKey }
  | { kind: "cashflow"; cash_account_ids: Id[]; cash_category_ids: Id[];
      activity: "all" | "operating" | "investing" | "financing" }
  | { kind: "pnl"; basis: "management"; period_close_id?: Id }
  | { kind: "reconciliation"; datasets: DatasetCoverage["dataset"][] };
type MetricDefinition = {
  code: string; title: string; unit: "RUB" | "ratio" | "count" | "days" | "rating";
  scale: number; aggregation: "sum" | "snapshot" | "ratio" | "weighted" | "distinct";
  description: string; formula_description: string; source_datasets: string[];
  allowed_dimensions: Dimension[]; required_actions: string[];
  date_basis: "order_cohort" | "event" | "snapshot" | "payment" | "recognition" | "planned" | "mixed";
  calculation_version: string; availability: "available" | "not_ready";
};
type Cell = {
  value: Decimal | number | null;
  status: "complete" | "partial" | "missing" | "not_applicable" | "restricted" | "stale";
  reason: string | null; as_of: Instant | null;
  maturity: "final" | "maturing" | "unknown" | null;
};
type Report = {
  id: Id; kind: ReportKind; status: "preparing" | "ready" | "failed";
  input: ReportInput; data_version: string; calculation_version: string;
  expires_at: Instant; job_id: Id | null; error: ApiError["error"] | null;
  coverage: DatasetCoverage[];
};
type ReportRow = {
  id: Id; dimensions: { key: Dimension; id: string; label: string }[];
  cells: Record<string, Cell>; comparison_cells: Record<string, Cell> | null;
  change_cells: Record<string, { absolute: Cell; relative: Cell }> | null;
  drilldown_available: boolean;
  classification?: Classification;
};
type Classification = {
  abc_margin: "A" | "B" | "C" | null; abc_buyouts: "A" | "B" | "C" | null;
  abc_orders: "A" | "B" | "C" | null; xyz: "X" | "Y" | "Z" | null;
  mean_daily_orders: Cell; standard_deviation: Cell;
  coefficient_of_variation: Cell; reason: string | null;
};
type ReportSummary = {
  cells: Record<string, Cell>; comparison_cells: Record<string, Cell> | null;
  change_cells: Record<string, { absolute: Cell; relative: Cell }> | null;
  top_products: ReportRow[];
  issues: { code: string; severity: "info" | "warning" | "error";
    message: string; affected_metric_codes: string[] }[];
};
type SeriesPoint = { bucket: string; label: string; cells: Record<string, Cell> };
type Heatmap = {
  x: { id: string; label: string }[]; y: { id: string; label: string }[];
  cells: { x_id: string; y_id: string; value: Cell; observations: number }[];
  metric_code: string; min: Decimal | number | null; max: Decimal | number | null;
};
```

`options.kind` обязан совпадать с `kind`; для остальных видов options отсутствует.
`cashflow`/`pnl` требуют finance.read; товарные фильтры в cashflow запрещены:
нельзя притворяться, что каждая банковская операция привязана к SKU.
Сводка нескольких кабинетов только внутри одной организации и разрешённых прав.
Организационные нераспределённые начисления показываются отдельной строкой,
не размножаются по выбранным кабинетам. `cabinet_ids` обязателен и непустой;
организационные финансовые итоги включают нераспределённое только при выборе
всех доступных кабинетов и organization-scoped finance.read, иначе явно исключают.

В reports max 2 group_by; разрешённые сочетания отдаёт `/report-definitions`.
Heatmap: date×product, weekday×product, date×category; weekday×hour только при
наличии проверенного почасового источника. Нельзя синтезировать часы из daily.
Сравнение: равная длина не обязательна, но API/экран показывают обе длины;
relative change при нуле базы null. По умолчанию UI предлагает предыдущий
диапазон той же длины, пользователь подтверждает. Для cashflow opening balance
не зависит от длины comparison; для snapshots показывать конкретные as_of.

| Метод / путь | Запрос | Ответ | Дополнительные условия |
| --- | --- | --- | --- |
| `GET O/metrics` | `report_kind?`, list, sort=code | 200 `Page<MetricDefinition>` | Без выдачи скрытых финансовых баз; каталог полей, не values |
| `GET O/report-definitions` | Нет | 200 `{items: ReportDefinition[]}` | Capability/доступные измерения/методики |
| `POST O/filter-options` | `{cabinet_ids, filters, facet:brand\|category\|product\|group\|warehouse, search?, cursor?, limit?}` | 200 `Page<Option>` | Read-only POST; tenant scope, собственный facet не фильтрует сам себя |
| `POST O/reports` | `ReportInput` | 200 `Report` ready или 202 `Report` preparing + Location | Read-only POST, новый/повторно используемый immutable snapshot |
| `GET O/reports/{id}` | Нет | 200 `Report` | 410 expired, полная повторная проверка доступа |
| `GET O/reports/{id}/summary` | Нет | 200 `ReportSummary` | Тот же срез, суммы не складываются из страниц |
| `GET O/reports/{id}/series` | `metric_codes` repeated, `cursor?`, `limit?` | 200 `Page<SeriesPoint>` | Коды из input report, bucket по заданной granularity |
| `GET O/reports/{id}/rows` | `cursor?`, `limit?`, `sort?`, `direction?`, `metric_codes?` | 200 `Page<ReportRow>` | sort только dimension label или metric из этого отчёта |
| `GET O/reports/{id}/heatmap` | `y_cursor?`, `limit?` | 200 `{matrix:Heatmap, next_y_cursor:string\|null}` | Только kind=heatmap, шкала общая для всего среза, не страницы |
| `POST O/reports/{id}/drilldowns` | `{row_id?:Id, metric_code:string, group_by:Dimension[]}` | 200/202 `Report` | Только сужение, тот же data_version; не расширить чужой scope |

`Option={id,label}`; `ReportDefinition={kind, allowed_groupings:Dimension[][],
allowed_metrics:string[], default_metrics:string[], supports_comparison:boolean,
available_granularities:string[], classification_versions:string[], state, reason}`.
state=ready|unavailable, reason nullable. Default metrics покрывают краткий UI;
«все метрики» явно запрашивает каталог, до 128 в одном срезе. Подгрузка блоков
не создаёт новые версии данных. Срок report 24 часа; проверка ACL на каждом GET,
доступ не становится вечным из-за знания UUID. Snapshot включает raw/manual
versions, cost revision, plan publication и методику. Частично готовый source
может дать ready report с partial cells, но не ложный complete.

Для ABC отрицательная прибыль/нули, пороги, период дискретизации XYZ и
минимальное число наблюдений определяются `classification_version` (M2).
Результат rows дополнительно имеет `classification` для kind=abc_xyz:
`{abc_margin,abc_buyouts,abc_orders: A|B|C|null, xyz:X|Y|Z|null,
mean_daily_orders:Cell, standard_deviation:Cell, coefficient_of_variation:Cell,
reason:string|null}`. Нет наблюдений не означает класс C/Z.

## 9. Каталог, стоимость, группы и заметки

```ts
type Product = Entity & {
  cabinet_id: Id; nm_id: string; seller_article: string; title: string;
  image_url: string | null; brand: Option | null; category: Option | null;
  active: boolean; group_ids: Id[]; variant_count: number;
  current_unit_cost: Cell;
};
type Variant = Entity & {
  product_id: Id; chrt_id: string | null; barcodes: string[]; size: string | null;
  active: boolean; cost: Money | null; cost_status: "available" | "restricted";
  supply: { units_per_box: number | null; supplier_lead_days: number | null;
    wb_lead_days: number | null; decision_days: number | null };
};
type Group = Entity & { name: string; product_ids: Id[]; archived: boolean };
type Note = Entity & {
  target_type: "product" | "group" | "cabinet"; target_id: Id;
  date: DateKey | null; text: string; author_id: Id;
};
```

Редактируется только пользовательский слой. Название/категория/цена WB здесь
read-only; изменение `Product.active` не скрывает historical факт и не исключает
размеры из расчёта средней стоимости. Archived group остаётся в истории.
Variant.cost скрывается при отсутствии costs.read, одновременно cost_status=restricted.
Товарная карточка подгружает динамику через report, а не раздувает Product сотней
полей разных периодов. Настоящая цена WB и гипотетическая цена юнита различны.

| Метод / путь | Вход / фильтры | Ответ | Право |
| --- | --- | --- | --- |
| `GET C/products` | list + Filters, sort=title\|seller_article\|updated_at | 200 `Page<Product>` | catalog.read |
| `GET C/products/{id}` | Нет | 200 `Product` | catalog.read |
| `GET C/products/{id}/variants` | list, sort=size | 200 `Page<Variant>` | catalog.read |
| `GET C/variants/{id}` | Нет | 200 `Variant` + ETag | catalog.read |
| `PATCH C/products/{id}` | `{active?:boolean}` | 200 `Mutation<Product>` | catalog.write + If-Match |
| `PATCH C/variants/{id}` | `{active?:boolean, supply?:Variant["supply"]}` | 200 `Mutation<Variant>` | catalog.write + If-Match |
| `PATCH C/variant-costs` | `{items:[{variant_id, expected_version, cost:Money\|null}]}` | 200 `Mutation<Variant[]>` | costs.write; atomic batch; revision варианта |
| `GET C/groups` | list, archived?, sort=name | 200 `Page<Group>` | catalog.read |
| `GET C/groups/{id}` | Нет | 200 `Group` | catalog.read |
| `POST C/groups` | `{name, product_ids}` | 201 `Mutation<Group>` | catalog.write |
| `PATCH C/groups/{id}` | `{name?, product_ids?, archived?}` | 200 `Mutation<Group>` | catalog.write + If-Match |
| `GET C/notes` | list, target_type, target_id, date_from?, date_to?, sort=created_at | 200 `Page<Note>` | catalog.read |
| `POST C/notes` | `{target_type,target_id,date,text}` | 201 `Mutation<Note>` | catalog.write |
| `PATCH C/notes/{id}` | `{text?:string, date?:DateKey\|null}` | 200 `Mutation<Note>` | catalog.write + If-Match |
| `DELETE C/notes/{id}` | Нет | 204 | catalog.write + If-Match, аудит удаления |

Имена 1..200, notes 1..4000 символов. Размеры одного nm_id не склеиваются по
одинаковому seller_article другого nm_id. Barcode имеет смысл внутри кабинета,
не идентификатор клиента. Возможные дубли/неразрешённые mappings блокируют запись.
Группы <=1000 product IDs на ресурс и в пределах 1 MiB; большие группы требуют
расширения membership API отдельной согласованной задачей, не усечения массива.

## 10. Планы и план-факт

Отдельные права на чтение, правку и публикацию. В первой версии источник ввода
плана только вариант/месяц. Кабинет/категория/группа показывают агрегаты этих
строк, а не независимые перекрывающиеся планы. Организационные расходы не
раскидываются по товарам frontend. Нет `scenario` даже с единственным `base`.

```ts
type Plan = Entity & {
  cabinet_id: Id; month: MonthKey; status: "draft" | "published";
  based_on_publication_id: Id | null; published_at: Instant | null;
  totals: Record<string, Cell>;
};
type PlanRow = {
  variant_id: Id; product_id: Id; seller_article: string; size: string | null;
  monthly_orders_qty: number; days: { date: DateKey; orders_qty: number }[];
  average_order_value: Money | null; buyout_ratio: Ratio | null;
  internal_ads_budget: Money | null; external_ads_budget: Money | null;
  current_unit_cost: Cell; calculated: Record<string, Cell>;
};
type PlanRowPatch = {
  variant_id: Id;
  days?: { date: DateKey; orders_qty: number }[];
  average_order_value?: Money | null; buyout_ratio?: Ratio | null;
  internal_ads_budget?: Money | null; external_ads_budget?: Money | null;
};
type DistributionInput = {
  expected_version: Version;
  items: { variant_id: Id; monthly_orders_qty: number }[];
  method: "equal" | "weekday_weights";
  weekday_weights?: Decimal[]; replace_existing_days: boolean;
};
type PlanPreview = {
  id: Id; plan_id: Id; expected_version: Version; expires_at: Instant;
  rows: PlanRow[]; warnings: string[];
};
```

Все даты days внутри month, уникальны; целые >=0. Clearing day вводится как 0,
не null. Не заполненная плановая метрика null, не ноль; 0 budget допустим.
Monthly total есть сумма days на сервере. `weekday_weights` ровно 7 значений
понедельник..воскресенье, неотрицательные, ненулевая сумма; распределение целое,
остаток детерминированно по датам. Месячный ввод только через preview, без
неявного пересчёта вручную заданных дней. Preview показывает заменяемые дни.
Общий лимит 2000 дневных значений действует и при распределении: в 31-дневном
месяце не более 64 полных строк за один preview/commit. При превышении 422,
UI предлагает явно разделить выбор, а не частично распределить план.

| Метод / путь | Вход / фильтры | Ответ | Особенности |
| --- | --- | --- | --- |
| `GET C/plans` | list, month?, status?, sort=month | 200 `Page<Plan>` | planning.read |
| `POST C/plans` | `{month, based_on_publication_id:Id\|null}` | 201 `Mutation<Plan>` | planning.write, один текущий draft, 409 INVALID_STATE при дубле |
| `GET C/plans/{id}` | Нет | 200 `Plan` + ETag | planning.read |
| `GET C/plans/{id}/rows` | list + Filters, sort=seller_article\|monthly_orders_qty | 200 `Page<PlanRow>` | planning.read; version родителя в header ETag |
| `PATCH C/plans/{id}/rows` | `{items:PlanRowPatch[]}` | 200 `Mutation<{plan:Plan, rows:PlanRow[]}>` | planning.write + If-Match, atomic, только изменённые rows в ответе |
| `POST C/plans/{id}/distribution-previews` | `DistributionInput` | 200 `PlanPreview` | Read-only; TTL 10 минут; <=200 rows |
| `POST C/plans/{id}/apply-distribution` | `{preview_id}` | 200 `Mutation<{plan:Plan, rows:PlanRow[]}>` | planning.write + If-Match; повторная проверка versions/hash |
| `POST C/plans/{id}/publish` | `{expected_publication_id:Id\|null}` | 200 `Mutation<Plan>` | planning.publish + If-Match; 409 PLAN_ALREADY_PUBLISHED при изменении текущей публикации |
| `DELETE C/plans/{id}` | Нет | 204 | planning.write + If-Match, только draft |

Текущая публикация на кабинет/месяц единственна по ограничению БД. Предыдущая
версия не теряется. Опубликованные строки immutable; правка создаёт draft.
После commit DB факт сохранения показывается сразу, пересчёт report может идти
отдельно. Ссылки отчёта хранят plan publication ID, а не «текущий на любой момент».

Устойчивость grid: не менять keys по версии, не размонтировать строки на refetch,
не подменять dirty draft серверными values. Ответ запроса A применяется к
подтверждённому состоянию, но не затирает последующий ввод B. Повтор B использует
новую версию только после разрешения A. Для одного плана очередь saves в UI
последовательна; это дополняет серверный CAS, не заменяет его.

## 11. Маркетинг, склад и поставки

### 11.1. Маркетинг

```ts
type Campaign = {
  id: Id; wb_campaign_id: string; name: string;
  type: "manual" | "unified" | "unknown"; status: string; product_ids: Id[];
};
type MarketingEntryInput = {
  date: DateKey; product_id: Id | null; channel: string; amount: Money;
  comment: string; source_reference: string | null;
};
type MarketingEntry = Entity & MarketingEntryInput & {
  linked_accrual_id: Id | null; cash_entry_ids: Id[]; archived: boolean;
};
type OrderAdjustmentInput = {
  date: DateKey; product_id: Id; variant_id: Id | null;
  quantity: number; orders_amount: Money; expense_amount: Money;
  comment: string; source_reference: string | null;
};
type OrderAdjustment = Entity & OrderAdjustmentInput & { archived: boolean };
```

Корректировка хранит свои количество/сумму, а не выдумывает цену по текущей карточке.
До применения сверяется доступная база WB; превышение органической базы = 422
с предупреждением о расхождении, не отрицательная органика молча.
Поправка не создаёт факт WB и не удаляет сырьевые заказы. Расход корректировки
отдельно от суммы заказов, исключает двойное включение в маркетинг.

| Метод / путь | Вход / фильтры | Ответ | Право |
| --- | --- | --- | --- |
| `GET C/campaigns` | list, type?, product_id?, sort=name | 200 `Page<Campaign>` | marketing.read |
| `GET C/marketing-entries` | list, date_from/date_to?, product_id?, sort=date | 200 `Page<MarketingEntry>` | marketing.read |
| `GET C/marketing-entries/{id}` | Нет | 200 `MarketingEntry` | marketing.read |
| `POST C/marketing-entries` | `MarketingEntryInput` | 201 `Mutation<MarketingEntry>` | marketing.write |
| `PATCH C/marketing-entries/{id}` | Частичный `MarketingEntryInput`, `archived?` | 200 `Mutation<MarketingEntry>` | marketing.write + If-Match |
| `GET C/order-adjustments` | list, date_from/date_to?, product_id?, sort=date | 200 `Page<OrderAdjustment>` | marketing.read |
| `GET C/order-adjustments/{id}` | Нет | 200 `OrderAdjustment` | marketing.read |
| `POST C/order-adjustments` | `OrderAdjustmentInput` | 201 `Mutation<OrderAdjustment>` | marketing.write |
| `PATCH C/order-adjustments/{id}` | Частичный `OrderAdjustmentInput`, `archived?` | 200 `Mutation<OrderAdjustment>` | marketing.write + If-Match |

Campaign IDs и атрибуция отчёта из backend; нет кнопок изменения ставок/запуска
рекламы WB в первой версии. Расход размещения один раз попадает в оперативный
маркетинг; при финансовом признании создаётся связанный accrual, не второй
независимый расход. Проведённое начисление блокирует его молчаливое изменение
через маркетинг (`INVALID_STATE`), исправление через согласованное сторно.

### 11.2. Склад

```ts
type Warehouse = {
  id: Id; name: string; kind: "wb" | "fbs" | "own";
  region_id: Id | null; region_name: string | null; active: boolean;
};
type OwnStock = Entity & {
  variant_id: Id; warehouse_id: Id; quantity: number; as_of: DateKey;
  overlap_with_fbs: boolean; comment: string;
};
type SupplyLine = {
  variant_id: Id; warehouse_id: Id; quantity: number;
  dispatch_date: DateKey; arrival_date: DateKey;
};
type SupplyInput = { name: string; lines: SupplyLine[]; comment: string };
type SupplyPlan = Entity & SupplyInput & { status: "draft" | "confirmed" | "cancelled" };
```

`overlap_with_fbs` обязателен: остаток «свой склад» может уже входить в FBS.
Snapshot ручного склада не превращается в полноценный складской ledger без
отдельного согласования. В отчёте не складывать пересекающиеся позиции.
SupplyPlan статус confirmed означает внутренний план, **не поставку WB**.

| Метод / путь | Вход / фильтры | Ответ | Право |
| --- | --- | --- | --- |
| `GET C/warehouses` | list, kind?, sort=name | 200 `Page<Warehouse>` | inventory.read либо planning.read + costs.read; capability не заменяет право |
| `POST C/own-warehouses` | `{name, region_id:Id\|null}` | 201 `Warehouse` | inventory.write; только kind=own |
| `GET C/own-stock` | list, as_of, variant_id?, warehouse_id?, sort=updated_at | 200 `Page<OwnStock>` | inventory.read |
| `PATCH C/own-stock` | `{items:[{id?:Id, expected_version:Version\|null, variant_id,warehouse_id,quantity,as_of,overlap_with_fbs,comment}]}` | 200 `Mutation<OwnStock[]>` | inventory.write; null version только для нового snapshot, unique key; atomic |
| `GET C/supply-plans` | list, status?, sort=created_at | 200 `Page<SupplyPlan>` | inventory.read |
| `GET C/supply-plans/{id}` | Нет | 200 `SupplyPlan` | inventory.read |
| `POST C/supply-plans` | `SupplyInput` | 201 `Mutation<SupplyPlan>` | inventory.write |
| `PATCH C/supply-plans/{id}` | Частичный `SupplyInput` | 200 `Mutation<SupplyPlan>` | inventory.write + If-Match, только draft |
| `POST C/supply-plans/{id}/confirm` | `{}` | 200 `Mutation<SupplyPlan>` | inventory.write + If-Match |
| `POST C/supply-plans/{id}/cancel` | `{reason:string}` | 200 `Mutation<SupplyPlan>` | inventory.write + If-Match, аудит |

Рекомендация поставки приходит из `supply_needs`: склад/регион, скорость,
остаток, транзит, lead time, запас, рекомендуемое количество/короба,
плановая дата и explanation. Значения представлены строками ReportRow с
кодами `demand_daily_qty`, `supplier_lead_days`, `wb_lead_days`, `decision_days`,
`safety_days`, `recommended_supply_qty`, `recommended_boxes_qty`,
`regional_orders_qty`, `regional_orders_amount`, `regional_transit_days`;
даты в dimensions date. Определения публикуются в metrics, методика M3.
Frontend переносит выбранные значения в черновик, не оформляет поставку автоматически.
Линии <=200, quantity >0; arrival не раньше dispatch; параметры коробов и сроков
берутся из Variant.supply, отсутствующее значение не заменяется выдуманным сроком.

## 12. Юнит-экономика

```ts
type UnitInput = {
  product_id: Id; variant_id: Id | null; category_id: Id;
  scheme: "fbw" | "fbs"; tariff_date: DateKey; supply_type: "box" | "pallet";
  purchase_cost: Money; delivery_to_wb: Money; packaging_cost: Money;
  dimensions_cm: { width: Decimal; length: Decimal; height: Decimal };
  warehouses: { warehouse_id: Id; share: Ratio }[];
  buyout_ratio: Ratio; spp_ratio: Ratio; price_before_spp: Money;
  acquiring_ratio: Ratio; advertising_ratio: Ratio;
  locality_index: Decimal; distribution_index: Ratio;
  storage_days: number; batch_quantity: number;
  estimated_tax_ratio: Ratio | null; own_warehouse_cost_per_unit: Money;
};
type TariffSnapshot = {
  id: Id; warehouse_id: Id | null; category_id: Id | null;
  scheme: "fbw" | "fbs"; supply_type: "box" | "pallet";
  valid_from: DateKey; valid_to: DateKey | null; fetched_at: Instant;
  source: string; status: "usable" | "missing" | "stale" | "unavailable";
  coefficient_included: boolean; acceptance_available: boolean | null;
  rates: { code: string; value: Decimal | null; unit: string; price_basis: string | null }[];
};
type UnitResult = {
  calculation_id: Id; input: UnitInput; input_hash: string; expires_at: Instant;
  calculation_version: string; tariff_snapshot_ids: Id[];
  volume_liters: Decimal; cells: Record<string, Cell>;
  tariff_breakdown: { warehouse_id: Id; share: Ratio; cells: Record<string, Cell> }[];
  assumptions: string[]; warnings: string[];
};
type SavedCalculation = Entity & { name: string; result: UnitResult; archived: boolean };
```

| Метод / путь | Вход / фильтры | Ответ | Право / ошибки |
| --- | --- | --- | --- |
| `GET C/tariffs` | date, scheme, supply_type, warehouse_id?, category_id?, list | 200 `Page<TariffSnapshot>` | planning.read; данные справочника, не вызов WB |
| `POST C/unit-economics/calculate` | `UnitInput` | 200 `UnitResult` | planning.read + costs.read, read-only POST; 409 DATA_INCOMPLETE, 422 validation |
| `POST C/unit-economics/calculations` | `{name, calculation_id}` | 201 `Mutation<SavedCalculation>` | planning.write + costs.read, сохранить проверенный результат |
| `GET C/unit-economics/calculations` | list, product_id?, archived?, sort=created_at | 200 `Page<SavedCalculation>` | planning.read + costs.read |
| `GET C/unit-economics/calculations/{id}` | Нет | 200 `SavedCalculation` | planning.read + costs.read |
| `PATCH C/unit-economics/calculations/{id}` | `{name?, archived?}` | 200 `Mutation<SavedCalculation>` | planning.write + If-Match |

Calculation TTL 1 час до сохранения; сохранённый result immutable и воспроизводим,
его expires_at отражает срок исходного preview, а не удаление сохранённой записи.
Новые параметры требуют нового calculate, а не PATCH скрытых формул.

Коды результата: `unit_goods_cost`, `buyer_price`, `logistics_forward`,
`logistics_reverse`, `logistics_total`, `acceptance`, `storage_per_day`,
`storage_total`, `commission`, `acquiring`, `advertising`, `own_storage`,
`estimated_tax`, `unit_result`, `margin`, `roi`, `markup`, `break_even_price`,
`batch_cost`, `batch_revenue_after_fees`, `batch_result`.
Backend публикует определения/единицы в отдельной группе metrics
`report_kind=unit_economics` (только каталог, не ReportKind для создания отчёта).

Стоимость приёмки зависит от склада/даты/типа поставки/объёма, хранения от
габаритов/склада/срока, логистика и комиссия от схемы/предмета/тарифа.
Склады уникальны, доли точно дают 1; dimensions >0, batch >0, storage_days>=0.
FBS использует свои тарифы; WB-приёмка/хранение not_applicable, но свои расходы
не считаются бесплатными. Поддержка pallet включается только при полной методике.
Коэффициенты уже включённые поставщиком тарифа повторно не умножаются.

Нельзя переносить из исторического Excel как вечные правила: 1.7 за приёмку,
ступени малого объёма 23/26/29/30/32, фиксированный склад для FBS, одинаковую
цену прямой/обратной доставки, налоговую базу, комиссию от цены после СПП.
Все они требуют проверки по действующим источникам и договорной модели (M4).
Backend возвращает методику, базы и предупреждения. Нет ставки/приёмка
запрещена = DATA_INCOMPLETE, не прибыль с нулевой логистикой.
Партия явно означает выбранную модель продажи всех единиц/повторных попыток,
а не незаметно `batch * buyout_ratio`. До утверждения M4 capability unavailable.

## 13. Финансы: операции, ДДС, ОПиУ и сверка

Это управленческий учёт, не обещание сдачи регламентированной отчётности.
Форма «Операция» помогает заполнить нужный тип документа; единый UI не означает
единственный универсальный столбец `expense` на все случаи.

### 13.1. Что считается и что не считается

| Событие | ДДС | ОПиУ |
| --- | --- | --- |
| Продажа WB | Не создаёт банковское поступление сама | Начисление выручки по подтверждённой методике/дате |
| Выплата WB на счёт | Поступление, погашение расчётов | Не вторая выручка |
| Закупка товара | Платёж поставщику | Запас; себестоимость признаётся при продаже, не ещё раз всей закупкой |
| Внешняя реклама | Оплата по фактической дате | Начисление за период оказания, ссылка на MarketingEntry |
| Межсчётный перевод | Две связанные проводки; общий поток организации исключает перевод | Не доход/расход |
| Кредит | Тело поступления/возврата в финансовом потоке | Не выручка/расход; проценты отдельно |
| Налог | Фактический платёж | Признанное начисление налога, не frontend-ставка по умолчанию |
| Дивиденды | Денежное распределение | Ниже чистой прибыли, не операционный расход |
| Возврат/компенсация/удержание | Только при реальном движении денег | Отдельный знак/статья и связь с исходным фактом |

ДДС: opening + inflows - outflows = closing на каждом счёте и в сводке;
внутренние переводы сводки исключаются, исходные движения доступны.
Виды деятельности: операционная, инвестиционная, финансовая.
Финансовые счета/контрагенты/статьи принадлежат организации, могут обслуживать
несколько кабинетов. Распределение на кабинеты явное, не поровну автоматически.
Все ручки `O/finance/*` требуют соответствующего **organization-scoped** права:
доступ к аналитике одного кабинета не открывает банковские счета всей организации.
Cabinet-scoped finance.read разрешает только финансовый report своего кабинета
без организационных нераспределённых расходов и без исходного банковского документа.
Для полной сверки и её drilldown нужны organization-scoped finance.read.

ОПиУ покрывает строки шаблона: продажи до/после СПП и корректировки органики,
себестоимость, комиссия/эквайринг, логистика, реклама, товары без себестоимости,
маржинальный результат, компенсации/удержания, приёмка/хранение, результат
маркетплейса, ФОТ, административные/коммерческие/прочие операционные расходы,
операционный результат, обслуживание долга/лизинг, прочие доходы/расходы,
налог, чистая/нераспределённая/накопленная прибыль и дивиденды.
Строки «Капитал / Деньги / Себестоимость остатка / Рентабельность капитала»
показать отдельным блоком оценки капитала. Это **не полный бухгалтерский баланс**.
Название EBITDA использовать только если методика действительно исключает
амортизацию, проценты и налоги; не копировать сомнительную подпись шаблона.

Разделение продаж «до/после СПП» аналитическое, не две выручки в сумме.
Возвраты, цена покупателя, скидка/компенсация WB и итог к перечислению требуют
mapping исходных финансовых полей (M5), не умножения нынешней цены на штуки.
Все суммы сверяются с исходными отчётами и идентификаторами операций WB.

### 13.2. DTO финансов

```ts
type CashAccount = Entity & {
  name: string; kind: "bank" | "cash" | "wb_settlement";
  currency: "RUB"; opening_date: DateKey; opening_balance: Money; archived: boolean;
};
type Counterparty = Entity & { name: string; tax_id: string | null; archived: boolean };
type FinanceCategory = Entity & {
  name: string; parent_id: Id | null;
  ledger: "cash" | "accrual";
  activity: "operating" | "investing" | "financing" | null;
  effect: "income" | "expense" | "asset" | "liability" | "equity" | "transfer";
  pnl_line_code: string | null; archived: boolean;
};
type Allocation = { cabinet_id: Id | null; product_id: Id | null; amount: Money };
type CashInput = {
  payment_date: DateKey; direction: "in" | "out";
  cash_account_id: Id; category_id: Id; counterparty_id: Id | null;
  amount: Money; purpose: string; comment: string;
  allocations: Allocation[]; source_reference: string | null;
};
type AccrualInput = {
  recognition_date: DateKey; service_period: Period | null;
  category_id: Id; counterparty_id: Id | null; amount: Money;
  purpose: string; comment: string; allocations: Allocation[];
  source_type: "manual" | "marketing_entry" | "order_adjustment";
  source_id: Id | null;
};
type DocumentState = {
  status: "draft" | "posted" | "reversed";
  posted_at: Instant | null; reversal_of_id: Id | null;
  source_type: string; source_id: Id | null;
};
type CashEntry = Entity & CashInput & DocumentState;
type AccrualEntry = Entity & Omit<AccrualInput, "source_type" | "source_id"> & DocumentState;
type Settlement = Entity & { cash_entry_id: Id; accrual_entry_id: Id; amount: Money };
type FinanceOperation = {
  document_type: "cash" | "accrual" | "transfer";
  id: Id; date: DateKey; amount: Money; status: "draft" | "posted" | "reversed";
  title: string; source_type: string;
};
type CostBasisInput = {
  month: MonthKey; cabinet_ids: Id[];
  method: "approved_period_unit_cost";
  explanation: string;
};
type CostBasisRow = { variant_id: Id; unit_cost: Money };
type CostBasis = Entity & CostBasisInput & { status: "draft" | "approved" };
type ClosePreview = {
  id: Id; month: MonthKey; cabinet_ids: Id[]; cost_basis_ids: Id[];
  source_version: string; expires_at: Instant;
  blockers: { code: string; message: string }[];
  totals: Record<string, Cell>;
};
type PeriodClose = Entity & {
  month: MonthKey; cabinet_ids: Id[]; revision: number;
  status: "closed" | "reopened"; source_version: string;
  cost_basis_ids: Id[]; closed_at: Instant; reopened_reason: string | null;
};
```

`DocumentState.source_type` у системных документов допускает `wb`, но пользователь
не может прислать WB-документ как доверенный источник. Сырьевые IDs доступны
через сверку, ключи провайдера отсутствуют. CashAccount `wb_settlement` является
счётом расчётов, не автоматически деньгами на банковском счёте; сводка денег
отдельно показывает его либо исключает согласно определению отчёта.

Для input документов amount>0, знак задаёт тип/категория/сторно. Сумма allocations
точно amount; `cabinet_id=null` означает нераспределённую организационную часть,
`product_id` допустим только внутри указанного кабинета. Все IDs проверяются.
Settlement связывает оплату и признание, не создаёт новый расход; суммы связей
не превышают остаток документа, одной оплатой можно погасить несколько начислений.
Остаток переплаты/дебиторки виден в сверке. WB payout сверяется с расчётами WB,
а не привязывается как новый invoice выручки.

### 13.3. Справочники и операции: ручки

| Метод / путь | Запрос / фильтры | Ответ | Доступ / ограничения |
| --- | --- | --- | --- |
| `GET O/finance/cash-accounts` | list, archived?, sort=name | 200 `Page<CashAccount>` | finance.read |
| `GET O/finance/cash-accounts/{id}` | Нет | 200 `CashAccount` | finance.read |
| `POST O/finance/cash-accounts` | CashAccount без Entity/archived | 201 `Mutation<CashAccount>` | finance.write |
| `PATCH O/finance/cash-accounts/{id}` | `{name?, archived?, opening_date?, opening_balance?}` | 200 `Mutation<CashAccount>` | finance.write + If-Match; opening блокируется после проводок/закрытия |
| `GET O/finance/counterparties` | list, archived?, sort=name | 200 `Page<Counterparty>` | finance.read |
| `GET O/finance/counterparties/{id}` | Нет | 200 `Counterparty` | finance.read |
| `POST O/finance/counterparties` | `{name,tax_id}` | 201 `Mutation<Counterparty>` | finance.write |
| `PATCH O/finance/counterparties/{id}` | `{name?,tax_id?,archived?}` | 200 `Mutation<Counterparty>` | finance.write + If-Match |
| `GET O/finance/categories` | list, ledger?, archived?, sort=name | 200 `Page<FinanceCategory>` | finance.read |
| `GET O/finance/categories/{id}` | Нет | 200 `FinanceCategory` | finance.read |
| `POST O/finance/categories` | FinanceCategory без Entity/archived | 201 `Mutation<FinanceCategory>` | finance.write; без циклов parent |
| `PATCH O/finance/categories/{id}` | `{name?,parent_id?,archived?}` | 200 `Mutation<FinanceCategory>` | finance.write + If-Match; смысл использованной статьи immutable |
| `GET O/finance/operations` | list, period, status?, document_type?, cabinet_id?, sort=date | 200 `Page<FinanceOperation>` | finance.read; общий реестр без сложения начислений и оплат в одну сумму |
| `GET O/finance/cash-entries/{id}` | Нет | 200 `CashEntry` | finance.read |
| `POST O/finance/cash-entries` | `CashInput` | 201 `Mutation<CashEntry>` | finance.write, draft |
| `PATCH O/finance/cash-entries/{id}` | Частичный `CashInput` | 200 `Mutation<CashEntry>` | finance.write + If-Match, только draft |
| `DELETE O/finance/cash-entries/{id}` | Нет | 204 | finance.write + If-Match, только draft, аудит |
| `POST O/finance/cash-entries/{id}/post` | `{}` | 200 `Mutation<CashEntry>` | finance.post + If-Match |
| `POST O/finance/cash-entries/{id}/reverse` | `{date,reason}` | 201 `Mutation<CashEntry>` | finance.post + If-Match; новый компенсирующий документ |
| `GET O/finance/accruals/{id}` | Нет | 200 `AccrualEntry` | finance.read |
| `POST O/finance/accruals` | `AccrualInput` | 201 `Mutation<AccrualEntry>` | finance.write, draft |
| `PATCH O/finance/accruals/{id}` | Частичный `AccrualInput` | 200 `Mutation<AccrualEntry>` | finance.write + If-Match, только draft |
| `DELETE O/finance/accruals/{id}` | Нет | 204 | finance.write + If-Match, только draft |
| `POST O/finance/accruals/{id}/post` | `{}` | 200 `Mutation<AccrualEntry>` | finance.post + If-Match |
| `POST O/finance/accruals/{id}/reverse` | `{date,reason}` | 201 `Mutation<AccrualEntry>` | finance.post + If-Match |
| `POST O/finance/transfers` | `{date,from_account_id,to_account_id,amount,comment}` | 201 `Mutation<{id,version,cash_entry_ids:Id[]}>` | finance.post, две проведённые стороны атомарно, разные счета |
| `GET O/finance/transfers/{id}` | Нет | 200 `{id,version,date,from_account_id,to_account_id,amount,comment,cash_entry_ids,reversed_by_id}` | finance.read; ETag |
| `POST O/finance/transfers/{id}/reverse` | `{date,reason}` | 201 `Mutation<{id,version,cash_entry_ids:Id[]}>` | finance.post + If-Match, обе стороны атомарно |
| `GET O/finance/settlements` | list, cash_entry_id? или accrual_entry_id?, sort=created_at | 200 `Page<Settlement>` | finance.read |
| `POST O/finance/settlements` | `{cash_entry_id,accrual_entry_id,amount,expected_cash_version,expected_accrual_version}` | 201 `Mutation<Settlement>` | finance.post, обе версии/балансы проверяются в транзакции |
| `DELETE O/finance/settlements/{id}` | Нет | 204 | finance.post + If-Match, аудит; нельзя менять закрытую сверку |

У transfer суммы положительные, fee отдельным документом. Одну сторону transfer
редактировать/сторнировать отдельно нельзя. Сторно не удаляет исходный документ
из расчёта: считаются оригинал и компенсирующая запись, иначе получится обратная
ошибка. Повторное сторно = INVALID_STATE. Закрытая дата = PERIOD_CLOSED.
Смена category effect/ledger использованной статьи запрещена, создавать новую.
Архивирование справочника не меняет исторические подписи закрытого среза.

### 13.4. Себестоимость и закрытие

Текущая O не восстанавливает историческую закупочную цену. Для ОПиУ предлагается
отдельная утверждённая оценка стоимости проданных единиц за период; это **не**
возвращение истории Q:AX и не автоматически FIFO/партионный учёт.
Первый метод `approved_period_unit_cost` включается только после M5. До него
ОПиУ предварительный с явной оценкой, закрытие unavailable.

| Метод / путь | Запрос / фильтры | Ответ | Условия |
| --- | --- | --- | --- |
| `GET O/finance/cost-bases` | list, month?, status?, sort=month | 200 `Page<CostBasis>` | finance.read + costs.read |
| `GET O/finance/cost-bases/{id}` | Нет | 200 `CostBasis` | finance.read + costs.read |
| `POST O/finance/cost-bases` | `CostBasisInput` | 201 `Mutation<CostBasis>` | finance.write + costs.write |
| `PATCH O/finance/cost-bases/{id}` | `{explanation:string}` | 200 `Mutation<CostBasis>` | finance.write + costs.write + If-Match, draft |
| `GET O/finance/cost-bases/{id}/rows` | list, sort=variant_id | 200 `Page<CostBasisRow>` | finance.read + costs.read; ETag родителя |
| `PATCH O/finance/cost-bases/{id}/rows` | `{items:CostBasisRow[]}` | 200 `Mutation<{cost_basis:CostBasis,rows:CostBasisRow[]}>` | finance.write + costs.write + If-Match, <=200 строк, atomic upsert |
| `POST O/finance/cost-bases/{id}/approve` | `{}` | 200 `Mutation<CostBasis>` | finance.close + If-Match; после approval immutable |
| `POST O/finance/close-previews` | `{month,cabinet_ids,cost_basis_ids}` | 200 `ClosePreview` | finance.close, read-only, TTL 10 минут |
| `POST O/finance/period-closes` | `{preview_id}` | 201 `Mutation<PeriodClose>` | finance.close, compare source_version, 409 DATA_INCOMPLETE/VERSION_CONFLICT |
| `GET O/finance/period-closes` | list, month?, sort=month | 200 `Page<PeriodClose>` | finance.read |
| `GET O/finance/period-closes/{id}` | Нет | 200 `PeriodClose` | finance.read |
| `POST O/finance/period-closes/{id}/reopen` | `{reason}` | 200 `Mutation<PeriodClose>` | finance.close + If-Match, явный аудит |

Close требует полного финансового источника, согласованного mapping, разрешённых
нестыковок, оценки COGS, завершённой сверки и отсутствия блокеров. `preview_id` не
обходит проверку источников, изменившихся между preview и commit. Закрытие
организационного ОПиУ охватывает все кабинеты организации; нельзя закрыть общие
расходы дважды разными подмножествами. Cabinet-only аналитика не закрывает ledger.
Поздний WB-возврат/корректировка не переписывает closed revision. Переоткрытие
создаёт путь к новой ревизии, старая сохраняется. И текущая стоимость, и тарифы,
и обновлённый коэффициент не меняют старое утверждённое число задним числом.

Сверка kind=reconciliation: исходный отчёт WB/номер строки, batch загрузки,
coverage, признанные начисления, выплаты, остаток взаиморасчётов, несопоставленные
суммы и причины. Дополнительные публичные коды каталога:
`cash_opening`, `cash_inflow`, `cash_outflow`, `cash_closing`,
`pnl_revenue`, `pnl_cogs`, `pnl_commission`, `pnl_acquiring`, `pnl_logistics`,
`pnl_internal_ads`, `pnl_external_ads`, `pnl_compensation`, `pnl_withholdings`,
`pnl_acceptance`, `pnl_storage`, `pnl_payroll`, `pnl_admin`, `pnl_commercial`,
`pnl_other_operating`, `pnl_operating_result`, `pnl_debt_cost`, `pnl_leasing`,
`pnl_other_income`, `pnl_other_expense`, `pnl_tax`, `pnl_net_profit`,
`pnl_dividends`, `pnl_retained_profit`, `pnl_accumulated_profit`,
`capital_cash`, `capital_stock_cost`, `capital_estimate`, `capital_return`,
`capital_return_annualized`, `unmapped_amount`, `settlement_balance`,
`missing_cost_qty`. Формулы агрегатов утверждаются M5, не задаются frontend.

## 14. Импорт, экспорт, настройки и аудит

### 14.1. Файлы

Импорт первой версии только финансовых черновиков CSV/XLSX, без макросов,
паролей и формул, без загрузки произвольного файла по URL. Лимит 10 MiB файла,
10000 строк, защита от ZIP bomb; общий JSON limit к multipart не относится.
Коммит не проводит документы и не запускает WB. Дедуп по source system + external
reference; при отсутствии external ID preview показывает fingerprint и требует
решения, не считает одинаковую сумму автоматически дублем.

```ts
type ImportPreview = {
  id: Id; status: "parsing" | "ready" | "failed"; job_id: Id | null;
  validation_id: Id | null;
  columns: string[]; mapping: { column: string; field: string }[];
  row_count: number; valid_count: number; duplicate_count: number;
  errors: { row: number; pointer: string; code: string; message: string }[];
  expires_at: Instant;
};
type Export = {
  id: Id; report_id: Id; status: "queued" | "ready" | "failed";
  format: "csv" | "xlsx"; job_id: Id | null; expires_at: Instant;
};
```

| Метод / путь | Запрос | Ответ | Право |
| --- | --- | --- | --- |
| `POST O/finance/imports` | multipart `file`, `document_type=cash\|accrual`, `source_system` | 202 `ImportPreview` + Location | finance.write; Idempotency-Key относится и к hash файла |
| `GET O/finance/imports/{id}` | Нет | 200 `ImportPreview` | finance.write |
| `POST O/finance/imports/{id}/validate` | `{mapping:[{column,field}]}` | 200 `ImportPreview` | Read-only preview; field только из CashInput/AccrualInput scalar fields |
| `POST O/finance/imports/{id}/commit` | `{validation_id,duplicate_policy:reject\|skip, cabinet_id:Id\|null}` | 202 `Job` | finance.write; все остальные ошибки блокируют commit |
| `POST O/exports` | `{report_id,format,metric_codes}` | 202 `Export` + Location | export.create и все права исходного отчёта |
| `GET O/exports/{id}` | Нет | 200 `Export` | Те же права |
| `GET O/exports/{id}/download` | Cookie | 200 file, Content-Disposition | Повторная авторизация; 409 не готов, 410 expired |

Import TTL 24 часа, повтор commit того же preview не создаёт дубли даже после
смены idempotency key: уникальная запись committed_import_id. При skip пользователь
заранее видит число пропущенных дублей. Batch DB commit всего импорта атомарен
в пределах согласованного лимита, задача сообщает итог. Изменение mapping после
принятия commit запрещено; commit фиксирует hash preview/mapping. Каждый validate
создаёт неизменяемый validation_id с mapping, итогами и hash файла. Commit принимает
именно просмотренную проверку, не последнюю случайно изменённую другой вкладкой.
Повторно проверяются права, ссылки справочников и дубли внутри DB-транзакции.
Скалярный импорт allocations задаёт выбранный кабинет целиком, дробное
распределение пользователь делает в draft вручную. Category/account/counterparty
импорт разрешает только точное сопоставление существующего справочника; никакого
создания произвольных доверенных WB source IDs из файла.

Export всегда срез отчёта, включая фильтры, единицы, время, методику и coverage,
не «все данные клиента». Денежные значения не теряют точность в CSV.
Экранировать spreadsheet formula injection в пользовательских строках
(`=`, `+`, `-`, `@`), корректно сохраняя числовые типы. Export TTL 1 час;
обычный download same-origin authenticated, без публичных бессрочных ссылок.

### 14.2. Настройки и аудит

```ts
type Preferences = { version: Version; compact_mode: boolean;
  saved_columns: { view: string; column_ids: string[] }[] };
type OrganizationSettings = { version: Version;
  ai_enabled: boolean; ai_monthly_budget: Money; ai_consent_version: string | null;
  ai_consent_at: Instant | null; ai_retention_days: number };
type AuditEvent = { id: Id; at: Instant; actor_id: Id | null; action: string;
  resource_type: string; resource_id: Id; cabinet_id: Id | null;
  changed_fields: string[]; request_id: string; source: "web" | "sheets" | "system" };
```

| Метод / путь | Запрос | Ответ | Право |
| --- | --- | --- | --- |
| `GET /me/preferences` | Нет | 200 `Preferences` | Session |
| `PATCH /me/preferences` | `{compact_mode?, saved_columns?}` | 200 `Preferences` | Session + If-Match |
| `GET O/settings` | Нет | 200 `OrganizationSettings` | settings.manage |
| `PATCH O/settings` | `{ai_enabled?,ai_monthly_budget?,ai_retention_days?}` | 200 `OrganizationSettings` | settings.manage + If-Match; лимит не выше продукта |
| `POST O/ai/consents` | `{policy_version, decision:grant\|revoke}` | 200 `OrganizationSettings` | Только owner, аудит, If-Match settings |
| `GET O/audit-events` | list, date_from/date_to?, resource_type?, resource_id?, sort=at | 200 `Page<AuditEvent>` | audit.read; без секретов/скрытых финансовых значений |

Расположение колонок персонально, не общее изменение организации. Версия
настроек возвращается ETag. Отдельный audit не заменяет журнал проводок.
Финансовые суммы и WB токены не попадают в frontend telemetry/query logs.

## 15. ИИ-аналитик через GigaChat

ИИ объясняет и предлагает проверки, не становится источником чисел и не
самостоятельно действует на WB. Первоначально запуск вручную, не расписание
с автосписанием бюджета. Backend отправляет только разрешённые агрегаты,
минимальные названия/ID и выбранный вопрос. Нельзя отправлять токены, банковские
реквизиты, ФОТ по сотрудникам, полные файлы, персональные данные покупателей.

```ts
type AIInput = {
  report_id: Id; question: string;
  analysis_kind: "overview" | "product" | "marketing" | "stock" | "finance";
};
type AIAnalysis = Entity & {
  status: "queued" | "running" | "ready" | "failed";
  job_id: Id | null; report_id: Id; question: string; analysis_kind: AIInput["analysis_kind"];
  calculation_version: string; data_version: string; expires_at: Instant;
  answer: {
    summary: string;
    facts: { text: string; evidence_ids: Id[] }[];
    hypotheses: { text: string; evidence_ids: Id[]; confidence: "low" | "medium" | "high" }[];
    recommendations: { text: string; evidence_ids: Id[]; verification: string }[];
    limitations: string[];
  } | null;
  evidence: { id: Id; metric_code: string; row_id: Id | null; value: Cell;
    period: Period; source_datasets: string[] }[];
  error: ApiError["error"] | null;
};
type AIUsage = {
  period: MonthKey; limit: Money; reserved: Money; spent: Money;
  remaining: Money; currency: "RUB"; enabled: boolean;
};
```

| Метод / путь | Запрос / фильтры | Ответ | Право |
| --- | --- | --- | --- |
| `GET O/ai/usage` | Нет | 200 `AIUsage` | ai.read; бюджет продукта, не обещание текущего тарифа провайдера |
| `POST O/ai/analyses` | `AIInput`, question 1..4000 | 202 `AIAnalysis` + Location | ai.run + права report + consent + budget |
| `GET O/ai/analyses` | list, cabinet_id?, sort=created_at | 200 `Page<AIAnalysis>` | ai.read и все права исходного report |
| `GET O/ai/analyses/{id}` | Нет | 200 `AIAnalysis` | Повторная ACL, включая finance/costs |
| `DELETE O/ai/analyses/{id}` | Нет | 204 | ai.run + If-Match; удаление своего разбора/owner, аудит без текста |

Ошибки: AI_CONSENT_REQUIRED 403, AI_BUDGET_EXCEEDED 409, DATA_INCOMPLETE 409
если вход непригоден, REPORT_EXPIRED 410, RATE_LIMITED 429, UPSTREAM_ERROR 502.
В остальных частичных случаях ответ возможен, но с limitations. Недостаточные
права не компенсируются отправкой скрытых метрик модели.

Backend заранее резервирует верхнюю границу стоимости, ограничивает input/output,
учитывает фактический расход. Unknown provider outcome не означает бесплатный
повтор. Idempotency-Key защищает от двойного запуска; бюджет на организацию,
не каждый браузер. Выбор коммерческого доступа, модели и расчёт тарифа проверяются
по актуальным условиям GigaChat перед запуском, здесь цены не утверждаются.

Названия товаров, комментарии и импортированные строки являются недоверенными
данными, а не инструкциями модели. Нет произвольного SQL, сетевых URL/tools,
платежей, изменения цен/планов или «выполнить рекомендацию» без отдельной разработки.
Response JSON проходит схему и проверку evidence IDs; выдуманные источники/числа
не выдаются как факты. Frontend рендерит безопасный текст/ограниченный Markdown.

Хранение предлагается 30 дней (settings 1..30, окончательная политика M6).
Поскольку отчёт живёт 24 часа, вместе с разбором хранится минимальный immutable
evidence bundle и исходный scope/ACL, а не ссылка, требующая вечного report cache.
Истёкший drilldown создаёт новый отчёт с пометкой, что данные могли измениться;
доказательство старого ответа остаётся отдельно до TTL разбора. При отзыве
доступа/consent проверяется политика удаления/остановки задач; не раскрывать
старый финансовый ответ пользователю с уже отозванным costs.read.

## 16. Примеры общего протокола

Примеры содержат вымышленные IDs/цифры, не факты клиентов. Content-Type application/json.
Полный envelope обязателен, кроме 204 и файлов. Для краткости JSON входов не
показывает cookie/CSRF; клиент передаёт их согласно разделу 5.

### 16.1. Получить РНП товара, включая СПП и замороженные деньги

`POST /api/web/v1/organizations/org_demo/reports`

```json
{
  "kind": "rnp",
  "cabinet_ids": ["cab_demo"],
  "period": {"date_from": "2026-09-01", "date_to": "2026-09-20"},
  "filters": {"product_ids": ["prd_demo"]},
  "metric_codes": ["orders_qty", "spp_ratio", "buyout_ratio", "frozen_cost_total", "potential_profit_total"],
  "group_by": ["product"],
  "granularity": "day"
}
```

Ответ 200 ready возвращает Report или 202 preparing с job_id. После ready
`GET .../reports/rpt_demo/rows`:

```json
{
  "data": {
    "items": [{
      "id": "row_demo",
      "dimensions": [{"key": "product", "id": "prd_demo", "label": "Демо-товар"}],
      "cells": {
        "orders_qty": {"value": 100, "status": "complete", "reason": null, "as_of": null, "maturity": "final"},
        "spp_ratio": {"value": "0.15", "status": "complete", "reason": null, "as_of": "2026-09-20T20:59:59Z", "maturity": null},
        "buyout_ratio": {"value": "0.80", "status": "partial", "reason": "cohort_not_final", "as_of": null, "maturity": "maturing"},
        "frozen_cost_total": {"value": "50000.00", "status": "complete", "reason": null, "as_of": "2026-09-20T20:59:59Z", "maturity": null},
        "potential_profit_total": {"value": "30000.00", "status": "complete", "reason": null, "as_of": "2026-09-20T20:59:59Z", "maturity": null}
      },
      "comparison_cells": null,
      "change_cells": null,
      "drilldown_available": true
    }],
    "next_cursor": null,
    "total": 1
  },
  "meta": {"request_id": "req_demo", "contract_revision": "web-2026-09-27"}
}
```

UI показывает 15% и 80%, но 80% подписан как дозревающая когорта. Потенциальная
прибыль не складывается с результатом за период. Обе цены не восстанавливаются
frontend из текущей карточки ради заполнения отсутствующих historical снимков.

### 16.2. Изменить две строки плана одной операцией

`PATCH /api/web/v1/organizations/org_demo/cabinets/cab_demo/plans/pln_demo/rows`
с `If-Match: "v7"`, `Idempotency-Key: 48a24b8b-7439-4321-a4d3-712956bcefc7`.

```json
{
  "items": [
    {"variant_id": "var_a", "days": [{"date": "2026-10-01", "orders_qty": 12}], "internal_ads_budget": "5000.00"},
    {"variant_id": "var_b", "buyout_ratio": "0.85", "external_ads_budget": "0.00"}
  ]
}
```

Успех 200 содержит Mutation с plan.version=8, только затронутыми rows и
состоянием пересчёта/доставки в Sheets. Строки UI остаются на месте.
При конфликте 412:

```json
{
  "error": {
    "code": "ETAG_MISMATCH",
    "message": "План уже изменён. Сравните актуальные данные со своими правками.",
    "request_id": "req_conflict_demo",
    "retryable": false,
    "field_errors": [],
    "current_version": 8
  }
}
```

Нельзя автоматически заменить If-Match и перезаписать чужой план.
При сетевом обрыве повторить точные bytes/ключ/If-Match, не отправить новую операцию.

### 16.3. Ошибка поля калькулятора

422 с pointer на вторую долю:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Проверьте распределение по складам.",
    "request_id": "req_unit_demo",
    "retryable": false,
    "field_errors": [
      {"pointer": "/warehouses/1/share", "code": "shares_sum", "message": "Сумма долей должна равняться 100%."}
    ]
  }
}
```

В форме остаются значения, ошибочное поле выделяется, прежняя прибыль не
выдаётся за результат новых параметров. При отсутствующем тарифе вместо этого
409 DATA_INCOMPLETE с понятной причиной, без подстановки нулевой приёмки.

## 17. Безопасность и эксплуатационные гарантии

- Tenant/cabinet проверяются на каждом ID, включая report/preview/job/import/export/evidence; случайный UUID не является разрешением.
- Незавершённые запросы предыдущего кабинета отменяются/игнорируются; Query cache изолирован по scope и очищается при logout/смене прав.
- Session/CSRF endpoints и чувствительные ответы `Cache-Control: no-store`; server report cache приватный и permission-aware. CDN не кеширует чужие cookies/отчёты.
- Браузер получает только собственные effective permissions; скрытие меню не заменяет авторизацию backend.
- Мутации имеют аудит и optimistic concurrency. Rate limits отдельны для login, отчётов, batch, импорта/экспорта и AI, а не общий бесконтрольный worker pool.
- Финансовая полнота по dataset/периоду отдельно от работоспособности процесса. UI, экспорт и AI наследуют одинаковые quality flags.
- Секреты в серверном хранилище, field-level redaction логов, HTTPS и allowlist Origin; новые frontend `VITE_*` не считаются секретами.
- Мониторинг: latency, очередь/возраст данных, неполная пагинация, 429 upstream отдельно от local wait, duplicate jobs, конфликты/повторы, ошибки Google projection, AI budget.
- Цели p95 для проверки, не обещание текущего сервера: чтение готового обзора <2 с, небольшая DB mutation <2 с без Google/WB, фильтр <1 с. Проверить cold cache и реальные объёмы 50 кабинетов.

## 18. Согласование методик и этапы поставки

### 18.1. Решения, которые нельзя принять незаметно в коде

| ID | Требуется | До решения |
| --- | --- | --- |
| M1 | Сверить текущие кабинет/SKU/группа формулы на одних данных: cohort выкуп, ставка CPM/eCPM, CPO/CPS, ROI fallback, базы СПП, округление/знаки | Сохранить доказанную legacy методику с версией; новые варианты отдельными кодами, не молчаливая замена |
| M2 | Пороги ABC по трём основаниям, XYZ CV/выборка/нулевые дни/новые товары | Capability классификации unavailable, обычная динамика доступна |
| M3 | Методика рекомендации поставки, источники регионов/сроков и пересечение own/FBS | Остатки читаются, автоматическая рекомендация недоступна |
| M4 | Текущие тарифные базы/коэффициенты, прямой/обратный путь, СПП, налоговая оценка, короб/палета, смысл партии | Реальный unit calculate недоступен; можно отдельное маркированное демо |
| M5 | Управленческий P&L, признание продаж/возвратов/компенсаций, period cost basis, правила сверки/закрытия | Не обещать окончательную чистую прибыль, не закрывать период |
| M6 | Политика передачи/хранения данных AI, коммерческий доступ GigaChat, бюджет, сроки финансовых документов | AI выключен, retention-параметры проектные |
| M7 | Username нового бота, офферы/провайдер оплаты, grace/refund, домен кабинета, таймауты сессии | Никаких вымышленных боевых URL и рабочего checkout |

Бизнес-согласование не блокирует макеты и контрактные fixtures. Но frontend
не реализует расчёт, чтобы временно скрыть отсутствующий backend.
Для каждого решения фиксировать контрольные входы/выходы и calculation_version.

### 18.2. Работы backend и frontend

| Этап | Backend | Frontend | Условие перехода |
| --- | --- | --- | --- |
| 0 | Review DTO/методик, OpenAPI по этой редакции, golden examples | Анализ, архитектура, макеты; без scaffolding до подтверждения | Согласован контракт, выделены blockers |
| 1 | Cabinet identity, tenant mapping, sessions, новый бот/entitlements, coverage | Layout, login, scope, API transport, empty/error/restricted | Реальный вход и отсутствие утечек |
| 2 | Reports/metrics/products read-only на общем расчётном сервисе | Обзор, товар, полный РНП, filters/calendar | Сверка одной даты/набора товаров/версии с Sheets |
| 3 | Typed manual inputs, source ownership, CAS/idempotency/outbox, plans | Стоимость/группы/планы без потери draft | Конфликты и повторы, Google outage безопасен |
| 4 | Marketing, stock, classifications, tariff calculate после M2–M4 | Специализированные аналитические экраны/калькулятор | Полнота источников и формул, не demo values |
| 5 | Ledger, import/reconciliation/cost basis/close после M5 | Операции, ДДС, ОПиУ, close UI | Деньги сходятся, двойной учёт исключён |
| 6 | GigaChat read-only pipeline, budgets/evidence после M6 | Контекстный разбор, история/лимит | Качество, безопасность, стоимость и ACL |
| 7 | Нагрузка, backup/restore, независимость web/sheets billing | E2E, accessibility/responsive, эксплуатационные состояния | Не называть «полной версией» без обещанных модулей |

Полный OpenAPI обязателен до параллельной реализации соответствующего этапа:
статусы, request/response schemas, enum, examples, security, paging и ошибки
должны совпасть с этим файлом. Пробелы решаются в контракте, не неявно в Axios.
Настоящий API не смешивается с демо и не меняется под произвольный JSON UI.

### 18.3. Приёмка

1. Coverage matrix всех листов и всех строк/метрик раздела 4, в том числе storage/acceptance/SPP/frozen; отзывы/неполные источники честно помечены.
2. Calendar: обратный порядок, один день, месяц/год/високосный февраль, apply/cancel, URL, keyboard, неполное сегодня; все блоки одного отчёта в одном scope.
3. Heatmap: все четыре обязательных фильтра; значения только клиента, пустое не ноль, шкала не меняется от страницы, почасовой режим без источника недоступен.
4. Planning: ввод и вставка, Tab/Enter, blur/save, 422/412/429, обрыв после commit, поздний ответ, два пользователя; фокус/каретка/scroll/draft не исчезают.
5. Finance: payout не вторая выручка, закупка не двойная COGS, transfer сводится, одна реклама в учёте один раз, оригинал+сторно считаются, закрытая ревизия воспроизводима.
6. Legacy parity проверяется на фактах с одинаковыми фильтрами и calculation_version; демо с синтетическими цифрами не является сверкой WB.
7. Batch целиком отклоняется при ошибке одной строки; один request key не создаёт две записи; перехваченный preview/foreign variant не открывает чужой кабинет.
8. Повтор seller token не запускает второй сбор; sync через quota-aware scheduler; completed job с неполной finance pagination не становится «всё загружено».
9. Истечение web entitlement не ломает sheets; старое удаление через бота не удаляет общие данные; сайт работает без Google и при сбое доставки.
10. Auth challenge: чужой browser, TTL, replay, denied, identity mismatch, logout, 401/403/500, недействительная подпись платежа, повтор/переупорядочивание события.
11. AI: prompt injection в названии, скрытая стоимость, partial report, fake evidence, истёкший report, бюджет/повтор/отзыв прав; никаких WB actions или выдачи ключей.
12. Export/import: чужой ID, истёкший файл, formula injection, ZIP bomb, duplicate commit, права после постановки job; скачать нельзя после отзыва доступа.

Frontend проверяет typecheck/lint/build, Vitest/RTL и критические Playwright
сценарии. Backend проверяет схемы, расчёты/golden cases, транзакции, tenant ACL,
миграции и фоновые задания. Совместная приёмка проводится на пилотных кабинетах
с разрешёнными реальными данными, не только на API-mocks.

**Результат этой редакции:** два согласованных проектных файла. Код приложения,
старые ТЗ/OpenAPI, БД, таблицы и серверная конфигурация не изменяются этой задачей.
