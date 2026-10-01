# Отдельный Web API: эксплуатация

Подтверждённый сервер: `77.91.115.226`, hostname `31562.example.ru`.
Существующий `wb-sheets-worker` не перезапускается, его файлы/окружение/DB-роль не меняются.
Боты, доменные записи и таблицы также не меняются.

| Объект | Значение |
| --- | --- |
| Unix user / systemd unit | `primeseller-web` / `primeseller-web-api` |
| Listener | Только `127.0.0.1:8011`, один worker процесса |
| Публичный prefix | `https://api.primeseller.ru/api/web/v1/` |
| Код | `/opt/primeseller-web/releases/<release>/`, symlink `current` |
| Python venv | `/opt/primeseller-web/venv` |
| Конфигурация | `/etc/primeseller-web/web-api.env`, `grants.json`, root:primeseller-web 0640 |
| DB role | `primeseller_web_readonly`, максимум 4 подключения, только SELECT разрешённых источников |
| Новые бизнес-таблицы/миграции | Отсутствуют, никаких INSERT/UPDATE/DELETE |
| Доступ пилота | Один отзываемый бессрочный ключ, только BrandMart (`cab_2`), SHA-256 в grants.json |
| Резерв первоначальных ключей | `/root/primeseller-web-pilot-access.json`, 0600, не Git |

`provision.py` предназначен **только для первого проверенного развёртывания**.
Проверяет hostname, точный набор кабинетов/владельцев, отсутствие прежней установки;
останавливается при несовпадении. Создаёт Unix-user, DB-role/GRANT и файлы секретов.
Никаких изменений строк бизнес-таблиц. Не повторять на новом составе кабинетов без ревью.
Не выводить Environment, DSN или содержимое grants/access файлов в логи.

Порядок первого запуска:

Состав разрешённых столбцов зафиксирован в `readonly_privileges.sql`: даже в разрешённых
таблицах не открывается SELECT произвольных колонок. Ключ WB, raw финансовые записи,
пользовательские секреты не доступны этому процессу. Изоляция строк разных владельцев
реализована в repository и проверяется тестами; это не PostgreSQL RLS.

1. Запустить тесты web_api и полный suite из рабочей папки `sheetsStatistic`; compileall.
2. Зафиксировать PID worker, hash `main.py` и `wb-sheets-api.conf`; проверить здоровье старого API.
3. Собрать allowlist-архив только `web_api/*.py`, requirements и `deployment/web-api`, без кешей/секретов.
4. Распаковать в новый release, создать отдельный venv, установить зависимости, запустить `provision.py` от root.
5. Установить service unit, symlink current, включить только `primeseller-web-api`.
6. До публичного открытия выполнить localhost smoke: auth, только разрешённый кабинет BrandMart,
   каталог, facets, sync-status, отчёт/summary/rows/series, отказ чужому scope, привилегии роли.
7. Установить nginx snippet `primeseller-web-api.conf`, выполнить `activate_route.py`.
   Он резервирует конфиг домена, добавляет один include, выполняет nginx -t/reload; при ошибке откатывает.
8. Проверить HTTPS/CORS из браузера и старый Sheets API; убедиться, что PID/hash worker не изменились.

Проверки:

```sh
systemctl is-active primeseller-web-api wb-sheets-worker nginx
curl --fail https://api.primeseller.ru/api/web/v1/health
curl --fail https://api.primeseller.ru/sheets-api/health
journalctl -u primeseller-web-api --since '10 minutes ago' --no-pager
```

Отзыв доступа: убрать соответствующий hash из `grants.json` атомарной заменой файла,
сохранить root:primeseller-web 0640; он перечитывается при каждом запросе.
Ротация: новый криптографически случайный ключ, новый SHA-256, явные owner/cabinet_ids/expiry,
новая защищённая передача только нужному владельцу. Старый plaintext файл не является реестром действующих ключей.
Не расширять scope автоматически при появлении нового кабинета.

`expires_at` обязателен: явный `null` отключает только проверку срока. Пропущенное поле или
дата без часового пояса считаются ошибкой конфигурации. Production-сессии это не меняет.
`restrict_brandmart.py` выполняет разовую ротацию прежних двух ключей в один новый,
проверяет cabinet/owner чтением БД, атомарно заменяет grants.json и файл выдачи.
Старые ключи после замены получают 401; папка резервной копии root-only содержит уже отозванные доступы.
Не восстанавливать прежний grants.json при откате кода: это повторно включит отозванные ключи.
Версия кода до поддержки null не совместима с текущим бессрочным допуском.
После ротации 01.10.2026 проверены: BrandMart-only список/отчёт и SQL-сверка,
отказ всем пяти прочим кабинетам, 401 для обоих старых ключей, GET/POST из Chrome.
28 web-тестов и 245 backend-тестов прошли (3 backend-теста пропущены).
Worker таблиц остался с тем же PID, его health возвращает 200.

Откат первого запуска: восстановить `/etc/nginx/sites-available/primeseller-api` из
`/root/primeseller-api-before-web-<timestamp>.conf`, проверить `nginx -t`, reload nginx,
затем `systemctl disable --now primeseller-web-api`. Не откатывать актуальные несвязанные изменения nginx.
Worker не трогать, роль можно оставить без процесса до отдельного отзыва; бизнес-данные отката не требуют.
Следующее обновление: новая release-директория, проверка, переключение current и рестарт только web API.
Снимки отчётов при рестарте исчезают, UI должен обработать 410.

Read-only smoke на сервере: `/opt/primeseller-web/venv/bin/python /opt/primeseller-web/current/deployment/web-api/smoke.py`.
Для публичного пути передать аргумент `https://api.primeseller.ru/api/web/v1`.
Повторять с учётом rate limits, не запускать циклически: smoke создаёт read-only снимки отчётов.
Локальная браузерная проверка использует уже установленный Playwright из `website-demo`:

```powershell
$env:PLAYWRIGHT_CHANNEL='chrome'
node deployment/web-api/browser-smoke.cjs C:/Users/spehl/WBStatistic-Access/web-api-pilot-access.json
```

Проверено 01.10.2026: 245 backend-тестов прошли, 3 пропущены; web-тесты прошли.
На localhost и HTTPS для всех 6 кабинетов прошли catalog/facets/report/rows/series,
суммы и количество заказов за 30.09.2026 сверены с прямым SELECT.
Проверены отсутствие DML/доступа к WB-ключу и изоляция обоих владельцев.
Браузерный GET/POST с произвольного local-origin прошёл в Chrome; без ключа 401.
Worker сохранил PID `168802`, его `main.py` и `wb-sheets-api.conf` не изменены,
`https://api.primeseller.ru/sheets-api/health` возвращает 200.
Интерактивные Google Sheets сценарии в рамках этой выкладки не перепроверялись;
код/триггеры/содержимое таблиц не менялись. Нагрузочный тест и полное покрытие
production-контракта этой проверкой не заявляются.

Перенос: отдельный код/venv/unit/env/nginx-prefix; назначить новой машине минимальную read-only роль,
защищённое соединение к БД и новые секреты. `repository.py` является адаптером старой схемы,
а не импортом бизнес-сервиса Sheets. Не открывать PostgreSQL всему интернету.
Текущий процесс не обладает правами на хранение новых веб-данных: это будущий отдельный миграционный этап.
