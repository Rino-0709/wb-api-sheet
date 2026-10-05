"""Deploy the reviewed WB service-limits patch to the approved worker only.

Default is a read-only hash inspection. --apply explicitly installs the patch.
Only WB_SERVICE_TOKEN is transferred from the local credential file, over SSH stdin.
No seller credentials, DB migrations, quota resets or bot changes are performed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from dotenv import dotenv_values


BASE = "6e3caf306aa14e635a8136d600f9f7f35ebf4166"
RELEASE = "a173081528d16116df6e234d5aa2c77b735882b6"
HOST = "77.91.115.226"
FILES = (
    "config.py", "services/backfill_coordinator.py", "services/scheduler.py",
    "services/storage/finance_detailed_sync.py", "services/wildberries/access.py",
    "services/wildberries/client.py", "services/wildberries/finance.py",
    "services/wildberries/paid_storage.py", "services/wildberries/request_budget.py",
    "services/wildberries/warehouse_remains.py",
)

# This program is executed by the existing worker venv, not by a second worker.
REMOTE = r'''
import base64, hashlib, json, os, pwd, shutil, socket, stat, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen
from dotenv import set_key, dotenv_values

ROOT = Path('/opt/wbstatistic/sheetsStatistic')
UNIT = 'wb-sheets-worker.service'
PYTHON = str(ROOT / '.venv/bin/python')
payload = json.load(sys.stdin)
stage = 'inspect'
backup = None
stopped = False
installed = False

def digest(data):
    return hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()

def systemctl(*args):
    return subprocess.run(['systemctl', *args], check=True, capture_output=True,
                          text=True, timeout=120).stdout.strip()

def restore():
    systemctl('stop', UNIT)
    for name, metadata in manifest['files'].items():
        target = ROOT / name
        if metadata is None:
            if target.exists():
                target.unlink()
        else:
            shutil.copy2(backup / name, target)
            os.chown(target, metadata['uid'], metadata['gid'])
            os.chmod(target, metadata['mode'])
    systemctl('start', UNIT)

def health():
    for attempt in range(30):
        try:
            with urlopen('http://127.0.0.1:8000/health', timeout=2) as response:
                if json.load(response).get('status') == 'ok':
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False

try:
    assert socket.gethostname() == '31562.example.ru', 'Unexpected host'
    assert systemctl('show', UNIT, '-p', 'WorkingDirectory', '--value') == str(ROOT)
    assert systemctl('is-active', UNIT) == 'active'
    assert set(payload['files']) == {
        'config.py', 'services/backfill_coordinator.py', 'services/scheduler.py',
        'services/storage/finance_detailed_sync.py', 'services/wildberries/access.py',
        'services/wildberries/client.py', 'services/wildberries/finance.py',
        'services/wildberries/paid_storage.py', 'services/wildberries/request_budget.py',
        'services/wildberries/warehouse_remains.py',
    }
    for name, item in payload['files'].items():
        target = ROOT / name
        assert not target.is_symlink()
        actual = digest(target.read_bytes()) if target.exists() else None
        assert actual == item['before'], 'Different server version: ' + name
        assert digest(item['source'].encode()) == item['after']
        compile(item['source'], name, 'exec')
    print(json.dumps({'preflight': 'hashes_match', 'file_count': len(payload['files'])}), flush=True)
    if not payload['apply']:
        sys.exit(0)
    stage = 'validate_secret'
    secret = payload['secret']
    part = secret.split('.')[1]
    claims = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
    assert claims.get('asid') and float(claims['exp']) > time.time() + 86400
    # A long-lived onboarding job can be pending; do not interrupt an actual rebuild.
    check_jobs = subprocess.run(['runuser', '-u', 'postgres', '--', 'psql', '-d',
        'wbstatistic', '-Atc', "SELECT count(*) FROM client_sync_job WHERE status='running' AND job_type <> 'initial_backfill'"],
        check=True, capture_output=True, text=True)
    assert check_jobs.stdout.strip() == '0', 'Wait for primary sync jobs'
    stage = 'backup'
    backup = Path('/root/wbstatistic-releases') / ('service-limits-' + payload['release'][:7] + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    backup.mkdir(parents=True, mode=0o700, exist_ok=False)
    os.chmod(backup, 0o700)
    manifest = {'release': payload['release'], 'created_at': datetime.now(timezone.utc).isoformat(),
                'worker_pid_before': systemctl('show', UNIT, '-p', 'MainPID', '--value'),
                'web_pid_before': systemctl('show', 'primeseller-web-api.service', '-p', 'MainPID', '--value'),
                'files': {}, 'log_offsets': {}}
    for name in [*payload['files'], '.env']:
        source = ROOT / name
        assert not source.is_symlink()
        if not source.exists():
            manifest['files'][name] = None
            continue
        info = source.stat()
        manifest['files'][name] = {'uid': info.st_uid, 'gid': info.st_gid, 'mode': stat.S_IMODE(info.st_mode), 'sha256': digest(source.read_bytes())}
        target = backup / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    for name in [str(ROOT / 'logs/sheets.log'), '/var/log/wbstatistic/sheets-worker.log', '/var/log/wbstatistic/sheets-worker.err.log']:
        if Path(name).exists():
            manifest['log_offsets'][name] = Path(name).stat().st_size
    (backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps({'backup': str(backup)}), flush=True)
    stage = 'stop_worker'
    systemctl('stop', UNIT)
    stopped = True
    stage = 'install'
    installed = True
    group = pwd.getpwnam('wbstatistic').pw_gid
    for name, item in payload['files'].items():
        target = ROOT / name
        tmp = target.with_name(target.name + '.service-release')
        assert not tmp.exists()
        tmp.write_bytes(item['source'].encode())
        os.chown(tmp, 0, group)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    set_key(str(ROOT / '.env'), 'WB_SERVICE_TOKEN', secret, quote_mode='always')
    set_key(str(ROOT / '.env'), 'WB_SERVICE_LIMITS_ENABLED', 'true', quote_mode='always')
    os.chown(ROOT / '.env', 0, group)
    os.chmod(ROOT / '.env', 0o640)
    old_env = dotenv_values(backup / '.env')
    new_env = dotenv_values(ROOT / '.env')
    assert {k:v for k,v in old_env.items() if k not in {'WB_SERVICE_TOKEN','WB_SERVICE_LIMITS_ENABLED'}} == {
        k:v for k,v in new_env.items() if k not in {'WB_SERVICE_TOKEN','WB_SERVICE_LIMITS_ENABLED'}}
    stage = 'validate_installed_runtime'
    # Read-only DB transaction, local auth/profile checks only; no WB/Google calls.
    code = r"""
