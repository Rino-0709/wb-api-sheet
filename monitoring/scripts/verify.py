"""Read-only deployed monitoring checks, using the worker venv for dotenv."""
import base64
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from dotenv import dotenv_values


if __name__ == "__main__":
    config = dotenv_values("/opt/wbstatistic/monitoring/.env")
    root = config["GRAFANA_ROOT_URL"].rstrip("/")
    try:
        urlopen(root + "/api/search", timeout=10)
        raise RuntimeError("Anonymous access unexpectedly enabled")
    except HTTPError as error:
        assert error.code == 401
    credentials = base64.b64encode((config["GRAFANA_ADMIN_USER"] + ":" + config["GRAFANA_ADMIN_PASSWORD"]).encode()).decode()
    request = Request(root + "/api/dashboards/uid/wbstatistic-overview", headers={"Authorization": "Basic " + credentials})
    with urlopen(request, timeout=10) as response:
        print("Dashboard:", json.load(response)["dashboard"]["title"])
    with urlopen("http://127.0.0.1:9090/api/v1/targets", timeout=10) as response:
        targets = json.load(response)["data"]["activeTargets"]
    for target in targets:
        print(target["labels"]["job"], target["health"], target.get("lastError", ""))
    assert len(targets) == 5 and all(t["health"] == "up" for t in targets)
    for metric in ("pg_up", "wb_remote_bot_up"):
        with urlopen("http://127.0.0.1:9090/api/v1/query?query=" + metric, timeout=10) as response:
            values = json.load(response)["data"]["result"]
        assert values and all(float(v["value"][1]) == 1 for v in values)
        if metric == "wb_remote_bot_up":
            assert len(values) == 2
        print(metric, "OK")
    print("Anonymous access denied; HTTPS certificate verified by the client")
