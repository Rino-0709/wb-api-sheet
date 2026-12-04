# Local Bot and Overview Cleanup

**Goal:** Run the existing Telegram identity locally for presentation, remove the
requested overview commentary, and explain the actual operating-profit metric.

**Architecture:** Keep production bot entry points unchanged. Add an isolated
aiogram presentation entry point, with only Telegram transport and prepared menu
screens. No worker, WB, payment, database or Google Sheets integrations are loaded.
The frontend retains its current API and data, removing only the specified panel.

## Tasks
- [x] Verify Telegram identity and absence of an active webhook without logging secrets.
- [x] Test safe presentation screens, private-chat routing, identity/webhook checks,
  duplicate-poller conflict handling and local single-instance protection.
- [x] Implement the isolated bot runtime and hidden Windows start/stop helper.
- [x] Remove overview commentary; retain real warnings, dates and metric explanations.
- [x] Run targeted tests, compile/build, inspect overview in browser, and start the bot.
- [x] Document launch, scope and metric meaning; commit backend changes.

## Safety
- Expected bot: PrimeSeller_wb_bot. Token stays in the existing external private file.
- Never delete a webhook or pending updates automatically. Stop on polling conflict.
- Accept private menu interactions only; never collect, echo, save or forward WB keys.
- Do not create tables, subscriptions, charges or account deletions for presentation.
- Prepared stores: Brandmart, Киндермаг, УютСтор. Local site opens only on this computer.
- No SSH, service deployments or changes to existing server configuration.

## Verification
- Telegram getMe verified PrimeSeller_wb_bot; webhook absent. Live long polling
  heartbeat continues, with no competing-poller errors. Hidden restart and
  idempotent start verified. No proactive messages sent to customers.
- Python: 20 targeted tests passed; compileall passed. Regression cases include
  inaccessible old callbacks, whitespace input and stop during startup before a heartbeat.
- Frontend: 13 overview/completeness tests passed. Browser verified removed copy,
  full-width chart, retained explanations and store selection across reload.
- TypeScript, scoped ESLint and presentation build passed. Desktop screenshot
  inspected; mobile width converges after responsive chart resize (assert via polling).
- Review findings fixed: inaccessible message guard, launcher PID recorded before
  network startup, and dangling link to removed overview panel removed.
- Actual overview calculation reviewed in showcaseDataset.mjs. Prepared finance
  API slice separately confirms tax 127856.40 on revenue 2130940.00 (fictional 6%).
- Real Telegram-client clicks still require /start from the user's Telegram account;
  menu handlers and keyboards are tested locally rather than impersonating a user.
