# Отдельный процесс бота сайта

Развёрнут 01.10.2026 на `193.109.69.88`, hostname `vm-v3-nano`.
Бот: [@prime_seller_web_bot](https://t.me/prime_seller_web_bot), bot_id `8962263609`.
Unit `primeseller-web-client-bot.service` включён в автозагрузку и запущен.
Release: `/opt/primeseller-web-bot/releases/20261001-website-bot-01`.

**Это запуск меню/инструкций/поддержки, не готовых оплаты и входа.**
`WEB_BOT_BACKEND_ENABLED=false`, private URL/key пусты. Кнопка сайта ведёт на
согласованную заглушку `https://cabinet.primeseller.invalid`. Бот не имеет доступа
к БД/WB/Google, не обращается к старому worker API, не подключает кабинеты.
Приватный контракт: [WEBSITE_BOT_API.md](../../docs/WEBSITE_BOT_API.md).

## Изоляция

- Новый Unix-user `pswebbot`, свой venv и `/opt/primeseller-web-bot/releases/<version>` + `current`.
- Конфигурация `/etc/primeseller-web-bot/web-client-bot.env`, root:pswebbot 0640, каталог 0750.
- Не копировать `.env` существующих ботов. Собрать конфигурацию по `web_bot/.env.example`.
- Сначала заполнить токен нового бота и expected username, оставить backend disabled.
- Не использовать общий tunnel/DB credentials старого бота. Новый бот не подключается к PostgreSQL.
- Для private API позже настроить отдельный ограниченный HTTP-туннель либо TLS/mTLS и отдельный service key.
- Никаких алиасов `wb-client-bot`/`wb-admin-bot`; не рестартовать старые units.
- Один polling-процесс на токен; проверить отсутствие другого запуска. Не удалять чужой webhook.
- Rollback: остановить только новый unit; таблицы/платежи старого бота/пилотный web API не менять.
- Release, venv и unit принадлежат root; бот не может менять код или конфигурацию.
- Для процесса скрыт `/opt/wbstatistic`, файловая система read-only, домашние каталоги недоступны.
- Лимиты: CPU 25% одного ядра, MemoryHigh 192 MiB, MemoryMax 256 MiB, TasksMax 32.
- Входящих портов нет: исходящий HTTPS long polling к Telegram. DNS/nginx не требуются.

Логи не должны содержать Telegram update/body, WB-key, Telegram token, service key,
challenge_token, платёжную ссылку или полное exception traceback с URL Telegram API.
Отдельный платёжный callback и production challenge/backend должны пройти тесты до
включения функций, а не быть случайно направлены на API таблиц.

## Проверка и обслуживание

Команды выполняются на подтверждённом сервере под root. Не выводить env в терминал.

```sh
systemctl status primeseller-web-client-bot --no-pager
journalctl -u primeseller-web-client-bot -n 50 --no-pager
/opt/primeseller-web-bot/venv/bin/python /opt/primeseller-web-bot/current/deployment/web-bot/verify.py
```

При выкладке сверены отдельная identity через getMe, отсутствие webhook и команды
start/help/support/cancel. Сверены хеши кода/config/units и PID старых ботов/туннеля:
без изменений. Новый пользователь не читает старые env; wbclient/wbadmin/nobody
не читают новый env. Тесты меню используют mock Telegram; живой диалог проверяется
командой `/start` с пользовательского аккаунта, а не вторым getUpdates-процессом.

`verify.py` предназначен для первичной приёмки: он сравнивает со снимком
`/opt/primeseller-web-bot/legacy-baseline.json`. Плановый рестарт старых сервисов
позднее изменит PID и закономерно провалит эту проверку. Это не постоянный healthcheck.
После старта нужно дождаться регистрации команд: CPU ограничен, active сам по себе
ещё не означает завершение инициализации. Проверка не отправляет сообщения клиентам.

Секретный исходный файл владельца: `C:\Users\spehl\WBStatistic-Access\web-client-bot.env`.
В production username зафиксирован в `WEB_BOT_EXPECTED_USERNAME=prime_seller_web_bot`.
Локальная правка env не меняет сервер автоматически. Для смены токена/URL отдельно
проверить конфигурацию и перезапустить **только** `primeseller-web-client-bot`.

## Повторяемая установка

- `prepare-config.py --source <new-bot.env> --output <new-production.env>` проверяет
  токен read-only методами Telegram, фиксирует username и создаёт НОВЫЙ env с mode 0600.
  Исходный файл не меняется, существующий output не перезаписывается; polling не запускается.
- Запускать подготовку в защищённом каталоге. На Windows дополнительно ограничить ACL,
  поскольку Unix mode 0600 не заменяет NTFS-права. Не загружать env вместе с кодом в архив.
- `install.py --incoming-config <new-production.env>` применялся ОДИН раз на
  `vm-v3-nano`; проверяет отличие токена от обоих старых ботов, создаёт своего пользователя,
  конфиг, current и unit. Старые units не рестартует, новый процесс не запускает.
- Installer намеренно привязан к этому hostname и не перезаписывает существующую
  установку. После частичного сбоя сначала осмотреть состояние, не повторять вслепую.
- Рабочие Python-пакеты Linux/Python 3.12 зафиксированы в `requirements.lock.txt`.
  Устанавливать их исключительно в новый venv; не делать pip install в окружении старых ботов.

## Перенос на другой сервер

Переносится только приложение, не весь репозиторий и не `/opt/wbstatistic`:

1. Подтвердить новый адрес/hostname. Подготовить пользователя `pswebbot` без shell/home,
   каталоги `/opt/primeseller-web-bot/releases/<version>` и `/etc/primeseller-web-bot`.
2. Перенести `web_bot` (без env/cache) и `deployment/web-bot` в release; root владеет кодом.
   Создать current symlink и новый venv. Не копировать готовый venv между ОС/хостами.
3. Установить `pip install -r deployment/web-bot/requirements.lock.txt` в новом venv,
   выполнить `pip check`. При другой версии Python/ОС сначала проверить совместимость.
4. Передать только собственный env по SSH в защищённый каталог: parent root:pswebbot 0750,
   файл root:pswebbot 0640. Токены старых ботов, БД и пилотного API не переносить.
5. Установить свой unit и проверить `systemd-analyze verify`. На новом сервере путь
   `/opt/wbstatistic` может отсутствовать: убрать эту конкретную InaccessiblePaths-строку
   либо заменить проверенными путями соседних приложений. Остальную изоляцию сохранить.
   Не запускать install.py/verify.py без адаптации hostname и списка старых сервисов.
6. Проверить getMe и отсутствие webhook, НЕ вызывать getUpdates. Остановить и отключить
   `primeseller-web-client-bot` на старом хосте; убедиться в отсутствии его процесса.
7. Только затем включить новый unit. Проверить /start, команды, журнал, стабильность процесса.
   При откате сначала остановить новый экземпляр, затем включить старый. Двух poller на токен не должно быть.

Для остановки/отката на текущем хосте: `systemctl disable --now primeseller-web-client-bot`.
Это не влияет на табличных ботов. Память незавершённых диалогов не переносится;
после рестарта пользователь начинает ввод заново. Общие данные и платежи в будущем
должны жить в отдельном backend, а не в FSM этого процесса.
