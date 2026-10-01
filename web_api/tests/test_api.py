import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from web_api.app import BASE, create_app
from web_api.config import Settings
from web_api.errors import ApiError
from web_api.metrics import values
from web_api.repository import catalog_filter, option_id, option_name, product_id
from web_api.schemas import Filters
from web_api.security import CursorCodec, RateLimiter

NOW = datetime.now(timezone.utc)
TOKEN = "test-pilot-token-" + "x" * 32
OTHER_TOKEN = "test-other-token-" + "y" * 32
ORG = BASE + "/organizations/org_test"
CAB = ORG + "/cabinets/cab_1"


def observation(nm=10, day=date(2026, 9, 1), orders=10, amount="1000.00"):
    return {"cabinet_id": 1, "nm_id": nm, "vendor_code": f"SKU-{nm}", "brand": "Brand", "subject": "Shoes",
            "day": day, "order_count": orders, "order_sum": Decimal(amount), "open_count": 100,
            "cart_count": 20, "buyout_count": 8, "buyout_sum": Decimal("800.00"), "cancel_count": 1,
            "spp_discount": Decimal("15"), "spp_price": Decimal("85")}


class FakeRepository:
    def __init__(self):
        self.raw = [observation(), observation(11, orders=20, amount="3000.00")]
        self.calls = 0
        self.allow_cabinets = True

    async def start(self):
        pass

    async def close(self):
        pass

    async def health(self):
        pass

    async def cabinets(self, grant):
        self.calls += 1
        if not self.allow_cabinets:
            return []
        return [{"id": cid, "cabinet_name": f"Cabinet {cid}", "telegram_id": grant.owner_telegram_id,
                 "seller_sid": f"seller-{cid}", "spreadsheet_id": f"sheet-{cid}", "spreadsheet_url": None,
                 "client_id": cid, "is_active": True, "created_at": NOW, "updated_at": NOW}
                for cid in grant.cabinet_ids]

    async def coverage(self, cabinets):
        return []

    async def catalog(self, cabinets, filters, limit, offset, sort="seller_article", direction="asc"):
        ids = {c["id"] for c in cabinets}
        catalog_filter(filters, list(ids), [[], []])
        rows = [{**r, "created_at": NOW, "updated_at": NOW} for r in self.raw
                if r["cabinet_id"] in ids and (not filters.product_ids or product_id(r["cabinet_id"], r["nm_id"]) in filters.product_ids)]
        return rows[offset:offset + limit], len(rows)

    async def facets(self, cabinets, filters, kind, search, limit, offset):
        return [{"id": option_id(kind, "Brand"), "label": "Brand"}], 1

    async def report_data(self, cabinets, filters, period, max_rows):
        self.calls += 1
        catalog_filter(filters, [c["id"] for c in cabinets], [[], []])
        return [dict(row) for row in self.raw], [], "snapshot-test"


@pytest.fixture
def pilot(tmp_path):
    path = tmp_path / "grants.json"
    def grant(token, org, owner, cabinets):
        return {"token_sha256": hashlib.sha256(token.encode()).hexdigest(), "organization_id": org,
                "organization_name": "Test organization", "user_id": f"user_{owner}", "display_name": "Tester",
                "owner_telegram_id": owner, "cabinet_ids": cabinets, "expires_at": (NOW + timedelta(days=1)).isoformat()}
    path.write_text(json.dumps({"grants": [grant(TOKEN, "org_test", 1, [1]), grant(OTHER_TOKEN, "org_other", 2, [2])]}), encoding="utf-8")
    repo = FakeRepository()
    settings = Settings("postgresql://unused", path, "c" * 40)
    app = create_app(settings, repo)
    with TestClient(app, raise_server_exceptions=True) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        yield client, repo, path, app


def create_report(client, **kwargs):
    body = {"kind": "rnp", "cabinet_ids": ["cab_1"], "period": {"date_from": "2026-09-01", "date_to": "2026-09-03"},
            "metric_codes": ["orders_qty", "orders_amount", "buyout_ratio", "operational_profit"], **kwargs}
    return client.post(ORG + "/reports", json=body)


