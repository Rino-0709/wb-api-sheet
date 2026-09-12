from __future__ import annotations

import json
import re
import ssl
import threading
import time
from collections import deque
from typing import Any, Callable

from googleapiclient.errors import HttpError
from loguru import logger

from config import settings
from services import nightly_window
from services.sheets import build_profile
from services.metrics import (
    GOOGLE_SHEETS_BACKOFFS,
    GOOGLE_SHEETS_INFLIGHT,
    GOOGLE_SHEETS_REQUEST_DURATION,
    GOOGLE_SHEETS_REQUESTS,
)

_WINDOW_SECONDS = 60.0
_MIN_WAIT_SECONDS = 0.05
_QUEUE_SAFETY_SECONDS = 0.10
_RETRYABLE_403_REASONS = {
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "quotaExceeded",
}
_SPREADSHEET_ID_RE = re.compile(r"/spreadsheets/([a-zA-Z0-9-_]+)")


def _sheets_read_limit_per_minute() -> int:
    value = int(getattr(settings, "google_sheets_read_requests_per_minute", 55) or 55)
    return max(1, value)


def _sheets_write_limit_per_minute() -> int:
    value = int(getattr(settings, "google_sheets_write_requests_per_minute", 55) or 55)
    return max(1, value)


def _sheets_max_concurrency() -> int:
    value = int(getattr(settings, "google_sheets_queue_max_concurrency", 1) or 1)
    return max(1, value)


def _infer_request_kind(path: str) -> str:
    normalized = path.lower()
    read_markers = (".get", ".list", ".search", ".batchget")
    write_markers = (
        ".update",
        ".batchupdate",
        ".append",
        ".clear",
        ".batchclear",
        ".copyto",
        ".create",
        ".delete",
    )
    if any(marker in normalized for marker in read_markers):
        return "read"
    if any(marker in normalized for marker in write_markers):
        return "write"
    return "write"


def _http_error_status(exc: HttpError) -> int | None:
    resp = getattr(exc, "resp", None)
    return int(getattr(resp, "status", 0) or 0) or None


def _http_error_retry_after(exc: HttpError) -> float | None:
    resp = getattr(exc, "resp", None)
    if resp is None:
        return None
    retry_after = None
    try:
        retry_after = resp.get("retry-after")
    except Exception:
        retry_after = getattr(resp, "retry-after", None)
    if not retry_after:
        try:
            retry_after = resp.get("Retry-After")
        except Exception:
            retry_after = getattr(resp, "Retry-After", None)
    if not retry_after:
        return None
    try:
        return max(float(retry_after), 1.0)
    except Exception:
        return None


def _http_error_reasons(exc: HttpError) -> set[str]:
    payload = getattr(exc, "content", b"")
    if not payload:
        return set()
    try:
        data = json.loads(payload.decode("utf-8"))
    except Exception:
        return set()
    reasons: set[str] = set()
    error = data.get("error")
    if isinstance(error, dict):
        for item in error.get("errors", []) or []:
            if isinstance(item, dict):
                reason = str(item.get("reason") or "").strip()
                if reason:
                    reasons.add(reason)
    return reasons


def _is_retryable_http_error(exc: HttpError) -> bool:
    status = _http_error_status(exc)
    if status == 429:
        return True
    if status == 403 and (_http_error_reasons(exc) & _RETRYABLE_403_REASONS):
        return True
    return False


class _GoogleSheetsRateLimiter:
    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._read_history: deque[float] = deque()
        self._write_history: deque[float] = deque()
        self._inflight = 0

    def _history(self, kind: str) -> deque[float]:
        return self._read_history if kind == "read" else self._write_history

    def _limit(self, kind: str) -> int:
        return _sheets_read_limit_per_minute() if kind == "read" else _sheets_write_limit_per_minute()

    def _prune(self, history: deque[float], now: float) -> None:
        while history and now - history[0] >= _WINDOW_SECONDS:
            history.popleft()

    def _acquire_slot(self, kind: str, deadline=None) -> None:
        history = self._history(kind)
        with self._condition:
            while True:
                nightly_window.check(deadline)
                now = time.monotonic()
                self._prune(history, now)
                needs_concurrency_wait = self._inflight >= _sheets_max_concurrency()
                needs_rate_wait = len(history) >= self._limit(kind)
                if not needs_concurrency_wait and not needs_rate_wait:
                    history.append(now)
                    self._inflight += 1
                    GOOGLE_SHEETS_INFLIGHT.set(self._inflight)
                    return

                waits: list[float] = []
                if needs_concurrency_wait:
                    waits.append(_MIN_WAIT_SECONDS)
                if needs_rate_wait and history:
                    waits.append(max(history[0] + _WINDOW_SECONDS - now + _QUEUE_SAFETY_SECONDS, _MIN_WAIT_SECONDS))
                self._condition.wait(timeout=max(min(waits or [_MIN_WAIT_SECONDS]), _MIN_WAIT_SECONDS))

    def _release_slot(self) -> None:
        with self._condition:
            self._inflight = max(0, self._inflight - 1)
            GOOGLE_SHEETS_INFLIGHT.set(self._inflight)
            self._condition.notify_all()

    def execute(self, kind: str, label: str, func: Callable[[], Any], *, retries: int = 6, deadline=None) -> Any:
        last_exc: Exception | None = None
        for attempt in range(retries):
            queued_at = time.perf_counter()
            self._acquire_slot(kind, deadline)
            build_profile.google(kind, 'queue', time.perf_counter() - queued_at)
            build_profile.size(google_attempts=1)
            request_started_at = time.perf_counter()
            try:
                nightly_window.check(deadline)
                result = func()
                GOOGLE_SHEETS_REQUESTS.labels(kind, "success").inc()
                return result
            except HttpError as exc:
                last_exc = exc
                status = _http_error_status(exc)
                GOOGLE_SHEETS_REQUESTS.labels(kind, f"http_{status or 'error'}").inc()
                if not _is_retryable_http_error(exc) or attempt >= retries - 1:
                    raise
                GOOGLE_SHEETS_BACKOFFS.labels(kind, "quota").inc()
                wait = _http_error_retry_after(exc) or min(60.0, float(2 ** attempt))
                logger.warning(
                    f"Google Sheets quota/backoff for {label} ({kind}), "
                    f"attempt {attempt + 1}/{retries}, waiting {wait:.1f}s: {exc}"
                )
            except (ssl.SSLError, OSError, ConnectionError) as exc:
                last_exc = exc
                GOOGLE_SHEETS_REQUESTS.labels(kind, "transport_error").inc()
                if attempt >= retries - 1:
                    raise
                GOOGLE_SHEETS_BACKOFFS.labels(kind, "transport").inc()
                wait = float(2 ** attempt)
                logger.warning(
                    f"Google Sheets transport error for {label} ({kind}), "
                    f"attempt {attempt + 1}/{retries}, waiting {wait:.1f}s: {exc}"
                )
            finally:
                build_profile.google(kind, 'http', time.perf_counter() - request_started_at)
                GOOGLE_SHEETS_REQUEST_DURATION.labels(kind).observe(
                    time.perf_counter() - request_started_at
                )
                self._release_slot()
            backoff_started = time.perf_counter()
            time.sleep(wait)
            build_profile.google(kind, 'backoff', time.perf_counter() - backoff_started)

        if last_exc is None:
            raise RuntimeError("Google Sheets queued execute failed without exception")
        raise last_exc


