# WB Statistic RNP: backend

Рабочая версия проекта находится в `WbStatisticRnp`. Следующий запуск рассчитан
на новую пустую PostgreSQL-базу. Старые серверы и конфигурации не используются.

## Поддерживаемые листы

1. РНП по кабинету
2. РНП по SKU
3. РНП по склейке
4. Внешняя реклама и самовыкупы
5. Мои товары
6. Дата
7. Планирование
8. План/Факт

Служебные листы: `__service_config`, `_Технический`.
Налог в этой версии не учитывается.

## Сценарий клиента

1. Бесплатный бот: «Добавить кабинет», название, API-ключ WB.
2. Backend проверяет продавца через WB seller-info, сохраняет его `sid`.
3. Копирует настроенный шаблон; название файла содержит название кабинета.
4. Создаёт отдельные ключ, таблицу, прогресс и фоновые задания кабинета.
5. Ссылка становится доступна через 8 часов после времени сообщения с первым
   принятым ключом. Готовность воронки не является условием выдачи ссылки.
6. Бот опрашивает сохранённые уведомления раз в минуту. Перезапуск не теряет
   таймер; недоступность сервера или Telegram может задержать доставку.
7. В «Мои кабинеты» клиент открывает конкретную таблицу или заменяет её ключ.
   Ключ другого WB-продавца отклоняется до изменения сохранённых данных.
8. Повторное добавление того же продавца тем же владельцем возвращает существующий
   кабинет: без новой таблицы, смены ключа и сброса таймера.
9. Удаление аккаунта удаляет ВСЕ его кабинеты, их таблицы и уведомления.

Таблица доступна для редактирования всем, у кого есть ссылка. Её нельзя публиковать.
Инструкция клиенту: «Ручные данные» → «Установить автообновление».

## Структура данных и обновления

`user_sheets.id` является ID кабинета, `telegram_id` является ID владельца.
У кабинета отдельный `client_account`, связанный через `user_sheets.client_id`.
Ключи, прогресс и задания связаны с этим клиентом, а метрики с `spreadsheet_id`.
Telegram-профиль владельца в боте не используется для хранения единственной ссылки.

При создании кабинета backend в той же транзакции записывает
`cabinet_notification`. Бот отправляет ссылку из этой записи, даже если ответ
создания не дошёл до клиента. Смена ключа не меняет `link_available_at`.
Доставка уведомлений допускает повтор после сбоя между отправкой Telegram и
фиксацией транзакции; строгая exactly-once доставка через Telegram не гарантируется.

Фоновый координатор проверяет задачи раз в минуту, сохраняя курсоры и сроки
следующих попыток в БД. Воронка собирается по два соседних дня с интервалом
30 минут для обычного Basic. Актуальная таблица лимитов: [wb_api_limits.txt](../wb_api_limits.txt).
Каждая HTTP-попытка резервирует квоту продавца и метода в `wb_request_budget`
до отправки. Замена ключа и перезапуск не сбрасывают квоты. Успешные страницы
незавершённых загрузок хранятся в `wb_request_page` и не запрашиваются повторно.
Потоки API выполняются параллельно; квота одного метода не блокирует другой.
Первичная загрузка имеет фиксированный период и не прерывается ночной задачей.
Незавершённые ночные потоки продолжаются со своими курсорами; пересборка из БД
не запускает отдельную загрузку воронки и выполняется отдельно от сбора данных.
Полная готовность всех потоков за 8 часов не гарантируется лимитами WB.
Проверка нового ключа того же продавца через `seller-info` может ждать до суток.
Для существующей БД обязательна миграция `20260911_02` перед запуском backend.
Ночная загрузка и пересборка назначаются пакетами по ID кабинета.
Время задаётся `SCHEDULER_*` и `NIGHTLY_*`, а не остатком Telegram ID.

## Current product costs

Enter current unit costs directly in `Мои товары!O4:O`, without dates.
The same current cost applies to every report day, including past periods.
Article costs are the arithmetic mean across all sizes (including inactive
sizes): zero is a valid cost; blank cells are excluded from the average.
If all sizes are blank, the cost remains unspecified. Editing or clearing O
refreshes RNP, Planning and Plan/Fact from stored data, without refetching WB.

History columns Q:AX and the `/save-cost-history` endpoint are no longer used.
The legacy database table and migrations are retained, but not read or written.

Before using the new template, upload `google_apps_script/manual_storage_sync.gs`
and run `prepareMyProductsCurrentCosts` once in Apps Script. It freezes existing
O formulas as values before deleting recognized Q:AX history columns, preserving
helper columns to their right. Do not manually delete history before this step.
The function is safe to run again after conversion. A customized or expanded
history layout must be reviewed separately. Clear example costs in the template
if needed, and install workbook triggers using the sheet menu.

