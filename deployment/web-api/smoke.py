"""Read-only real DB/API smoke; root on the target host. Prints no credentials."""
import asyncio
import json
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import sys
import urllib.error
import urllib.request

import asyncpg

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8011/api/web/v1"
if BASE not in {"http://127.0.0.1:8011/api/web/v1", "https://api.primeseller.ru/api/web/v1"}:
    raise SystemExit("Unexpected destination; refusing to send credentials")


def request(path, token=None, body=None, expected=200):
    headers = {"Content-Type": "application/json", "Origin": "https://pilot-client.example"}
    if token:
        headers["Authorization"] = "Bearer " + token
    query = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        response = urllib.request.urlopen(query, timeout=60)
    except urllib.error.HTTPError as error:
        response = error
    result = json.loads(response.read())
    if response.status != expected:
        raise RuntimeError(f"API status {response.status}, expected {expected}; request_id=" + result.get("error", {}).get("request_id", "unknown"))
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    return result.get("data", result)


async def main():
    accounts = json.loads(Path("/root/primeseller-web-pilot-access.json").read_text())["accounts"]
    env = dict(line.split("=", 1) for line in Path("/etc/primeseller-web/web-api.env").read_text().splitlines() if line)
    conn = await asyncpg.connect(env["WEB_API_DATABASE_URL"], command_timeout=12)
    try:
        assert await conn.fetchval("SHOW default_transaction_read_only") == "on"
        assert not await conn.fetchval("SELECT has_column_privilege(current_user,'public.user_sheets','wb_api_key_encrypted','SELECT')")
        for table in ["user_sheets", "funnel_daily", "ad_campaign_daily", "warehouse_snapshot", "finance_detailed_daily"]:
            for privilege in ["INSERT", "UPDATE", "DELETE", "TRUNCATE"]:
                assert not await conn.fetchval("SELECT has_table_privilege(current_user,$1,$2)", "public." + table, privilege)
        request("/health")
        request("/organizations", expected=401)
        for account in accounts:
            token = account["token"]
            root = "/organizations/" + account["organization_id"]
            me = request("/auth/me", token)
            assert me["organization_ids"] == [account["organization_id"]]
            cabinets = request(root + "/cabinets", token)["items"]
            assert [c["id"] for c in cabinets] == account["cabinet_ids"]
            other = next((a for a in accounts if a != account), None)
            request("/organizations/" + (other["organization_id"] if other else "org_forbidden") + "/cabinets", token, expected=404)
            denied_cabinet = other["cabinet_ids"][0] if other else "cab_1"
            assert denied_cabinet not in account["cabinet_ids"]
            request(root + "/cabinets/" + denied_cabinet, token, expected=404)
            assert me["expires_at"] == account["expires_at"]
            for cabinet in cabinets:
                path = root + "/cabinets/" + cabinet["id"]
                products = request(path + "/products?limit=2", token)
                if products["items"]:
                    request(path + "/products/" + products["items"][0]["id"], token)
                if products["next_cursor"]:
                    request(path + "/products?limit=2&cursor=" + products["next_cursor"], token)
                for facet in ["brand", "category", "product"]:
                    options = request(root + "/filter-options", token, {"cabinet_ids": [cabinet["id"]], "facet": facet})
                    if options["items"] and facet != "product":
                        request(path + "/products?" + facet + "_ids=" + options["items"][0]["id"], token)
                coverage = request(path + "/sync-status", token)["datasets"]
                day = next((d["available_to"] for d in coverage if d["dataset"] == "funnel" and d["available_to"]), None)
                if not day:
                    print(cabinet["id"], "catalog ok; no funnel observations to compare")
                    continue
                report = request(root + "/reports", token, {
                    "cabinet_ids": [cabinet["id"]], "kind": "rnp", "period": {"date_from": day, "date_to": day},
                    "metric_codes": ["orders_qty", "orders_amount", "buyout_ratio", "spp_ratio", "ad_spend_all", "operational_profit"],
                })
                report_path = root + "/reports/" + report["id"]
                cells = request(report_path + "/summary", token)["cells"]
                request(report_path + "/rows?limit=2&sort=orders_amount&direction=desc", token)
                request(report_path + "/series", token)
                if other:
                    request("/organizations/" + other["organization_id"] + "/reports/" + report["id"], other["token"], expected=404)
                raw = await conn.fetchrow("""
                    SELECT sum(f.order_count) AS qty, sum(f.order_sum::numeric) AS amount
                    FROM public.funnel_daily f JOIN public.user_sheets s USING(spreadsheet_id)
                    WHERE s.id=$1 AND f.report_date=$2 AND f.nm_id>0
                """, int(cabinet["id"].split("_")[1]), date.fromisoformat(day))
                assert cells["orders_qty"]["value"] == raw["qty"]
                assert Decimal(cells["orders_amount"]["value"]) == raw["amount"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                assert cells["operational_profit"]["value"] is None
                print(cabinet["id"], "catalog/facets/report/SQL totals/isolation: OK", "products:", products["total"], "date:", day)
        print("Read-only privileges and configured access scopes: OK")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