_SHEETS_LIMITER = _GoogleSheetsRateLimiter()


class _GoogleSheetsUsageTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_spreadsheet: dict[str, dict[str, float | int]] = {}

    def record(self, spreadsheet_id: str | None, kind: str) -> None:
        if not spreadsheet_id:
            return
        now = time.time()
        with self._lock:
            bucket = self._by_spreadsheet.setdefault(
                spreadsheet_id,
                {
                    "read": 0,
                    "write": 0,
                    "total": 0,
                    "last_request_ts": 0.0,
                },
            )
            bucket[kind] = int(bucket.get(kind, 0) or 0) + 1
            bucket["total"] = int(bucket.get("total", 0) or 0) + 1
            bucket["last_request_ts"] = now

    def snapshot(self, spreadsheet_id: str) -> dict[str, int | float]:
        with self._lock:
            bucket = dict(self._by_spreadsheet.get(spreadsheet_id, {}))
        return {
            "read": int(bucket.get("read", 0) or 0),
            "write": int(bucket.get("write", 0) or 0),
            "total": int(bucket.get("total", 0) or 0),
            "last_request_ts": float(bucket.get("last_request_ts", 0.0) or 0.0),
        }


_SHEETS_USAGE = _GoogleSheetsUsageTracker()


def _extract_spreadsheet_id(obj: Any) -> str | None:
    uri = str(getattr(obj, "uri", "") or getattr(obj, "_uri", "") or "")
    if not uri:
        return None
    match = _SPREADSHEET_ID_RE.search(uri)
    if not match:
        return None
    return match.group(1)


def get_spreadsheet_google_api_usage_snapshot(spreadsheet_id: str) -> dict[str, int | float]:
    return _SHEETS_USAGE.snapshot(spreadsheet_id)


def diff_google_api_usage(
    before: dict[str, int | float] | None,
    after: dict[str, int | float] | None,
) -> dict[str, int]:
    left = before or {}
    right = after or {}
    read = int(right.get("read", 0) or 0) - int(left.get("read", 0) or 0)
    write = int(right.get("write", 0) or 0) - int(left.get("write", 0) or 0)
    total = int(right.get("total", 0) or 0) - int(left.get("total", 0) or 0)
    return {
        "read": max(read, 0),
        "write": max(write, 0),
        "total": max(total, 0),
    }


class _QueuedExecutableProxy:
    def __init__(self, obj: Any, path: str) -> None:
        self._obj = obj
        self._path = path
        self._nightly_deadline = nightly_window.deadline()

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        kind = _infer_request_kind(self._path)
        spreadsheet_id = _extract_spreadsheet_id(self._obj)
        return _SHEETS_LIMITER.execute(
            kind,
            self._path,
            lambda: self._execute_and_record(spreadsheet_id, kind, *args, **kwargs),
            deadline=self._nightly_deadline,
        )

    def _execute_and_record(self, spreadsheet_id: str | None, kind: str, *args: Any, **kwargs: Any) -> Any:
        _SHEETS_USAGE.record(spreadsheet_id, kind)
        return self._obj.execute(*args, **kwargs)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._obj, item)


class _QueuedResourceProxy:
    def __init__(self, obj: Any, path: str = "") -> None:
        self._obj = obj
        self._path = path

    def __getattr__(self, item: str) -> Any:
        attr = getattr(self._obj, item)
        if not callable(attr):
            return attr

        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            result = attr(*args, **kwargs)
            next_path = f"{self._path}.{item}" if self._path else item
            return wrap_sheets_service(result, path=next_path)

        return _wrapped


def wrap_sheets_service(obj: Any, *, path: str = "") -> Any:
    if hasattr(obj, "execute") and callable(getattr(obj, "execute")):
        return _QueuedExecutableProxy(obj, path or "sheets.execute")
    if isinstance(obj, (str, bytes, dict, list, tuple, set, int, float, bool, type(None))):
        return obj
    return _QueuedResourceProxy(obj, path)
