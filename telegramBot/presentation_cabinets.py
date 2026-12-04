"""Per-user cabinet visibility for the local bot, independent of all databases."""
from __future__ import annotations

import json
from pathlib import Path
import secrets
import time


STORES = (("showcase", "Brandmart"), ("showcase_linen", "Киндермаг"),
          ("showcase_travel", "УютСтор"))
STORE_IDS = tuple(store_id for store_id, _ in STORES)
CONFIRMATION_SECONDS = 300


class CabinetSelection:
    def __init__(self, directory: Path):
        self.directory = directory
        self.pending: dict[int, tuple[str, tuple[str, ...], float]] = {}

    def _path(self, user_id: int) -> Path:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("Invalid Telegram user")
        return self.directory / f"{user_id}.json"

    def active(self, user_id: int) -> tuple[str, ...]:
        path = self._path(user_id)
        if not path.exists():
            return STORE_IDS
        data = json.loads(path.read_text(encoding="utf-8"))
        hidden = data.get("hidden") if isinstance(data, dict) else None
        if (not isinstance(hidden, list)
                or any(not isinstance(item, str) or item not in STORE_IDS for item in hidden)):
            raise ValueError("Invalid saved cabinet selection")
        return tuple(store_id for store_id in STORE_IDS if store_id not in hidden)

    def _save(self, user_id: int, active: tuple[str, ...]) -> None:
        path = self._path(user_id)
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({
            "hidden": [store_id for store_id in STORE_IDS if store_id not in active],
        }), encoding="utf-8")
        temporary.replace(path)

    def prepare(self, user_id: int, target: str) -> str | None:
        self.cancel(user_id)
        active = self.active(user_id)
        targets = active if target == "all" else ((target,) if target in active else ())
        if not targets:
            return None
        token = secrets.token_urlsafe(12)
        self.pending[user_id] = (token, targets, time.monotonic() + CONFIRMATION_SECONDS)
        return token

    def confirm(self, user_id: int, token: str) -> tuple[str, ...] | None:
        pending = self.pending.get(user_id)
        if not pending or pending[2] <= time.monotonic():
            self.cancel(user_id)
            return None
        if not isinstance(token, str) or not token.isascii() or not secrets.compare_digest(pending[0], token):
            return None
        targets = pending[1]
        active = self.active(user_id)
        if not all(store_id in active for store_id in targets):
            self.cancel(user_id)
            return None
        # A failed disk write must not become a successful removal or consume the retry.
        self._save(user_id, tuple(store_id for store_id in active if store_id not in targets))
        self.cancel(user_id)
        return targets

    def cancel(self, user_id: int) -> None:
        self.pending.pop(user_id, None)

    def restore(self, user_id: int) -> None:
        self._save(user_id, STORE_IDS)
        self.cancel(user_id)
