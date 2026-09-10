# CrownSeller domain deployment

The intended public layout is:

- `crownseller.ru` and `www.crownseller.ru`: static product website.
- `api.crownseller.ru`: FastAPI worker.

No production server is currently active. Point DNS to the new server, then set
its public IPv4 address in `/etc/default/crownseller-tls`:

```env
CROWNSELLER_EXPECTED_IP=203.0.113.10
```

Install the HTTP-only Nginx configuration and verify both virtual hosts before
starting `crownseller-tls.timer`. The timer waits until all domain names resolve
to `CROWNSELLER_EXPECTED_IP`, obtains the certificate, validates Nginx, and
reloads it. Disable this temporary timer after the first successful issue;
`certbot.timer` should handle renewals.

After TLS is active, configure the worker with:

```env
SHEETS_API_BASE_URL=https://api.crownseller.ru
WORKER_API_BASE_URL=https://api.crownseller.ru
```

Revalidate the Google Sheets template and update its service configuration
before creating client spreadsheets.
