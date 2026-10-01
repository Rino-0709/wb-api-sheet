// Local integration check, using the demo's existing Playwright dependency.
// The access file is outside Git; no token is printed or embedded in HTML.
const fs = require('node:fs');
const http = require('node:http');
const { chromium } = require('../../website-demo/node_modules/playwright');

async function main() {
  const access = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  if (access.base_url !== 'https://api.primeseller.ru/api/web/v1') {
    throw new Error('Unexpected API destination');
  }
  const server = http.createServer((_request, response) => {
    response.setHeader('Content-Type', 'text/html');
    response.end('<!doctype html><html><title>Web API CORS smoke</title><body>CORS test</body></html>');
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  let browser;
  try {
    browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHANNEL ? { channel: process.env.PLAYWRIGHT_CHANNEL } : {}) });
    const page = await browser.newPage();
    await page.goto(`http://127.0.0.1:${server.address().port}`);
    for (const account of access.accounts) {
      const result = await page.evaluate(async ({ base, account }) => {
        const options = { credentials: 'omit', headers: { Authorization: `Bearer ${account.token}` } };
        const root = `${base}/organizations/${account.organization_id}`;
        const response = await fetch(`${root}/cabinets`, options);
        const payload = await response.json();
        if (!response.ok) return { status: response.status, code: payload.error?.code };
        const facet = await fetch(`${root}/filter-options`, {
          ...options, method: 'POST', headers: { ...options.headers, 'Content-Type': 'application/json' },
          body: JSON.stringify({ cabinet_ids: [account.cabinet_ids[0]], facet: 'brand' }),
        });
        const denied = await fetch(`${root}/cabinets`, { credentials: 'omit' });
        return { status: response.status, cabinets: payload.data.items.length, post: facet.status, unauthenticated: denied.status };
      }, { base: access.base_url, account });
      if (result.status !== 200 || result.post !== 200 || result.unauthenticated !== 401 || result.cabinets !== account.cabinet_ids.length) {
        throw new Error(`CORS smoke failed: ${JSON.stringify(result)}`);
      }
      console.log('Cross-origin browser GET, POST/preflight and auth:', result);
    }
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
  }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
