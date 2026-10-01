"""Read-only legacy adapter. No worker configuration, secrets, WB or Google clients."""
from __future__ import annotations

import base64
import re
from contextlib import asynccontextmanager
from datetime import date

import asyncpg

from web_api.errors import ApiError, unavailable
from web_api.schemas import Filters, Period
from web_api.security import Grant

CABINET_COLUMNS = "id, telegram_id, cabinet_name, seller_sid, spreadsheet_id, spreadsheet_url, client_id, is_active, created_at, updated_at"
CATALOG_CTE = """
WITH scope AS (SELECT * FROM unnest($1::text[], $2::int[]) AS s(spreadsheet_id,cabinet_id)),
catalog AS (
 SELECT DISTINCT ON (f.spreadsheet_id,f.nm_id)
 s.cabinet_id, f.nm_id, f.vendor_code, f.brand, f.subject, f.created_at, f.updated_at
 FROM public.funnel_daily f JOIN scope s USING (spreadsheet_id)
 WHERE f.nm_id > 0
 ORDER BY f.spreadsheet_id,f.nm_id,f.report_date DESC
)
"""


def public_id(cabinet_id: int) -> str:
    return f"cab_{cabinet_id}"


def product_id(cabinet_id: int, nm_id: int) -> str:
    return f"prd_{cabinet_id}_{nm_id}"


def option_id(kind: str, name: str) -> str:
    return kind + "_" + base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")


def option_name(kind: str, value: str) -> str:
    try:
        if not value.startswith(kind + "_") or len(value) > 1600:
            raise ValueError()
        data = value[len(kind) + 1:]
        name = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode()
        if option_id(kind, name) != value:
            raise ValueError()
        return name
    except (ValueError, UnicodeError):
        raise ApiError(422, "UNSUPPORTED_FILTER", "Invalid filter option.") from None


def validate_filters(filters: Filters) -> None:
    if filters.variant_ids or filters.group_ids or filters.active != "all":
        raise unavailable("Variants, group membership and product activity are not canonical in DB yet.")


