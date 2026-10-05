"""Explicit, bounded WB read-only probe. No scheduler/DB imports or secret output."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import time

import httpx
from dotenv import dotenv_values


def payload(token):
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


class Probe:
    def __init__(self, env_file, report, cadence=False):
        values = dotenv_values(env_file)
        seller, secret = values.get("WB_SELLER_TOKEN", ""), values.get("WB_SERVICE_TOKEN", "")
        if not seller or not secret:
            raise ValueError("Both credentials required")
        claims, service = payload(seller), payload(secret)
        if claims.get("acc") != 1 or claims.get("t") or not service.get("asid"):
            raise ValueError("Expected Basic production token and service secret")
        if min(claims.get("exp", 0), service.get("exp", 0)) <= time.time():
            raise ValueError("Expired credentials")
        self.client = httpx.Client(headers={"Authorization": "Bearer " + seller,
            "X-Client-Secret": secret, "User-Agent": "PrimeSeller/1.0 (read-only diagnostic)"},
            timeout=90, follow_redirects=False, trust_env=False)
        self.ready = {}
        self.cadence = cadence
        self.cadence_checked = set()
        self.report = Path(report)
        self.results = []

    def record(self, value):
        self.results.append(value)
        self.report.write_text(json.dumps(self.results, indent=2), encoding="utf-8")
        print(json.dumps(value), flush=True)

    def call(self, host, path, gap, method="GET", **kwargs):
        key = re.sub(r"/tasks/[^/]+/", "/tasks/{id}/", path)
        key = re.sub(r"/stocks/\d+$", "/stocks/{id}", key)
        wait = self.ready.get(key, 0) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        started = time.monotonic()
        response = self.client.request(method, "https://" + host + ".wildberries.ru" + path, **kwargs)
        # Extra margin, measured from completion, avoids boundary rounding.
        margin = .05 if gap < 1 else 1
        self.ready[key] = time.monotonic() + gap + margin
        entry = {"method": method, "path": key, "http": response.status_code,
            "at": datetime.now(timezone.utc).isoformat(), "seconds": round(time.monotonic() - started, 2),
            "headers": {k: v for k, v in response.headers.items()
                        if k.lower().startswith("x-ratelimit-") or k.lower() in {"retry-after", "x-request-id"}}}
        if response.status_code != 200:
            self.record(entry)
            # Never retry 429 or an authentication/payment error in the probe.
            raise RuntimeError("HTTP check failed; see redacted report")
        data = response.json()
        entry["json_kind"] = type(data).__name__
        self.record(entry)
        # Two samples per fast method, not a burst/stress or quota exhaustion test.
        if self.cadence and gap < 60 and key not in self.cadence_checked and not key.endswith("/status"):
            self.cadence_checked.add(key)
            self.call(host, path, gap, method, **kwargs)
        return data

    def run(self, rounds):
        day = (datetime.now(timezone(timedelta(hours=3))) - timedelta(days=1)).date().isoformat()
        for _ in range(rounds):
            self.call("common-api", "/api/v1/seller-info", 60)
            self.call("statistics-api", "/api/v1/supplier/orders", 60, params={"dateFrom": day, "flag": 1})
            self.call("statistics-api", "/api/v1/supplier/sales", 60, params={"dateFrom": day, "flag": 1})
            self.call("seller-analytics-api", "/api/analytics/v3/sales-funnel/products", 20, "POST",
                      json={"selectedPeriod": {"start": day, "end": day}, "limit": 1, "offset": 0, "nmIds": []})
            adverts = self.call("advert-api", "/adv/v1/promotion/count", .2)
            ids = [str(x["advertId"]) for group in adverts.get("adverts", [])
                   if group.get("status") in {7, 9, 11} for x in group.get("advert_list", [])][:1]
            if ids:
                self.call("advert-api", "/api/advert/v2/adverts", .2, params={"ids": ",".join(ids)})
                self.call("advert-api", "/adv/v3/fullstats", 20,
                          params={"ids": ",".join(ids), "beginDate": day, "endDate": day})
            else:
                self.record({"skipped": "adverts/fullstats", "reason": "no eligible campaign"})
            self.call("finance-api", "/api/finance/v1/sales-reports/detailed", 60, "POST",
                      json={"dateFrom": day, "dateTo": day, "limit": 1, "rrdId": 0,
                            "period": "daily", "fields": ["rrdId", "nmId"]})
            barcode = None
            for kind in ("warehouse_remains", "paid_storage"):
                params = {"locale": "ru", "groupByNm": "true", "groupByBarcode": "true"} if kind == "warehouse_remains" else {"dateFrom": day, "dateTo": day}
                task = self.call("seller-analytics-api", "/api/v1/" + kind, 60, params=params)
                task_id = task.get("data", {}).get("taskId")
                if not task_id:
                    raise RuntimeError("No report task ID")
                base = "/api/v1/" + kind + "/tasks/" + task_id
                done = False
                for poll in range(4):
                    state = self.call("seller-analytics-api", base + "/status", 5)
                    if state.get("data", {}).get("status") == "done":
                        done = True
                        break
                if not done:
                    self.record({"skipped": kind + "/download", "reason": "report not ready within bounded polling"})
                    continue
                rows = self.call("seller-analytics-api", base + "/download", 60)
                if kind == "warehouse_remains" and isinstance(rows, list):
                    barcode = next((str(row["barcode"]) for row in rows if row.get("barcode")), None)
            self.call("feedbacks-api", "/api/v1/feedbacks", 1 / 3,
                      params={"isAnswered": "false", "take": 1, "skip": 0})
            # Tariffs are low-frequency reference data, not a throughput test.
            for kind in ("box", "pallet", "commission", "return"):
                params = {"locale": "ru"} if kind == "commission" else {"date": day}
                self.call("common-api", "/api/v1/tariffs/" + kind, 60, params=params)
            warehouses = self.call("marketplace-api", "/api/v3/warehouses", .4)
            warehouse = next((x["id"] for x in warehouses if not x.get("isDeleting") and not x.get("isProcessing")), None)
            if warehouse and barcode:
                self.call("marketplace-api", "/api/v3/stocks/" + str(warehouse), .4, "POST", json={"skus": [barcode]})
            else:
                self.record({"skipped": "FBS stocks", "reason": "no warehouse or barcode"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--rounds", type=int, choices=[1, 2], default=2)
    parser.add_argument("--cadence", action="store_true", help="Two bounded samples near fast-method intervals")
    args = parser.parse_args()
    probe = None
    try:
        if Path(args.report).exists():
            raise ValueError("Refusing to overwrite an existing report")
        probe = Probe(args.env_file, args.report, args.cadence)
        probe.run(args.rounds)
    except Exception as error:
        print(json.dumps({"stopped": type(error).__name__, "details": "suppressed; see redacted report"}), flush=True)
        raise SystemExit(1) from None
    finally:
        if probe:
            probe.client.close()