import asyncio
from sqlalchemy import text
from config import settings
from database.session import get_session
from utils.encryption import decrypt_key
from services.wildberries.request_budget import interval
from services.scheduler import add_backfill_tick_job, scheduler
async def main():
    assert settings.wb_service_limits_enabled
    async with get_session() as db:
        await db.execute(text('SET TRANSACTION READ ONLY'))
        keys = (await db.execute(text('SELECT wb_api_key_encrypted FROM user_sheets WHERE is_active=true'))).scalars().all()
        assert keys
        for key in keys:
            assert interval(decrypt_key(key), '/api/analytics/v3/sales-funnel/products') == 20
    add_backfill_tick_job()
    assert scheduler.get_job('backfill_tick').trigger.interval.total_seconds() == 10
asyncio.run(main())
"""
    check = subprocess.run(['runuser', '-u', 'wbstatistic', '--', PYTHON, '-B', '-c', code],
                           cwd=ROOT, capture_output=True, text=True, timeout=45)
    assert check.returncode == 0, 'Runtime profile check failed (details suppressed)'
    stage = 'start_worker'
    systemctl('start', UNIT)
    assert health(), 'Worker health check failed'
    assert systemctl('show', 'primeseller-web-api.service', '-p', 'MainPID', '--value') == manifest['web_pid_before']
    manifest['deployed_at'] = datetime.now(timezone.utc).isoformat()
    manifest['worker_pid_after'] = systemctl('show', UNIT, '-p', 'MainPID', '--value')
    (backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps({'deployed': True, 'release': payload['release'], 'backup': str(backup),
        'worker_pid': manifest['worker_pid_after'], 'web_pid_unchanged': True, 'health': 'ok'}), flush=True)
except Exception as error:
    result = {'failed_stage': stage, 'error_type': type(error).__name__, 'backup': str(backup) if backup else None}
    if stopped:
        try:
            if installed:
                restore()
            else:
                systemctl('start', UNIT)
            result['rollback_health'] = health()
        except Exception:
            result['rollback_failed'] = True
    print(json.dumps(result), flush=True)
    sys.exit(1)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--secret-file", type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    bundle = {"release": RELEASE, "apply": args.apply, "files": {}}
    for name in FILES:
        path = "sheetsStatistic/" + name
        before = subprocess.run(["git", "show", BASE + ":" + path], cwd=repo, capture_output=True)
        after = subprocess.run(["git", "show", RELEASE + ":" + path], cwd=repo, capture_output=True, check=True).stdout
        bundle["files"][name] = {
            "before": hashlib.sha256(before.stdout.replace(b"\r\n", b"\n")).hexdigest() if before.returncode == 0 else None,
            "after": hashlib.sha256(after.replace(b"\r\n", b"\n")).hexdigest(),
            "source": after.decode("utf-8"),
        }
    if args.apply:
        if not args.secret_file:
            parser.error("--secret-file is required for --apply")
        bundle["secret"] = dotenv_values(args.secret_file).get("WB_SERVICE_TOKEN", "")
        if not bundle["secret"]:
            parser.error("Service secret is missing")
    # Shell quoting for the fixed program, never for credentials.
    import shlex
    command = "/opt/wbstatistic/sheetsStatistic/.venv/bin/python -c " + shlex.quote(REMOTE)
    result = subprocess.run(["ssh", "-i", str(Path.home() / ".ssh/wb_rnp_prod_2026"),
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "root@" + HOST, command],
        input=json.dumps(bundle).encode(), capture_output=True, timeout=300)
    print(result.stdout.decode("utf-8", errors="replace"))
    if result.returncode:
        print("Deployment command failed; stderr suppressed to avoid credential disclosure.")
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
