"""Collect fixed service metrics over a restricted, pinned SSH connection."""
import os
from pathlib import Path
import subprocess


if __name__ == "__main__":
    try:
        result = subprocess.run(["ssh", "-T", "-i", "/root/wb-monitoring/key",
                             "-o", "UserKnownHostsFile=/root/wb-monitoring/known_hosts",
                             "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
                             "-o", "ConnectTimeout=8", "wbmetrics@193.109.69.88"],
                            capture_output=True, text=True, timeout=25)
        output = result.stdout if result.returncode == 0 else ""
    except subprocess.TimeoutExpired:
        output = ""
    if not output or not all(line.startswith("wb_remote_bot_") for line in output.splitlines()):
        output = "".join(f'wb_remote_bot_scrape_success{{service="{service}"}} 0\n'
                         f'wb_remote_bot_up{{service="{service}"}} 0\n'
                         for service in ("wb-client-bot", "wb-admin-bot"))
    target = Path("/var/lib/node_exporter/textfile_collector/wb_bots.prom")
    temporary = target.with_suffix(".tmp")
    temporary.write_text(output)
    temporary.chmod(0o644)
    os.replace(temporary, target)
