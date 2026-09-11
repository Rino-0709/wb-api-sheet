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

## Encrypted off-server copy

As of 2026-09-11 the bot host `193.109.69.88` retains one copy at
`/var/backups/wbstatistic/wbstatistic_latest.dump.age`, readable by root only.
Its `wb-offsite-backup.timer` checks hourly at :20 from 06:20 through 14:20 MSK.
Only a changed source dump is transferred. Failures retain the previous copy.
This is a backup, not a live PostgreSQL replica or a guarantee of fresh data if
the worker's own backup fails. Check source timestamps and both backup journals.

The worker encrypts with `age` BEFORE transfer. The bot host has only a restricted
SSH pull key, not the age private key. The worker's authorized key entry restricts
source IP and forces `export-encrypted.py`, accepting only `info` or `download`.
It cannot execute arbitrary commands or forward ports. The age recipient is in
`/root/wb-backup/recipient.txt`; the worker recovery identity is root-only in
`/root/wb-backup/recovery.agekey` and copied to the protected local recovery folder.
Transfer uses a pinned SSH host key. Upload scripts root-owned and not writable by
bot service users. Do not give the bots access to backup/tunnel private keys.

The pull script reserves at least 2 GiB of free space, bounds output size based
on source size, times out after 30 minutes, and atomically replaces its one copy.
It validates header/size/source stability but cannot decrypt automatically.
During provisioning, the downloaded encrypted copy was decrypted, compared
byte-for-byte with the source, and restored into a separate temporary DB.
Repeat restore drills; one overwritten copy does not provide historical retention.

Recover using `age -d -i recovery.agekey -o restored.dump backup.dump.age`, then
`pg_restore --no-owner --dbname=EMPTY_RECOVERY_DB restored.dump` on a trusted host.
Preserve the worker's Fernet key separately to decrypt stored WB API credentials.
