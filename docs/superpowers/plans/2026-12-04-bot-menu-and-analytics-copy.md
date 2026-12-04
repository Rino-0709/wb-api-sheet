# Restore Bot Menu and Analytics Copy

**Goal:** Restore the familiar emoji menu, individual/all-cabinet removal controls,
and remove the user's specified ABC and price-history commentary.

**Agreed scope:** Removal changes only the current Telegram user's presentation
cabinet list. PostgreSQL, WB tokens, Google Sheets and other users are untouched.
The user explicitly selected this scope on 2026-12-04.

**Architecture:** Keep `telegramBot.presentation` isolated from production
handlers. A small local selection store persists hidden cabinet IDs per user;
short-lived one-time confirmations bind deletion to that user and selected scope.
Keep production configuration and database integrations unchanged.

## Steps
- [x] Restore existing menu labels/emojis, retaining local website links.
- [x] Test and implement individual/global confirmation, cancellation, stale/cross-user
  rejection, persisted selection, and explicit restore for repeat presentations.
- [x] Remove only the specified ABC and price UI text; retain report calculations.
- [x] Run tests, inspect the website in a browser and restart only the local bot.
- [x] Update local documentation; deliver this task's backend files as a separate commit.

## Verification Boundaries
- Tests use temporary directories and fake Telegram events, never real deletions.
- Startup must retain duplicate-poller detection and identity checks.
- Do not send unsolicited Telegram messages; the user can refresh with `/start`.
- Frontend is a separate already-dirty worktree; preserve unrelated changes.

## Results
- 35 bot tests passed, including menu labels, confirmation cancellation/replay,
  cross-user isolation, persistence, failed writes and malformed confirmation data.
- A real aiogram Dispatcher with mocked Telegram transport verified dependency
  injection into the callback handler without sending messages.
- 36 focused frontend tests passed; typecheck, scoped ESLint and build passed.
- Browser checks against the actual local API confirmed the ABC column/version
  and both price-history descriptions are absent; charts render without JS errors.
- Telegram identity was verified on restart, and polling health reports ready.
  No presentation accounts were removed and no PostgreSQL data were changed.