## Настройка нового сервера

Используйте новые `.env` из `.env.example`, не старые секреты.
Установите зависимости отдельно для backend и бота.

- `REDUCED_SERVICE_MODE=true`, `REDUCED_SELECTOR_POLLING_ENABLED=true`.
- В боте `BOT_MODE=free_rnp`; оплата и подписка не нужны.
- У бота и backend одна БД и одинаковый `FERNET_KEY`.
- `BACKEND_API_KEY` бота соответствует `API_KEY` backend.
- `CLIENT_STARTER_SPREADSHEET_ID`: подтверждённый актуальный шаблон.
- `DRIVE_FOLDER_ID`: подтверждённая папка для клиентских копий.
- Настройте выбранный способ Google-авторизации по `config.py`.
- `SHEETS_API_BASE_URL`: доступный таблицам HTTPS-адрес backend.
- Тестовый клиент отключён; старые тестовые ключи на сервер не переносить.

Для ПУСТОЙ базы из каталога `sheetsStatistic`:

```bash
python -m scripts.init_empty_database
```

Скрипт отказывается работать с непустой базой, создаёт актуальные backend-таблицы
и отмечает применённую схему Alembic. Затем из каталога `telegramBot` создайте
таблицы бота до запуска сервисов:

```bash
python -c "import asyncio; from database.engine import create_tables; asyncio.run(create_tables())"
```

Для последующих обновлений применяйте готовые миграции через `alembic upgrade head`.
Не запускайте `alembic revision --autogenerate` как шаг деплоя.
Старые подключения автоматически не переносятся в кабинеты; для старой БД нужен
отдельный согласованный перенос. Локальная старая БД не удаляется.

После настройки запускайте `python main.py` в каталогах backend и бота.
Backend должен работать постоянно для продолжения загрузки. Запускайте один
процесс backend с планировщиком (не несколько uvicorn workers): отмена фоновых
задач при смене ключа выполняется в этом процессе.

## API кабинетов

Все перечисленные методы требуют межсервисный `X-API-Key`.

- `POST /api/v1/sheets/create`: `user_id`, `cabinet_name`, зашифрованный ключ,
  `key_received_at`; при замене также `cabinet_id`.
- `GET /api/v1/sheets/cabinets/{telegram_id}`: список кабинетов владельца.
- `GET /api/v1/sheets/status/{telegram_id}?cabinet_id=...`: состояние и доступная ссылка.
- `GET /api/v1/sheets/operator-status/{telegram_id}?cabinet_id=...`: диагностика.
- `POST /api/v1/sheets/trigger-update`: `user_id` и `cabinet_id`.
- `POST /api/v1/sheets/delete-account`: удаление всех кабинетов владельца.

Без выбора кабинета старые одиночные методы работают только при одном подключении;
при нескольких возвращают 409 вместо выбора случайной таблицы.
Apps Script использует отдельный ключ, ограниченный конкретной таблицей.

## Финансовые Снимки

При подключении и ночном сборе запрашиваем только `weekly` за семь завершённых
дней до вчера по Москве, независимо от начала таблицы и дня недели. На базовом
токене принимаем одну страницу без продолжения; `possibly_incomplete` в состоянии
потока отмечает, что полнота непустого ответа не проверялась пагинацией.
Полученные строки обновляются по идентификатору `rrdId`, отсутствующие в ответе
не удаляются. Пустой успешный ответ завершает текущий сбор без очистки БД.
Ошибки и ожидание квоты не считаются успешной загрузкой. Общая пауза 12 часов
сохраняется, даже если ночное обновление наступило раньше её окончания.
Изменения вне семидневного окна и строки за пределами первой страницы не
догружаются. Это согласованное ограничение базового токена, не полная сверка.

## Проверки

Основной набор: `python -m pytest sheetsStatistic/tests -q` из корня с
`PYTHONPATH=sheetsStatistic`. Финансовые DB-тесты используют изолированную SQLite;
проверки очереди и квот требуют отдельной тестовой PostgreSQL.

Сценарии компонентов запускайте отдельно (у backend и бота разные модули config):
`tests/test_cabinet_flow.py` с `PYTHONPATH=sheetsStatistic`,
`tests/test_scheduler_budget.py` и `tests/test_seller_identity.py` с тем же путём,
`tests/test_bot_cabinets.py` с `PYTHONPATH=telegramBot`.
Команда: `python -m unittest discover -s tests -p <имя_файла> -v`.
Для DB-сценариев нужен `CABINET_TEST_DB_URL` отдельной локальной тестовой PostgreSQL.
Тесты создают и удаляют только свои случайные схемы; WB, Drive и Telegram заменены
заглушками. Реальную Google/WB-интеграцию необходимо проверить перед запуском.
