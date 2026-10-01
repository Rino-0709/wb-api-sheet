"""Add one reviewed nginx include after localhost health passes; rollback on failure."""
import shutil
import socket
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def main():
    if socket.gethostname() != "31562.example.ru":
        raise SystemExit("Unexpected host")
    with urllib.request.urlopen("http://127.0.0.1:8011/api/web/v1/health", timeout=15) as response:
        if response.status != 200:
            raise SystemExit("Web API not healthy")
    config = Path("/etc/nginx/sites-available/primeseller-api")
    content = config.read_text()
    marker = "    include /etc/nginx/snippets/wb-sheets-api.conf;"
    addition = "    include /etc/nginx/snippets/primeseller-web-api.conf;"
    if content.count(marker) != 1 or "server_name api.primeseller.ru;" not in content:
        raise SystemExit("Unexpected nginx configuration; review manually")
    if addition in content:
        raise SystemExit("Route already installed")
    backup = Path("/root/primeseller-api-before-web-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".conf")
    shutil.copy2(config, backup)
    config.write_text(content.replace(marker, marker + "\n" + addition))
    try:
        subprocess.run(["nginx", "-t"], check=True)
        subprocess.run(["systemctl", "reload", "nginx"], check=True)
    except BaseException:
        shutil.copy2(backup, config)
        subprocess.run(["nginx", "-t"], check=True)
        subprocess.run(["systemctl", "reload", "nginx"], check=True)
        raise
    print("Web route activated. Backup:", backup)


if __name__ == "__main__":
    main()
