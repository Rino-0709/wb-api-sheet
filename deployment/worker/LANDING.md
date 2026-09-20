# Landing deployment

## Scope

Confirmed target: `77.91.115.226`, hostname `31562.example.ru`.
Public names: `primeseller.ru` and `www.primeseller.ru`.
The landing is separate from `api.primeseller.ru`, IP-based monitoring and bots.
Do not deploy backend commits as part of this operation.

On 2026-09-20 the owner postponed the DNS switch. Both website A records still
pointed to `95.163.244.138`; this old address is NOT a deployment target.
Only prepare HTTP on the confirmed server until DNS has moved. Do not claim
public HTTPS availability or request a certificate before DNS is verified.

## Prepared 2026-09-20

- Active static release: `20260920-b5f01dde2473`.
- Private deployment/backup directory: `/root/deploy-landing-20260920-1`.
- Archive SHA-256: `b5f01dde2473960f41f48c5e855666d374643353abb55b6035668cb3cab8fc40`.
- HTTP Host-based responses match the built index for both website names.
- Desktop (1440px) and mobile (390px) browser smoke tests passed locally and on
  the RU host using a browser-only DNS override. Public DNS was not changed.
- ACME webroot routing tested for both names with a temporary probe, then removed.
- Dotfiles, unknown paths and `/sheets-api/health` on the landing host return 404.
- Existing API domain health, legacy IP API and Grafana remained available.
  Protected Nginx hashes and worker PID were unchanged; no bot access was needed.
- Vite upgraded to 8.0.16, vulnerable transitive packages updated, `npm audit`
  reported zero known vulnerabilities. Fresh `npm ci --ignore-scripts` passed.
  All seven rebuilt static files have identical SHA-256 to the deployed release.
- Initial activation briefly saw the old redirect during graceful reload and
  safely disabled the new host. Activation now polls for the expected index and
  passed on retry. No backend configuration was rolled back or overwritten.
- Prices, testimonials and email remain hidden pending explicit owner approval.
- Apex certificate has NOT been requested; only the HTTP bootstrap is enabled.

## Initial preparation

Build and browser-test `landing/` locally. Archive only `dist` contents and
calculate SHA-256. Create a new root-only `/root/deploy-landing-TIMESTAMP`
directory on the verified target, then upload:

- `landing.tar.gz` and `landing.tar.gz.sha256` (checksum references that basename).
- `prepare-landing.sh`, `activate-landing.sh` and both `landing*.nginx.conf` files.

Run `bash prepare-landing.sh /root/deploy-landing-TIMESTAMP YYYYMMDD-HASH12`.
The script refuses to overwrite an existing installation, preserves diagnostic
snapshots and hashes, extracts to `/var/www/primeseller/releases/RELEASE`, and
links `/var/www/primeseller/current`. It enables only the HTTP bootstrap site
at `/etc/nginx/sites-available/primeseller-landing` through the symlink
`/etc/nginx/sites-enabled/zz-primeseller-landing`.

Keep this link alphabetically AFTER `wb-monitoring`: the IP certificate must
remain the default for legacy clients without SNI. No firewall changes required.
The script checks both existing HTTPS endpoints, protected Nginx hashes and an
unchanged worker PID. It disables its new site on activation failure; retained
files must be inspected before retrying. To resume a prepared but disabled site,
use `bash activate-landing.sh /root/deploy-landing-TIMESTAMP`; it validates the
staged configuration and waits for graceful reload before checking responses.
Neither script restarts worker or bots.

HTTP preview without DNS changes:

```sh
curl -f -H 'Host: primeseller.ru' http://77.91.115.226/
```

This is not an HTTPS preview. Visiting the raw IP normally still opens Grafana.
For browser verification use an SSH tunnel and a Host-header override, or a
local temporary DNS mapping; do not change production DNS implicitly.

## After the owner moves DNS

In REG.RU set A records `@` and `www` to `77.91.115.226`, leave `api` and `bots`
unchanged. Verify public resolution for BOTH names, including any AAAA records:
stale AAAA must not route IPv6 requests to another host.

1. Check both names serve this release over HTTP and the ACME webroot is reachable.
2. Issue the certificate using the existing account and webroot:

```sh
/opt/certbot/bin/certbot certonly --webroot -w /var/www/acme \
  -d primeseller.ru -d www.primeseller.ru --cert-name primeseller.ru \
  --non-interactive --agree-tos --keep-until-expiring
```

3. Back up the HTTP site, install `landing.nginx.conf` over the available site,
   run `nginx -t`, then `systemctl reload nginx`. Restore HTTP config if validation
   fails. Do not enable the HTTPS config before certificate files exist.
4. Verify HTTPS root 200, HTTP and www 308 to the canonical apex, all assets,
   valid certificates, API health and legacy IP Grafana/API. No `curl -k`.
5. Run a renewal dry-run for `--cert-name primeseller.ru` and verify the existing
   `wb-monitoring-cert.timer`. It already renews all Certbot certificates.

## Rollback and updates

For initial rollback disable ONLY `zz-primeseller-landing`, test/reload Nginx.
Keep archived files for diagnosis; do not touch API/monitoring sites or data.
For later content updates extract to a new release, atomically switch `current`,
verify pages/assets and retain the previous release for symlink rollback. Keep
previous assets during any deployment where browsers may still hold old HTML.
Commercial flags must not be enabled without explicit content approval.
