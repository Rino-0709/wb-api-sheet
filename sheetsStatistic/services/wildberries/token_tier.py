from __future__ import annotations

import base64
import json


WB_TOKEN_BASIC = "basic"
WB_TOKEN_PERSONAL = "personal"


def detect_wb_token_tier(api_key: str) -> str:
    """Best-effort WB token tier detection from the JWT-like payload.

    WB tokens are JWT-shaped strings. In our real tokens, payload field
    ``acc=1`` means a Basic token. Any unknown / undecodable token falls back
    to the safer tier: ``basic``.
    """
    token = str(api_key or "").strip()
    if not token:
        return WB_TOKEN_BASIC

    parts = token.split(".")
    if len(parts) != 3:
        return WB_TOKEN_BASIC

    payload_part = parts[1]
    padding = "=" * (-len(payload_part) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload_part + padding).decode("utf-8")
        payload = json.loads(decoded)
    except Exception:
        return WB_TOKEN_BASIC

    account_type = payload.get("acc") if isinstance(payload, dict) else None
    return WB_TOKEN_PERSONAL if str(account_type).strip() in {"3", "4"} else WB_TOKEN_BASIC
