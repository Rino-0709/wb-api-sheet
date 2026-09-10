from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter(
    "wb_http_requests_total",
    "HTTP requests handled by the sheets worker.",
    ("method", "route", "status"),
)
HTTP_REQUEST_DURATION = Histogram(
    "wb_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ("method", "route"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 900),
)
HTTP_REQUESTS_IN_PROGRESS = Gauge(
    "wb_http_requests_in_progress",
    "HTTP requests currently being handled.",
)

GOOGLE_SHEETS_REQUESTS = Counter(
    "wb_google_sheets_requests_total",
    "Google Sheets API attempts made by the worker.",
    ("kind", "result"),
)
GOOGLE_SHEETS_REQUEST_DURATION = Histogram(
    "wb_google_sheets_request_duration_seconds",
    "Google Sheets API request duration in seconds.",
    ("kind",),
    buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120),
)
GOOGLE_SHEETS_INFLIGHT = Gauge(
    "wb_google_sheets_requests_inflight",
    "Google Sheets API requests currently in flight.",
)
GOOGLE_SHEETS_BACKOFFS = Counter(
    "wb_google_sheets_backoffs_total",
    "Google Sheets API retries caused by quotas or transport failures.",
    ("kind", "reason"),
)
