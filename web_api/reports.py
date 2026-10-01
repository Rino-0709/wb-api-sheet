from __future__ import annotations

import asyncio
import json
import secrets
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from web_api.config import Settings
from web_api.errors import ApiError, unavailable
from web_api.metrics import CALCULATION_VERSION, DEFAULT_METRICS, DEFINITIONS, values
from web_api.repository import product_id, public_id
from web_api.schemas import Dimension, Report, ReportInput, ReportRow, ReportSummary, SeriesPoint
from web_api.security import Grant, fingerprint


@dataclass
class Snapshot:
    report: Report
    rows: list[ReportRow]
    series: list[SeriesPoint]
    summary: ReportSummary
    owner: str
    size: int


class ReportService:
    def __init__(self, repository, settings: Settings):
        self.repository = repository
        self.settings = settings
        self.cache: OrderedDict[str, Snapshot] = OrderedDict()
        self.cache_bytes = 0
        self.slots = asyncio.Semaphore(2)

    async def create(self, grant: Grant, cabinets: list[dict], body: ReportInput) -> Report:
        if body.comparison_period is not None:
            raise unavailable("Period comparison is not implemented in the read-only pilot.")
        codes = body.metric_codes or DEFAULT_METRICS
        if len(codes) != len(set(codes)) or any(code not in DEFINITIONS for code in codes):
            raise ApiError(422, "UNSUPPORTED_METRIC", "Choose unique metric codes from GET /metrics.")
        if self.slots.locked():
            raise ApiError(429, "RATE_LIMITED", "Two reports are already being prepared. Retry shortly.", retry_after=3)
        async with self.slots:
            raw, coverage, version = await self.repository.report_data(cabinets, body.filters, body.period, self.settings.max_report_rows)
            snapshot = self.build(grant, cabinets, body, codes, raw, coverage, version)
            self.prune()
            if snapshot.size > self.settings.report_cache_bytes:
                raise ApiError(422, "VALIDATION_ERROR", "Report is too large. Select fewer metrics or products.")
            while self.cache and self.cache_bytes + snapshot.size > self.settings.report_cache_bytes:
                _, old = self.cache.popitem(last=False)
                self.cache_bytes -= old.size
            self.cache[snapshot.report.id] = snapshot
            self.cache_bytes += snapshot.size
            return snapshot.report

    def prune(self) -> None:
        now = datetime.now(timezone.utc)
        for key in list(self.cache):
            if self.cache[key].report.expires_at <= now:
                self.cache_bytes -= self.cache.pop(key).size

    def get(self, grant: Grant, report_id: str, cabinets: list[dict]) -> Snapshot:
        self.prune()
        snapshot = self.cache.get(report_id)
        if snapshot is None:
            raise ApiError(410, "REPORT_EXPIRED", "Snapshot expired or the pilot process restarted. Create a new report.")
        authorized = {public_id(c["id"]) for c in cabinets}
        if snapshot.owner != grant.token_sha256 or not set(snapshot.report.input.cabinet_ids).issubset(authorized):
            raise ApiError(404, "NOT_FOUND", "Report not found.")
        return snapshot

    def build(self, grant, cabinets, body, codes, raw, coverage, version) -> Snapshot:
        names = {c["id"]: c["cabinet_name"] or public_id(c["id"]) for c in cabinets}
        groups: dict[tuple, list[dict]] = defaultdict(list)
        products: dict[tuple, list[dict]] = defaultdict(list)
        daily: dict[date, list[dict]] = defaultdict(list)
        for row in raw:
            product_key = (row["cabinet_id"], row["nm_id"])
            products[product_key].append(row)
            daily[row["day"]].append(row)
            key = product_key if body.group_by == ["product"] else (row["cabinet_id"],) if body.group_by == ["cabinet"] else (row["day"],)
            groups[key].append(row)

        def make_row(key, observations, dimension):
            if dimension == "product":
                identifier = product_id(*key)
                label = observations[0]["vendor_code"] or str(key[1])
            elif dimension == "cabinet":
                identifier, label = public_id(key[0]), names[key[0]]
            else:
                identifier = label = key[0].isoformat()
            return ReportRow(id=fingerprint([dimension, key])[:32], dimensions=[Dimension(key=dimension,id=identifier,label=label)],
                             cells=values(observations, codes))

        report_rows = [make_row(key, rows, body.group_by[0]) for key, rows in sorted(groups.items())]
        top_codes = list(dict.fromkeys(codes + ["orders_amount", "orders_qty"]))
        top = []
        for key, rows in products.items():
            row = make_row(key, rows, "product")
            row.cells = values(rows, top_codes)
            top.append(row)
        from decimal import Decimal
        top.sort(key=lambda r: (Decimal(str(r.cells["orders_amount"].value or 0)), r.id), reverse=True)
        summary = ReportSummary(cells=values(raw, codes), top_products=top[:5], issues=[{
            "code": "PILOT_PARTIAL_DATA", "severity": "warning",
            "message": "Read-only DB observations. Completeness is not certified; costs/profit and manual data are not ready.",
            "affected_metric_codes": codes,
        }])
        buckets = defaultdict(list)
        day = body.period.date_from
        while day <= body.period.date_to:
            bucket = day if body.granularity == "day" else day - timedelta(days=day.weekday()) if body.granularity == "week" else day.replace(day=1)
            buckets[bucket].extend(daily.get(day, []))
            day += timedelta(days=1)
        series = [SeriesPoint(bucket=day.isoformat(), label=day.isoformat(), cells=values(rows, codes)) for day, rows in sorted(buckets.items())]
        report = Report(
            id="rpt_" + secrets.token_hex(16), kind=body.kind, input=body.model_copy(update={"metric_codes": codes}),
            data_version=fingerprint([version, raw]), calculation_version=CALCULATION_VERSION,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=self.settings.report_ttl_seconds), coverage=coverage,
        )
        # Budget both cached JSON payload and a conservative allowance for Python objects.
        payload_size = len(json.dumps([report.model_dump(mode="json"), [r.model_dump() for r in report_rows],
                                     [s.model_dump() for s in series], summary.model_dump()], ensure_ascii=False).encode())
        return Snapshot(report, report_rows, series, summary, grant.token_sha256, payload_size * 4)
