# Отдельный процесс бота сайта

Шаблон `primeseller-web-client-bot.service` подготовлен, но не установлен/не запущен.
Перед выкладкой подтвердить сервер, проверить его hostname чтением. По текущей
топологии боты находятся на `193.109.69.88`, но это не поручение запускать процесс сейчас.

- Новый Unix-user `pswebbot`, свой venv и `/opt/primeseller-web-bot/releases/<version>` + `current`.
- Конфигурация `/etc/primeseller-web-bot/web-client-bot.env`, root:pswebbot 0640, каталог 0750.
- Не копировать `.env` существующих ботов. Собрать конфигурацию по `web_bot/.env.example`.
- Сначала заполнить токен нового бота и expected username, оставить backend disabled.
- Не использовать общий tunnel/DB credentials старого бота. Новый бот не подключается к PostgreSQL.
- Для private API позже настроить отдельный ограниченный HTTP-туннель либо TLS/mTLS и отдельный service key.
- Никаких алиасов `wb-client-bot`/`wb-admin-bot`; не рестартовать старые units.
- Один polling-процесс на токен; проверить отсутствие другого запуска. Не удалять чужой webhook.
- Rollback: остановить только новый unit; таблицы/платежи старого бота/пилотный web API не менять.

Логи не должны содержать Telegram update/body, WB-key, Telegram token, service key,
challenge_token, платёжную ссылку или полное exception traceback с URL Telegram API.
Отдельный платёжный callback и production challenge/backend должны пройти тесты до
включения функций, а не быть случайно направлены на API таблиц.
