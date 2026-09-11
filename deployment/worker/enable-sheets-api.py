"""Run as root on RU after installing the HTTPS Grafana virtual host."""
from pathlib import Path
import os
import shutil
import subprocess
from dotenv import set_key

site = Path('/etc/nginx/sites-enabled/wb-monitoring').resolve()
original = site.read_text()
include = '    include /etc/nginx/snippets/wb-sheets-api.conf;\n'
shutil.copyfile('/opt/wbstatistic/deployment/worker/sheets-api.nginx.conf',
                '/etc/nginx/snippets/wb-sheets-api.conf')
if include not in original:
    marker = '    listen 443 ssl;\n'
    if original.count(marker) != 1:
        raise SystemExit('Unexpected virtual host; refusing to edit')
    site.write_text(original.replace(marker, marker + include))
try:
    subprocess.run(['nginx', '-t'], check=True)
except Exception:
    site.write_text(original)
    raise
subprocess.run(['systemctl', 'reload', 'nginx'], check=True)
env = Path('/opt/wbstatistic/sheetsStatistic/.env')
metadata = env.stat()
try:
    set_key(str(env), 'SHEETS_API_BASE_URL', 'https://77.91.115.226/sheets-api')
finally:
    os.chown(env, metadata.st_uid, metadata.st_gid)
    os.chmod(env, metadata.st_mode & 0o777)
print('HTTPS sheet API enabled. Restart worker to apply its public URL.')
