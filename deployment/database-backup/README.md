# Minimal PostgreSQL backup

The production server keeps one verified custom-format PostgreSQL dump:

```text
/opt/wbstatistic/backups/database/wbstatistic_latest.dump
```

The first attempt runs at 06:00 MSK. If server or PostgreSQL load is above the
configured thresholds, the timer retries every 15 minutes through 09:45 and
makes one final attempt at 10:00.

The previous dump is replaced only after the new temporary dump passes
`pg_restore --list`. Failed attempts leave the previous verified dump intact.

Manual verification:

```bash
systemctl status wbstatistic-db-backup.timer
systemctl list-timers wbstatistic-db-backup.timer
journalctl -u wbstatistic-db-backup.service
pg_restore --list /opt/wbstatistic/backups/database/wbstatistic_latest.dump >/dev/null
```
