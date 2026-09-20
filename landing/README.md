# PrimeSeller landing

Imported from https://github.com/Jhn611/primeseller, branch `master`, commit
`5da32d623689fe2d7a37c238af249960f7aa8fa3` on 2026-09-20 at the owner's request.
The original visual design is retained. This is a static React/Vite marketing
site, not the analytics application in `website-demo`.

## Build and test

Use Node 22.12+ (verified: 22.23.2) and the committed lockfile. Do not deploy
`node_modules`, source files, credentials, or a development server.

```sh
cd landing
npm ci --ignore-scripts --no-fund --no-audit
npm run build
```

Serve `landing/dist` on loopback, then run from the repository root:

```sh
python -m http.server 4179 --bind 127.0.0.1 --directory landing/dist
# In another terminal; uses website-demo's installed Playwright and local Edge.
node landing/tests/smoke.mjs http://127.0.0.1:4179
```

Checks cover desktop/mobile asset loading, JS errors, page anchors, horizontal
overflow, Telegram URLs, mobile menu, contact dialog and pricing CTA.
Screenshots are written to ignored `landing/artifacts/`.

To test the prepared server without changing public or system DNS:

```sh
node landing/tests/smoke.mjs http://primeseller.ru 77.91.115.226
```

The IP override applies only to this test browser. Vite was updated from the
upstream 8.0.14 to patched 8.0.16; see the [maintainer advisory](https://github.com/advisories/GHSA-fx2h-pf6j-xcff).
Dependencies are pinned and development/preview bind to loopback by default.

## Public information

- `src/data/contacts.js`: client connection bot `@PrimeSeller_wb_bot`.
- `src/data/publication.js`: prices, testimonials and email are hidden until
  individually confirmed by the owner; source material is retained behind flags.
- AI and extended analytics are explicitly labeled as development/demo content,
  not as currently delivered subscription capabilities.
- The absent video is labeled as forthcoming; its former dead button now opens
  the connection bot. No credentials, WB tokens or personal data are collected.
- Canonical URL: `https://primeseller.ru/`; sitemap and robots are in `public/`.

## Production

Follow [the landing runbook](../deployment/worker/LANDING.md). The upstream
`DEPLOY.md`, Dockerfile, docker-compose and nginx files are retained for
provenance only. **Do not apply them to the existing production server**: its
Nginx already serves the API and monitoring. Production needs static `dist`
only; no new Docker container, Node process, bot or worker deployment.