def test_public_docs_and_meta_but_private_business_data(pilot):
    client, repo, _, _ = pilot
    client.headers.pop("Authorization")
    assert client.get(BASE + "/meta").json()["data"]["cookies"] is False
    assert client.get(BASE + "/docs").status_code == 200
    assert client.get(BASE + "/openapi.json").status_code == 200
    result = client.get(ORG + "/cabinets")
    assert result.status_code == 401
    assert result.json()["error"]["code"] == "AUTH_REQUIRED"
    assert repo.calls == 0


def test_cors_all_origins_requires_explicit_bearer_and_no_cookie_credentials(pilot):
    client, _, _, _ = pilot
    result = client.options(ORG + "/reports", headers={"Origin": "https://test.example", "Access-Control-Request-Method": "POST",
                                                     "Access-Control-Request-Headers": "authorization,content-type"})
    assert result.status_code == 200
    assert result.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in result.headers
    assert "Authorization" in result.headers["access-control-allow-headers"]
    result = client.get(ORG + "/cabinets", headers={"Origin": "https://test.example"})
    assert result.status_code == 200
    assert result.headers["access-control-allow-origin"] == "*"


def test_owner_and_cabinet_isolation(pilot):
    client, repo, _, _ = pilot
    assert client.get(BASE + "/organizations/org_other/cabinets").status_code == 404
    assert client.get(BASE + "/organizations/чужой/cabinets").status_code == 404
    assert client.get(ORG + "/cabinets/cab_2/products").status_code == 404
    assert client.get(CAB + "/products/prd_2_10").status_code == 404
    assert create_report(client, cabinet_ids=["cab_2"]).status_code == 404


def test_report_snapshot_is_scoped_immutable_and_revocable(pilot):
    client, repo, _, _ = pilot
    result = create_report(client)
    assert result.status_code == 200, result.text
    report_id = result.json()["data"]["id"]
    url = ORG + f"/reports/{report_id}/summary"
    first = client.get(url).json()["data"]
    assert first["cells"]["orders_qty"]["value"] == 30
    assert first["cells"]["orders_amount"]["value"] == "4000.00"
    assert first["cells"]["operational_profit"]["value"] is None
    repo.raw[0]["order_count"] = 999
    assert client.get(url).json()["data"] == first
    other_url = BASE + f"/organizations/org_other/reports/{report_id}"
    assert client.get(other_url, headers={"Authorization": f"Bearer {OTHER_TOKEN}"}).status_code == 404
    repo.allow_cabinets = False
    assert client.get(url).status_code == 404


def test_cursor_pagination_and_scope(pilot):
    client, _, _, _ = pilot
    first = client.get(CAB + "/products?limit=1").json()["data"]
    assert first["total"] == 2
    second = client.get(CAB + "/products", params={"limit": 1, "cursor": first["next_cursor"]}).json()["data"]
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert second["next_cursor"] is None
    bad = client.get(CAB + "/products", params={"search": "changed", "cursor": first["next_cursor"]})
    assert bad.status_code == 400


def test_report_rows_series_sort_and_metrics(pilot):
    client, _, _, _ = pilot
    report_id = create_report(client).json()["data"]["id"]
    url = ORG + f"/reports/{report_id}"
    first = client.get(url + "/rows", params={"limit": 1, "sort": "orders_amount", "direction": "desc"}).json()["data"]
    assert first["items"][0]["cells"]["orders_amount"]["value"] == "3000.00"
    assert first["next_cursor"] is not None
    series = client.get(url + "/series").json()["data"]["items"]
    assert len(series) == 3
    assert series[1]["cells"]["orders_qty"]["value"] is None
    assert series[1]["cells"]["orders_qty"]["status"] == "missing"
    assert client.get(url + "/rows", params={"metric_codes": "not_in_snapshot"}).status_code == 422


