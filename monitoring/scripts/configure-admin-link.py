"""Apply the monitoring URL on the bot host after HTTPS has been verified."""
import grp
import os
from dotenv import set_key

if __name__ == "__main__":
    path = "/opt/wbstatistic/adminTelegramBot/.env"
    set_key(path, "GRAFANA_URL", "https://77.91.115.226/d/wbstatistic-overview/")
    os.chown(path, 0, grp.getgrnam("wbadmin").gr_gid)
    os.chmod(path, 0o640)
    print("Admin Grafana link configured; no credentials included")