def catalog_filter(filters: Filters, cabinet_ids: list[int], params: list) -> str:
    validate_filters(filters)
    clauses = []
    if filters.product_ids:
        ids = []
        for value in filters.product_ids:
            match = re.fullmatch(r"prd_([1-9][0-9]*)_([1-9][0-9]*)", value)
            if not match or int(match[1]) not in cabinet_ids:
                raise ApiError(404, "NOT_FOUND", "Product not found in the selected cabinets.")
            ids.append(value)
        params.append(ids)
        clauses.append(f"('prd_' || c.cabinet_id || '_' || c.nm_id) = ANY(${len(params)}::text[])")
    for field, kind, ids in [("brand", "brand", filters.brand_ids), ("subject", "category", filters.category_ids)]:
        if ids:
            params.append([option_name(kind, value) for value in ids])
            clauses.append(f"c.{field} = ANY(${len(params)}::text[])")
    if filters.search:
        params.append("%" + filters.search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        p = len(params)
        clauses.append(f"(c.vendor_code ILIKE ${p} OR c.nm_id::text ILIKE ${p})")
    return " AND ".join(clauses) or "TRUE"


class Repository:
    def __init__(self, database_url: str):
        self.database_url = database_url
        self.pool: asyncpg.Pool | None = None

    async def start(self) -> None:
        self.pool = await asyncpg.create_pool(
            self.database_url, min_size=1, max_size=3, command_timeout=12,
            server_settings={"application_name": "primeseller_web_api",
                             "default_transaction_read_only": "on",
                             "statement_timeout": "10000", "lock_timeout": "1000"},
        )

    async def close(self) -> None:
        if self.pool:
            await self.pool.close()

    @asynccontextmanager
    async def read(self):
        assert self.pool is not None
        async with self.pool.acquire() as connection:
            async with connection.transaction(isolation="repeatable_read", readonly=True):
                yield connection

    async def health(self) -> None:
        async with self.read() as conn:
            await conn.fetchval("SELECT 1")

    async def cabinets(self, grant: Grant) -> list[dict]:
        async with self.read() as conn:
            rows = await conn.fetch(
                f"SELECT {CABINET_COLUMNS} FROM public.user_sheets "
                "WHERE id=ANY($1::int[]) AND telegram_id=$2 ORDER BY id",
                grant.cabinet_ids, grant.owner_telegram_id,
            )
            return [dict(row) for row in rows]

    async def catalog(self, cabinets: list[dict], filters: Filters, limit: int, offset: int,
                      sort: str = "seller_article", direction: str = "asc") -> tuple[list[dict], int]:
        sorting = {"seller_article": "c.vendor_code", "title": "c.vendor_code", "updated_at": "c.updated_at"}
        if sort not in sorting or direction not in {"asc", "desc"}:
            raise ApiError(422, "UNSUPPORTED_FILTER", "Unsupported catalog sort.")
        params = [[c["spreadsheet_id"] for c in cabinets], [c["id"] for c in cabinets]]
        where = catalog_filter(filters, params[1], params)
        async with self.read() as conn:
            total = await conn.fetchval(CATALOG_CTE + f"SELECT count(*) FROM catalog c WHERE {where}", *params)
            query = CATALOG_CTE + f"SELECT c.* FROM catalog c WHERE {where} ORDER BY {sorting[sort]} {direction}, c.cabinet_id,c.nm_id LIMIT ${len(params)+1} OFFSET ${len(params)+2}"
            rows = await conn.fetch(query, *params, limit, offset)
        return [dict(row) for row in rows], total

    async def facets(self, cabinets: list[dict], filters: Filters, kind: str,
                     search: str, limit: int, offset: int) -> tuple[list[dict], int]:
        if kind == "product":
            selected = filters.model_copy(update={"product_ids": [], "search": search or filters.search})
            rows, total = await self.catalog(cabinets, selected, limit, offset)
            return [{"id": product_id(row["cabinet_id"], row["nm_id"]), "label": row["vendor_code"] or str(row["nm_id"])} for row in rows], total
        field = "brand" if kind == "brand" else "subject"
        selected = filters.model_copy(update={kind + "_ids": []})
        params = [[c["spreadsheet_id"] for c in cabinets], [c["id"] for c in cabinets]]
        where = catalog_filter(selected, params[1], params)
        params.append("%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        query = CATALOG_CTE + f", options AS (SELECT DISTINCT c.{field} AS name FROM catalog c WHERE {where} AND c.{field}<>'' AND c.{field} ILIKE ${len(params)}) "
        async with self.read() as conn:
            total = await conn.fetchval(query + "SELECT count(*) FROM options", *params)
            rows = await conn.fetch(query + f"SELECT name FROM options ORDER BY name LIMIT ${len(params)+1} OFFSET ${len(params)+2}", *params, limit, offset)
        return [{"id": option_id(kind, row["name"]), "label": row["name"]} for row in rows], total

    async def coverage(self, cabinets: list[dict], period: Period | None = None, connection=None) -> list[dict]:
        if connection is None:
            async with self.read() as conn:
                return await self.coverage(cabinets, period, conn)
        result = []
        tables = {"funnel": ("funnel_daily", "report_date"),
                  "ads": ("ad_campaign_daily", "report_date"),
                  "stocks": ("warehouse_snapshot", "report_date"),
                  "finance": ("finance_detailed_daily", "rr_date")}
        for cabinet in cabinets:
            for dataset, (table, date_column) in tables.items():
                # Table/column names are static allowlisted identifiers, never request data.
                params = [cabinet["spreadsheet_id"]]
                where = "spreadsheet_id=$1"
                if period:
                    params.extend([period.date_from, period.date_to])
                    where += f" AND {date_column} BETWEEN $2 AND $3"
                row = await connection.fetchrow(
                    f"SELECT min({date_column}) AS first,max({date_column}) AS last,max(updated_at) AS updated FROM public.{table} WHERE {where}", *params,
                )
                reason = "Legacy DB does not provide a verified completeness certificate."
                if dataset == "finance":
                    incomplete = await connection.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM public.client_sync_progress WHERE client_id=$1 "
                        "AND checkpoint_json->>'possibly_incomplete'='true')", cabinet["client_id"],
                    )
                    if incomplete:
                        reason = "Finance pagination was stopped; possibly_incomplete=true."
                result.append({
                    "dataset": dataset, "cabinet_id": public_id(cabinet["id"]),
                    "available_from": row["first"], "available_to": row["last"],
                    "last_success_at": row["updated"], "complete_through": None,
                    "status": "partial" if row["first"] else "missing",
                    "possibly_incomplete": True, "reason": reason,
                    "missing_periods": [period.model_dump()] if period and not row["first"] else [],
                    "next_attempt_at": None,
                })
        return result

    async def report_data(self, cabinets: list[dict], filters: Filters, period: Period,
                          max_rows: int) -> tuple[list[dict], list[dict], str]:
        params = [[c["spreadsheet_id"] for c in cabinets], [c["id"] for c in cabinets]]
        where = catalog_filter(filters, params[1], params)
        params.extend([period.date_from, period.date_to])
        start, end = len(params) - 1, len(params)
        query = CATALOG_CTE + f"""
SELECT c.cabinet_id, c.nm_id, c.vendor_code, c.brand, c.subject,
 f.report_date AS day, f.order_count, f.order_sum::numeric AS order_sum,
 f.open_count, f.cart_count, f.buyout_count, f.buyout_sum::numeric AS buyout_sum,
 f.cancel_count, f.spp_discount::numeric AS spp_discount, f.spp_price::numeric AS spp_price
FROM public.funnel_daily f JOIN scope s USING(spreadsheet_id)
JOIN catalog c ON c.cabinet_id=s.cabinet_id AND c.nm_id=f.nm_id
WHERE {where} AND f.report_date BETWEEN ${start} AND ${end}
ORDER BY c.cabinet_id,c.nm_id,f.report_date LIMIT ${end+1}
"""
        async with self.read() as conn:
            rows = [dict(row) for row in await conn.fetch(query, *params, max_rows + 1)]
            if len(rows) > max_rows:
                raise ApiError(422, "VALIDATION_ERROR", "Report is too large; narrow the period or product filters.")
            if filters.product_ids:
                available = await conn.fetch(CATALOG_CTE + "SELECT cabinet_id,nm_id FROM catalog c WHERE " + where, *params[:-2])
                found = {product_id(r["cabinet_id"], r["nm_id"]) for r in available}
                if not set(filters.product_ids).issubset(found):
                    raise ApiError(404, "NOT_FOUND", "Product not found.")
            coverage = await self.coverage(cabinets, period, conn)
            ads = await conn.fetch(CATALOG_CTE + f"""
SELECT c.cabinet_id,c.nm_id,c.vendor_code,c.brand,c.subject,a.report_date AS day,
 lower(a.advert_type) AS ad_type,
 sum(a.spend::numeric) AS spend,sum(a.views) AS views,sum(a.clicks) AS clicks,
 sum(a.atbs) AS atbs,sum(a.shks) AS orders,
 sum(a.cpm::numeric) AS cpm_sum,count(*) AS cpm_count
FROM public.ad_campaign_daily a JOIN scope s USING(spreadsheet_id)
JOIN catalog c ON c.cabinet_id=s.cabinet_id AND c.nm_id=a.nm_id
WHERE {where} AND a.report_date BETWEEN ${start} AND ${end}
GROUP BY c.cabinet_id,c.nm_id,c.vendor_code,c.brand,c.subject,a.report_date,lower(a.advert_type)
ORDER BY c.cabinet_id,c.nm_id,a.report_date LIMIT ${end+1}
""", *params, max_rows + 1)
            if len(ads) + len(rows) > max_rows:
                raise ApiError(422, "VALIDATION_ERROR", "Report is too large; narrow the filters.")
            by_key = {(r["cabinet_id"], r["nm_id"], r["day"]): r for r in rows}
            for ad in ads:
                key = (ad["cabinet_id"], ad["nm_id"], ad["day"])
                row = by_key.setdefault(key, {k: ad[k] for k in ("cabinet_id", "nm_id", "vendor_code", "brand", "subject", "day")})
                row.setdefault("ads", []).append(dict(ad))
            # One repeatable-read transaction captures all datasets for this report.
            version = await conn.fetchval("SELECT txid_current_snapshot()::text")
        return list(by_key.values()), coverage, version