@pytest.mark.parametrize("change", [
    {"period": {"date_from": "2026-09-20", "date_to": "2026-09-01"}},
    {"period": {"date_from": "2024-01-01", "date_to": "2026-01-01"}},
    {"extra_field": "no"}, {"metric_codes": ["made_up_profit"]}, {"metric_codes": ["orders_qty", "orders_qty"]},
    {"cabinet_ids": ["cab_1", "cab_1"]},
])
def test_invalid_reports_fail_without_fake_success(pilot, change):
    client, _, _, _ = pilot
    assert create_report(client, **change).status_code == 422


def test_unsupported_features_and_writes(pilot):
    client, _, _, _ = pilot
    assert client.patch(CAB + "/products/prd_1_10", json={"active": False}).status_code == 503
    assert create_report(client, filters={"group_ids": ["group_fake"]}).status_code == 503
    assert create_report(client, comparison_period={"date_from": "2026-08-01", "date_to": "2026-08-03"}).status_code == 503
    assert client.post(CAB + "/sync-requests", json={}).status_code == 503
    assert client.post(CAB + "/sync-requests", json={}).json()["error"]["retryable"] is False


def test_grant_expiration_and_live_revocation(pilot):
    client, _, path, _ = pilot
    data = json.loads(path.read_text())
    data["grants"][0]["expires_at"] = (NOW - timedelta(seconds=1)).isoformat()
    path.write_text(json.dumps(data))
    assert client.get(BASE + "/auth/me").json()["error"]["code"] == "SESSION_EXPIRED"
    path.write_text('{"grants": []}')
    assert client.get(BASE + "/auth/me").status_code == 401


def test_non_expiring_grant_remains_scoped_and_revocable(pilot):
    client, _, path, _ = pilot
    data = json.loads(path.read_text())
    data["grants"] = [data["grants"][0]]
    data["grants"][0]["expires_at"] = None
    path.write_text(json.dumps(data))
    assert client.get(BASE + "/auth/me").json()["data"]["expires_at"] is None
    assert client.get(ORG + "/access").json()["data"]["entitlements"][0]["valid_until"] is None
    assert client.get(ORG + "/cabinets/cab_2").status_code == 404
    assert create_report(client, cabinet_ids=["cab_2"]).status_code == 404
    assert client.get(BASE + "/auth/me", headers={"Authorization": f"Bearer {OTHER_TOKEN}"}).status_code == 401
    path.write_text('{"grants": []}')
    assert client.get(BASE + "/auth/me").status_code == 401


@pytest.mark.parametrize("invalid", ["missing", "naive"])
def test_expiry_must_be_explicit_and_timezone_aware(pilot, invalid):
    client, _, path, _ = pilot
    data = json.loads(path.read_text())
    if invalid == "missing":
        del data["grants"][0]["expires_at"]
    else:
        data["grants"][0]["expires_at"] = "2030-01-01T00:00:00"
    path.write_text(json.dumps(data))
    assert client.get(BASE + "/auth/me").status_code == 503


