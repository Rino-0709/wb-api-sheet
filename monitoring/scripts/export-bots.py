"""Forced SSH command exposing only fixed bot service health/resource counters."""
import subprocess
import time


if __name__ == "__main__":
    for service in ("wb-client-bot", "wb-admin-bot"):
        result = subprocess.run(["systemctl", "show", service, "-p", "ActiveState",
                                 "-p", "MemoryCurrent", "-p", "CPUUsageNSec"],
                                check=True, capture_output=True, text=True, timeout=5)
        values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        labels = f'service="{service}",host="193.109.69.88",groupname="{service}"'
        print(f'wb_remote_bot_up{{{labels}}} {int(values.get("ActiveState") == "active")}')
        print(f'wb_remote_bot_scrape_success{{{labels}}} 1')
        for source, metric, scale in (("MemoryCurrent", "memory_bytes", 1),
                                      ("CPUUsageNSec", "cpu_seconds_total", 1e9)):
            value = values.get(source, "")
            if value.isdigit():
                print(f'wb_remote_bot_{metric}{{{labels}}} {int(value) / scale}')
    print(f"wb_remote_bot_scrape_timestamp_seconds {time.time()}")
