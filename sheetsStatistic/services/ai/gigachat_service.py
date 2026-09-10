"""
GigaChat AI service — product advice generation.

Flow:
  1. POST https://ngw.devices.sberbank.ru:9443/api/v2/oauth
     Authorization: Basic <GIGACHAT_AUTH_KEY>
     Body: scope=GIGACHAT_API_PERS
     → access_token (valid ~30 min)

  2. POST https://gigachat.devices.sberbank.ru/api/v1/chat/completions
     Authorization: Bearer <access_token>
     → brief AI advice per product row

Note: GigaChat uses a self-signed TLS certificate — ssl=False is required.
"""

from __future__ import annotations

import uuid
from typing import Any

import aiohttp
from loguru import logger

from config import settings

_TOKEN_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
_CHAT_URL  = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"

# Shared token cache (token + expiry epoch)
_cached_token: str = ""
_token_expires_at: float = 0.0


async def _get_access_token() -> str:
    """Obtain (or return cached) GigaChat OAuth2 access token."""
    import time

    global _cached_token, _token_expires_at
    if _cached_token and time.time() < _token_expires_at - 60:
        return _cached_token

    auth_key = settings.gigachat_auth_key
    if not auth_key:
        raise RuntimeError("GIGACHAT_AUTH_KEY is not set in .env")

    connector = aiohttp.TCPConnector(ssl=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        async with session.post(
            _TOKEN_URL,
            headers={
                "Authorization": f"Basic {auth_key}",
                "RqUID": str(uuid.uuid4()),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data="scope=GIGACHAT_API_PERS",
        ) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise RuntimeError(f"GigaChat auth failed {resp.status}: {text}")
            body: dict = await resp.json(content_type=None)

    _cached_token = body["access_token"]
    _token_expires_at = body.get("expires_at", 0) / 1000  # ms → s
    if not _token_expires_at:
        import time
        _token_expires_at = time.time() + 1800  # assume 30 min
    logger.debug("GigaChat access token refreshed")
    return _cached_token


async def get_batch_advice(
    rows: list[dict[str, Any]],
    limit: int = 20,
) -> list[str]:
    """
    Send up to `limit` product rows in ONE GigaChat request.
    Asks GigaChat to return a JSON array of advice strings in the same order.
    Returns list[str] of length min(limit, len(rows)).

    Token usage: ~1 API call instead of N calls — ~10–20× cheaper.
    """
    batch = rows[:limit]
    if not batch:
        return []

    token = await _get_access_token()

    # Build compact product list — short labels cut input tokens significantly
    def _to_int_rub(val: Any) -> int:
        """Convert possibly Russian-locale float string (e.g. '96262,98') to int."""
        try:
            return int(float(str(val).replace(",", ".")))
        except (ValueError, TypeError):
            return 0

    lines = [
        f"{i}.арт:{row.get('nm_id')},С:{row.get('spp')}%,ш:{row.get('quantity')},₽:{_to_int_rub(row.get('sales_sum', 0))}"
        for i, row in enumerate(batch, 1)
    ]
    n = len(batch)
    prompt = (
        f"WB-товары ({n} шт). Для каждого — 1 краткий совет ≤7 слов.\n"
        f'Ответь ТОЛЬКО JSON-массивом из {n} строк. Пример: ["совет1","совет2"]\n'
        f"Не добавляй ключи, артикулы или пояснения — только строки с советами:\n"
        + "\n".join(lines)
    )

    payload = {
        "model": settings.gigachat_model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 400,
        "temperature": 0.3,
    }

    async def _call_api() -> str:
        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.post(
                _CHAT_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json=payload,
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    logger.warning(f"GigaChat batch error {resp.status}: {text[:200]}")
                    return ""
                body = await resp.json(content_type=None)
        return body["choices"][0]["message"]["content"].strip()

    # Up to 2 attempts: retry if parse quality is too low
    for attempt in range(1, 3):
        raw = await _call_api()
        if not raw:
            return ["—"] * n
        logger.debug(f"GigaChat attempt {attempt} raw ({len(raw)} chars): {raw[:120]}")
        advice_list = _parse_batch_response(raw, expected=n)
        filled = sum(1 for a in advice_list if a != "—")
        if filled >= n // 2:
            logger.info(f"GigaChat batch: {filled}/{n} advice items (attempt {attempt})")
            return advice_list
        logger.warning(f"GigaChat parse quality low ({filled}/{n}), retrying…")

    return advice_list


def _parse_batch_response(raw: str, expected: int) -> list[str]:
    """
    Parse GigaChat response into a list of advice strings.

    Handles:
      - Plain string array:  ["совет1", "совет2", ...]
      - Dict array:          [{"Артикул": "123", "Совет": "совет1"}, ...]
      - Numbered text:       1. совет1\n2. совет2\n...
      - Plain newlines

    Always returns exactly `expected` items (pads with "—").
    """
    import json
    import re

    def _extract_from_list(parsed: list) -> list[str] | None:
        if not parsed:
            return None
        first = parsed[0]
        if isinstance(first, str):
            return [str(item).strip() for item in parsed]
        if isinstance(first, dict):
            # Find the key that looks like an advice/совет field
            advice_key = None
            for k in first:
                if any(word in k.lower() for word in ("совет", "advice", "рекоменд", "текст")):
                    advice_key = k
                    break
            if advice_key is None:
                # Take the last value of each dict (usually the advice text)
                advice_key = list(first.keys())[-1]
            return [str(item.get(advice_key, "—")).strip() for item in parsed]
        return None

    # 1. Try to extract a JSON array from the response
    match = re.search(r"\[.*?\]", raw, re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group())
            if isinstance(parsed, list) and len(parsed) > 0:
                result = _extract_from_list(parsed)
                if result:
                    while len(result) < expected:
                        result.append("—")
                    return result[:expected]
        except json.JSONDecodeError:
            pass

    # 2. Fallback: split by numbered lines like "1. ...", "2. ..."
    lines = re.split(r"\n\d+\.\s*", raw)
    lines = [ln.strip().strip('"').strip("'").strip() for ln in lines if ln.strip()]
    if lines and len(lines) >= expected // 2:
        while len(lines) < expected:
            lines.append("—")
        return lines[:expected]

    # 3. Last resort: split by newlines
    lines = [ln.strip().strip('"') for ln in raw.splitlines() if ln.strip()]
    while len(lines) < expected:
        lines.append("—")
    return lines[:expected]