def test_error_envelope_never_contains_raw_input_or_secrets(pilot):
    client, _, _, _ = pilot
    response = client.post(ORG + "/reports", content='{"secret":"DO_NOT_ECHO", bad', headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert "DO_NOT_ECHO" not in response.text
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    assert response.headers["cache-control"] == "no-store"


def test_payload_and_media_limits(pilot):
    client, _, _, _ = pilot
    assert client.post(ORG + "/reports", content=b"x" * 131073, headers={"Content-Type": "application/json"}).status_code == 413
    assert client.post(ORG + "/reports", content="plain text", headers={"Content-Type": "text/plain"}).status_code == 415


def test_catalog_rejects_ignored_filters_and_oversized_lists(pilot):
    client, _, _, _ = pilot
    assert client.get(CAB + "/products?active=true").status_code == 422
    assert client.get(CAB + "/products", params=[("product_ids", "prd_1_10")] * 101).status_code == 422


def test_metric_semantics_and_decimal_precision():
    rows = [observation(orders=3, amount="90071992547409.01"), observation(11, orders=7, amount="0.01")]
    cells = values(rows, ["orders_amount", "average_order_value", "buyout_ratio", "current_unit_cost"])
    assert cells["orders_amount"].value == "90071992547409.02"
    assert cells["average_order_value"].value == "9007199254740.90"
    assert cells["buyout_ratio"].value == "1.600000"
    assert cells["current_unit_cost"].value is None
    assert values([observation(orders=0)], ["buyout_ratio"])["buyout_ratio"].reason == "zero_denominator"


def test_ad_spend_and_bid_are_not_effective_cpm():
    row = observation()
    row["ads"] = [{"ad_type": "manual", "spend": Decimal("123.45"), "views": 1000,
                   "clicks": 10, "atbs": 4, "orders": 2, "cpm_sum": Decimal("900"), "cpm_count": 3}]
    cells = values([row], ["ad_spend_all", "ad_spend_manual", "ad_cpm_bid_all", "ad_ecpm_all", "ad_cpc_all"])
    assert cells["ad_spend_all"].value == cells["ad_spend_manual"].value == "123.45"
    assert cells["ad_cpm_bid_all"].value == "300.00"
    assert cells["ad_ecpm_all"].value == "123.45"
    assert cells["ad_cpc_all"].value == "12.35"


def test_no_observations_is_not_zero():
    assert values([], ["orders_qty"])["orders_qty"].value is None
    assert values([observation(orders=0)], ["orders_qty"])["orders_qty"].value == 0


def test_ad_only_metrics_do_not_require_funnel_observations():
    cells = values([{"ads": [{"ad_type": "manual", "spend": Decimal("20"), "views": 1000,
                              "clicks": 10, "atbs": 3, "orders": 2, "cpm_sum": 200, "cpm_count": 1}]}],
                   ["ad_cpo", "ad_ecpm_all", "drr_orders"])
    assert cells["ad_cpo"].value == "10.00"
    assert cells["ad_ecpm_all"].value == "20.00"
    assert cells["drr_orders"].value is None


def test_expired_or_restarted_report_has_recoverable_error(pilot):
    client, _, _, app = pilot
    report = create_report(client).json()["data"]
    app.state.reports.cache[report["id"]].report.expires_at = NOW - timedelta(seconds=1)
    response = client.get(ORG + "/reports/" + report["id"])
    assert response.status_code == 410
    assert response.json()["error"]["code"] == "REPORT_EXPIRED"
    assert app.state.reports.cache_bytes == 0


def test_cursor_tampering_and_filter_binding():
    codec = CursorCodec("test")
    cursor = codec.encode(50, ["org", "filter"])
    assert codec.decode(cursor, ["org", "filter"]) == 50
    for invalid in ["not-a-cursor", cursor[:-1] + ("0" if cursor[-1] != "0" else "1")]:
        with pytest.raises(ApiError):
            codec.decode(invalid, ["org", "filter"])
    with pytest.raises(ApiError):
        codec.decode(cursor, ["other-org", "filter"])


def test_rate_limit_is_bounded_and_retry_after_present():
    limiter = RateLimiter(capacity=2)
    limiter.check("one", 1)
    with pytest.raises(ApiError) as info:
        limiter.check("one", 1)
    assert info.value.status == 429
    assert info.value.retry_after >= 1
    limiter.check("two", 1)
    limiter.check("three", 1)
    assert len(limiter.buckets) == 2


def test_sql_values_are_bound_and_unknown_scope_is_rejected():
    parameters = [[], [1]]
    query = catalog_filter(Filters(search="x' OR 1=1 --", brand_ids=[option_id("brand", "name")]), [1], parameters)
    assert "1=1" not in query
    assert parameters[-1] == "%x' OR 1=1 --%"
    assert option_name("brand", option_id("brand", "Бренд")) == "Бренд"
    with pytest.raises(ApiError):
        catalog_filter(Filters(product_ids=["prd_2_100"]), [1], [[], []])
