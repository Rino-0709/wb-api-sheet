import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { chromium } from '../../website-demo/node_modules/playwright/index.mjs';

const base = process.argv[2] || 'http://127.0.0.1:4179';
// Optional browser-local DNS override verifies the target before public DNS moves.
const address = process.argv[3];
if (address) assert.match(address, /^\d{1,3}(\.\d{1,3}){3}$/);
const args = address ? [`--host-resolver-rules=MAP ${new URL(base).hostname} ${address}`, '--no-proxy-server'] : [];
const browser = await chromium.launch({ channel: 'msedge', headless: true, args });
await mkdir(new URL('../artifacts/', import.meta.url), { recursive: true });
try {
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 900 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('response', response => {
      if (response.url().startsWith(base) && response.status() >= 400) {
        errors.push(`${response.status()} ${response.url()}`);
      }
    });
    await page.addInitScript(() => sessionStorage.setItem('prime-seller:contact-shown', '1'));
    await page.goto(base, { waitUntil: 'networkidle' });
    assert.match(await page.title(), /Prime Seller/);
    assert.equal(await page.locator('#testimonials').count(), 0);
    assert.equal(await page.locator('a[href^="mailto:"]').count(), 0);
    assert.ok(await page.locator('#pricing').innerText().then(text => text.includes('Уточните условия')));
    const brokenAnchors = await page.locator('a[href^="#"]').evaluateAll(links => links
      .map(link => link.getAttribute('href')).filter(href => href !== '#' && !document.querySelector(href)));
    assert.deepEqual(brokenAnchors, []);
    const telegramLinks = await page.locator('a[href*="t.me/"]').evaluateAll(links => links.map(link => link.href));
    assert.ok(telegramLinks.length > 0);
    assert.ok(telegramLinks.every(link => link === 'https://t.me/PrimeSeller_wb_bot'));
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'Horizontal overflow');
    if (width < 600) {
      await page.getByRole('button', { name: 'Открыть меню', exact: true }).click();
      await page.getByRole('navigation', { name: 'Мобильная навигация' }).getByRole('button', { name: 'Начать' }).click();
    } else {
      await page.locator('.header__action').click();
    }
    await page.locator('dialog[open]').waitFor({ state: 'visible' });
    assert.equal(await page.locator('dialog a').first().getAttribute('href'), 'https://t.me/PrimeSeller_wb_bot');
    await page.keyboard.press('Escape');
    await page.locator('dialog[open]').waitFor({ state: 'detached' });
    await page.locator('#pricing button').first().click();
    await page.locator('dialog[open]').waitFor({ state: 'visible' });
    await page.getByRole('button', { name: 'Закрыть окно', exact: true }).click();
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    await page.screenshot({ path: new URL(`../artifacts/landing-${width}.png`, import.meta.url).pathname.replace(/^\/(\w:)/, '$1'), fullPage: true });
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: assets, anchors, bot links, modal, pricing, overflow`);
    await page.close();
  }
} finally {
  await browser.close();
}
