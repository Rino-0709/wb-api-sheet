"""Guarded source-only worker/bot rollouts. No secrets or direct DB mutations.

Inspect both components first. Apply bot with --defer-start, apply worker, then
start bot with --start. Other services, environments and dependencies stay intact.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

BASE = "a173081528d16116df6e234d5aa2c77b735882b6"
RELEASE = "8cbe488"
# Read-only inventory matched these files to the pre-identity-error UX patch.
BASE_OVERRIDES = {
    "sheetsStatistic/api/endpoints/sheets.py": "5b951e32000d",
    "sheetsStatistic/services/wildberries/seller_info.py": "5b951e32000d",
    "telegramBot/handlers/key_input.py": "5b951e32000d",
    "telegramBot/services/backend_service.py": "5b951e32000d",
}
CABINET_FILES = {
    "worker": ("api/endpoints/sheets.py", "services/wildberries/client.py"),
    "bot": ("handlers/sheet.py", "keyboards/inline.py", "services/backend_service.py"),
}
SPP_FILES = (
    "services/backfill_coordinator.py", "services/storage/funnel_db.py",
    "services/storage/funnel_sync.py", "services/storage/order_events_sync.py",
    "services/storage/orders_raw_db.py", "services/storage/rnp_cluster_metrics.py",
    "services/wildberries/order_events.py", "services/wildberries/spp.py",
    "services/wildberries/client.py", "scripts/repair_spp_history.py",
)
EXTERNAL_MARKETING_FILES = (
    "services/external_marketing.py", "services/sheets/rnp_cluster_builder.py",
    "services/sheets/rnp_sku_builder.py", "services/storage/rnp_sku_metrics.py",
    "google_apps_script/manual_storage_sync.gs",
)
RNP_SUMMARY_FILES = ("services/sheets/rnp_cluster_builder.py", "services/sheets/rnp_sku_builder.py")
SKU_PLANNING_FILES = ("services/sheets/rnp_sku_builder.py", "scripts/build_planning_sheet.py")
COMMISSION_SIGN_FILES = ("services/storage/rnp_sku_metrics.py", "services/sheets/rnp_cluster_builder.py")
SELLER_COMMISSION_FILES = (
    "services/wb_commission.py", "services/storage/finance_db.py",
    "services/storage/rnp_sku_metrics.py", "services/sheets/rnp_cluster_builder.py",
    "services/sheets/rnp_cluster_legacy.py",
)
TARGETS = {
    "worker": ("77.91.115.226", "wb_rnp_prod_2026", "sheetsStatistic", (
        "api/endpoints/sheets.py", "services/backfill_coordinator.py",
        "services/initial_load.py", "services/scheduler.py",
        "services/sheets/master_builder.py", "services/storage/finance_db.py",
        "services/storage/finance_detailed_sync.py", "services/wildberries/finance.py",
        "services/wildberries/seller_info.py",
        "tasks/update_job.py", "tasks/wb_tariffs_nightly.py",
    )),
    "bot": ("193.109.69.88", "wb_rnp_bots_2026", "telegramBot", (
        "handlers/key_input.py", "handlers/sheet.py", "handlers/start.py",
        "services/delayed_notifications.py", "services/backend_service.py",
    )),
}

REMOTE = r'''
import hashlib, json, os, pwd, shutil, socket, stat, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

payload = json.load(sys.stdin)
component = payload['component']
assert component in {'worker', 'bot'}
worker = component == 'worker'
root = Path('/opt/wbstatistic') / ('sheetsStatistic' if worker else 'telegramBot')
unit = 'wb-sheets-worker.service' if worker else 'wb-client-bot.service'
user = 'wbstatistic' if worker else 'wbclient'
others = ['primeseller-web-api.service', 'postgresql@16-main.service'] if worker else [
    'wb-admin-bot.service', 'primeseller-web-client-bot.service', 'wb-worker-tunnel.service']
assert payload['rollout'] in {'initial-history', 'cabinet-delete', 'cabinet-copy', 'spp-history', 'external-marketing', 'rnp-summaries', 'sku-planning', 'commission-signs', 'seller-commission'}, 'Unknown rollout'
expected = {'api/endpoints/sheets.py', 'services/backfill_coordinator.py',
    'services/initial_load.py', 'services/scheduler.py', 'services/sheets/master_builder.py',
    'services/storage/finance_db.py', 'services/storage/finance_detailed_sync.py',
    'services/wildberries/finance.py', 'tasks/update_job.py', 'tasks/wb_tariffs_nightly.py',
    'services/wildberries/seller_info.py'
} if worker else {'handlers/key_input.py', 'handlers/sheet.py', 'handlers/start.py',
                  'services/delayed_notifications.py', 'services/backend_service.py'}
if payload['rollout'] == 'cabinet-delete':
    expected = {'api/endpoints/sheets.py', 'services/wildberries/client.py'} if worker else {
        'handlers/sheet.py', 'keyboards/inline.py', 'services/backend_service.py'}
if payload['rollout'] == 'cabinet-copy':
    assert not worker, 'Cabinet copy rollout is bot-only'
    expected = {'handlers/sheet.py'}
if payload['rollout'] == 'spp-history':
    assert worker, 'SPP rollout is worker-only'
    expected = {'services/backfill_coordinator.py', 'services/storage/funnel_db.py',
        'services/storage/funnel_sync.py', 'services/storage/order_events_sync.py',
        'services/storage/orders_raw_db.py', 'services/storage/rnp_cluster_metrics.py',
        'services/wildberries/order_events.py', 'services/wildberries/spp.py',
        'services/wildberries/client.py', 'scripts/repair_spp_history.py'}
if payload['rollout'] == 'external-marketing':
    assert worker, 'External marketing rollout is worker-only'
    expected = {'services/external_marketing.py', 'services/sheets/rnp_cluster_builder.py',
        'services/sheets/rnp_sku_builder.py', 'services/storage/rnp_sku_metrics.py',
        'google_apps_script/manual_storage_sync.gs'}
if payload['rollout'] == 'rnp-summaries':
    assert worker, 'RNP summaries rollout is worker-only'
    expected = {'services/sheets/rnp_cluster_builder.py', 'services/sheets/rnp_sku_builder.py'}
if payload['rollout'] == 'sku-planning':
    assert worker, 'SKU planning rollout is worker-only'
    expected = {'services/sheets/rnp_sku_builder.py', 'scripts/build_planning_sheet.py'}
if payload['rollout'] == 'commission-signs':
    assert worker, 'Commission signs rollout is worker-only'
    expected = {'services/storage/rnp_sku_metrics.py', 'services/sheets/rnp_cluster_builder.py'}
if payload['rollout'] == 'seller-commission':
    assert worker, 'Seller commission rollout is worker-only'
    expected = {'services/wb_commission.py', 'services/storage/finance_db.py',
        'services/storage/rnp_sku_metrics.py', 'services/sheets/rnp_cluster_builder.py',
        'services/sheets/rnp_cluster_legacy.py'}
backup, stage, stopped, installed = None, 'inspect', False, False

def digest(data):
    return hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()

def ctl(*args):
    return subprocess.run(['systemctl', *args], check=True, capture_output=True,
                          text=True, timeout=120).stdout.strip()

def healthy():
    for _ in range(40):
        try:
            if ctl('is-active', unit) == 'active':
                if not worker:
                    time.sleep(2)
                    return ctl('is-active', unit) == 'active'
                with urlopen('http://127.0.0.1:8000/health', timeout=2) as response:
                    if json.load(response).get('status') == 'ok':
                        return True
        except Exception:
            pass
        time.sleep(1)
    return False

try:
    assert socket.gethostname() == ('31562.example.ru' if worker else 'vm-v3-nano'), 'Wrong host'
    assert root.resolve() == root
    assert ctl('show', unit, '-p', 'WorkingDirectory', '--value') == str(root), 'Wrong working directory'
    assert set(payload['files']) == expected, 'Unexpected file set'
    if payload['action'] == 'inventory':
        inventory = {}
        for name in expected:
            path = root / name
            assert path.resolve().is_relative_to(root) and not path.is_symlink()
            data = path.read_bytes() if path.exists() else None
            inventory[name] = {'sha256': digest(data) if data is not None else None,
                               'bom': data.startswith(b'\xef\xbb\xbf') if data is not None else False}
        print(json.dumps({'inventory': inventory}), flush=True)
        sys.exit(0)
    for name, item in payload['files'].items():
        path = root / name
        assert path.resolve().is_relative_to(root) and not path.is_symlink(), 'Unsafe path'
        actual = digest(path.read_bytes()) if path.exists() else None
        wanted = item['after'] if payload['action'] == 'start' else item['before']
        assert actual == wanted, 'Unexpected server source: ' + name
        assert digest(item['source'].encode()) == item['after'], 'Payload digest mismatch'
        if name.endswith('.py'):
            compile(item['source'], name, 'exec')
    print(json.dumps({'preflight': 'hashes_match', 'component': component,
                      'files': len(expected), 'release': payload['release']}), flush=True)
    if payload['action'] == 'inspect':
        sys.exit(0)
    if payload['action'] == 'start':
        assert not worker, 'Deferred start is only for the bot'
        ctl('start', unit)
        assert healthy(), 'Bot did not start'
        print(json.dumps({'started': component, 'pid': ctl('show', unit, '-p', 'MainPID', '--value')}), flush=True)
        sys.exit(0)

    assert ctl('is-active', unit) == 'active', 'Target must be active before applying'
    env_hash = hashlib.sha256((root / '.env').read_bytes()).hexdigest()
    pids = {name: ctl('show', name, '-p', 'MainPID', '--value') for name in others}
    if worker:
        check = subprocess.run(['runuser', '-u', 'postgres', '--', 'psql', '-X', '-d',
            'wbstatistic', '-Atc', "BEGIN READ ONLY; SELECT count(*) FROM client_sync_job WHERE status='running' AND job_type<>'initial_backfill'; COMMIT;"],
            check=True, capture_output=True, text=True)
        assert '0' in check.stdout.splitlines(), 'Wait for primary jobs'
    stage = 'backup'
    backup = Path('/root/wbstatistic-releases') / (payload['rollout'] + '-' + component + '-' +
        payload['release'][:7] + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    backup.mkdir(parents=True, mode=0o700, exist_ok=False)
    os.chmod(backup, 0o700)
    manifest = {'release': payload['release'], 'base': payload['base'], 'component': component,
                'base_overrides': payload['base_overrides'],
                'unit': unit, 'root': str(root), 'env_sha256': env_hash, 'other_pids': pids,
                'pid_before': ctl('show', unit, '-p', 'MainPID', '--value'), 'files': {}, 'log_offsets': {}}
    for name in payload['files']:
        source = root / name
        if not source.exists():
            manifest['files'][name] = None
            continue
        info = source.stat()
        manifest['files'][name] = {'uid': info.st_uid, 'gid': info.st_gid,
            'mode': stat.S_IMODE(info.st_mode), 'sha256': digest(source.read_bytes())}
        destination = backup / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    for path in ([root / 'logs/sheets.log', Path('/var/log/wbstatistic/sheets-worker.log'),
                  Path('/var/log/wbstatistic/sheets-worker.err.log')] if worker else [root / 'logs/bot.log']):
        if path.exists():
            manifest['log_offsets'][str(path)] = path.stat().st_size
    (backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps({'backup': str(backup)}), flush=True)
    stage = 'stop'
    ctl('stop', unit)
    stopped = True
    stage = 'install'
    installed = True
    group = pwd.getpwnam(user).pw_gid
    for name, item in payload['files'].items():
        path = root / name
        temporary = path.with_name(path.name + '.initial-release')
        assert not temporary.exists(), 'Stale temporary source'
        temporary.write_bytes(item['source'].encode())
        os.chown(temporary, 0, group)
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    stage = 'compile'
    for name, item in payload['files'].items():
        path = root / name
        assert digest(path.read_bytes()) == item['after'], 'Installed hash mismatch'
        if name.endswith('.py'):
            compile(path.read_bytes(), str(path), 'exec')
    assert hashlib.sha256((root / '.env').read_bytes()).hexdigest() == env_hash, 'Environment changed'
    if not payload['defer_start']:
        stage = 'start'
        ctl('start', unit)
        assert healthy(), 'Health check failed'
    assert pids == {name: ctl('show', name, '-p', 'MainPID', '--value') for name in others}, 'Unrelated PID changed'
    manifest['deployed_at'] = datetime.now(timezone.utc).isoformat()
    manifest['pid_after'] = ctl('show', unit, '-p', 'MainPID', '--value')
    (backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps({'deployed': component, 'backup': str(backup), 'other_pids_unchanged': True,
                      'env_unchanged': True, 'deferred_start': payload['defer_start']}), flush=True)
except Exception as exc:
    result = {'failed_stage': stage, 'error_type': type(exc).__name__, 'backup': str(backup)}
    if isinstance(exc, AssertionError):
        result['reason'] = str(exc)
    if stopped:
        try:
            ctl('stop', unit)
            if installed:
                for name, metadata in manifest['files'].items():
                    path = root / name
                    if metadata is None:
                        path.unlink(missing_ok=True)
                    else:
                        shutil.copy2(backup / name, path)
                        os.chown(path, metadata['uid'], metadata['gid'])
                        os.chmod(path, metadata['mode'])
            ctl('start', unit)
            result['rollback_healthy'] = healthy()
        except Exception:
            result['rollback_failed'] = True
    print(json.dumps(result), flush=True)
    sys.exit(1)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=TARGETS)
    parser.add_argument("--rollout", choices=("initial-history", "cabinet-delete", "cabinet-copy", "spp-history", "external-marketing", "rnp-summaries", "sku-planning", "commission-signs", "seller-commission"), default="initial-history")
    parser.add_argument("--release", help="Reviewed Git revision; required for cabinet rollouts")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--apply", action="store_true")
    actions.add_argument("--start", action="store_true")
    actions.add_argument("--inventory", action="store_true")
    parser.add_argument("--defer-start", action="store_true")
    args = parser.parse_args()
    if args.defer_start and (args.component != "bot" or not args.apply):
        parser.error("--defer-start requires bot --apply")
    if args.rollout != "initial-history" and not args.release:
        parser.error("cabinet rollouts require an explicit --release")
    if args.rollout == "cabinet-copy" and args.component != "bot":
        parser.error("cabinet-copy is bot-only")
    if args.rollout == "spp-history" and args.component != "worker":
        parser.error("spp-history is worker-only")
    if args.rollout == "external-marketing" and args.component != "worker":
        parser.error("external-marketing is worker-only")
    if args.rollout == "rnp-summaries" and args.component != "worker":
        parser.error("rnp-summaries is worker-only")
    if args.rollout == "sku-planning" and args.component != "worker":
        parser.error("sku-planning is worker-only")
    if args.rollout == "commission-signs" and args.component != "worker":
        parser.error("commission-signs is worker-only")
    if args.rollout == "seller-commission" and args.component != "worker":
        parser.error("seller-commission is worker-only")
    repo = Path(__file__).resolve().parents[2]
    host, key, folder, files = TARGETS[args.component]
    base = RELEASE if args.rollout == "cabinet-delete" else BASE
    overrides = {} if args.rollout == "cabinet-delete" else BASE_OVERRIDES
    if args.rollout == "cabinet-delete":
        files = CABINET_FILES[args.component]
    if args.rollout == "cabinet-copy":
        base, overrides, files = "a009f33", {}, ("handlers/sheet.py",)
    if args.rollout == "spp-history":
        base, overrides, files = "881530a", {}, SPP_FILES
    if args.rollout == "external-marketing":
        base, overrides, files = "9966b97", {}, EXTERNAL_MARKETING_FILES
    if args.rollout == "rnp-summaries":
        base, overrides, files = "3fa74ea", {}, RNP_SUMMARY_FILES
    if args.rollout == "sku-planning":
        base, overrides, files = "779578d", {}, SKU_PLANNING_FILES
    if args.rollout == "commission-signs":
        base, overrides, files = "914766c", {}, COMMISSION_SIGN_FILES
    if args.rollout == "seller-commission":
        base, overrides, files = "7412e79", {}, SELLER_COMMISSION_FILES
    bundle = {"component": args.component, "base": base, "base_overrides": overrides,
              "rollout": args.rollout,
              "release": subprocess.check_output(["git", "rev-parse", args.release or RELEASE], cwd=repo).decode().strip(),
              "action": "apply" if args.apply else "start" if args.start else "inventory" if args.inventory else "inspect",
              "defer_start": args.defer_start, "files": {}}
    for name in files:
        path = folder + "/" + name
        before = subprocess.run(["git", "show", overrides.get(path, base) + ":" + path], cwd=repo, capture_output=True)
        after = subprocess.check_output(["git", "show", bundle["release"] + ":" + path], cwd=repo)
        bundle["files"][name] = {
            "before": hashlib.sha256(before.stdout.replace(b"\r\n", b"\n")).hexdigest() if before.returncode == 0 else None,
            "after": hashlib.sha256(after.replace(b"\r\n", b"\n")).hexdigest(),
            "source": after.decode(),
        }
    command = f"/opt/wbstatistic/{folder}/.venv/bin/python -B -c " + shlex.quote(REMOTE)
    result = subprocess.run(["ssh", "-i", str(Path.home() / ".ssh" / key), "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes", "root@" + host, command],
        input=json.dumps(bundle).encode(), capture_output=True, timeout=300)
    print(result.stdout.decode(errors="replace"))
    if args.inventory and result.returncode == 0:
        inventory = json.loads(result.stdout)["inventory"]
        for name, item in sorted(inventory.items()):
            path = folder + "/" + name
            revisions = subprocess.check_output(["git", "log", "--format=%H", "--", path], cwd=repo).decode().splitlines()
            matches = []
            for revision in revisions:
                source = subprocess.run(["git", "show", revision + ":" + path], cwd=repo, capture_output=True)
                if source.returncode == 0 and hashlib.sha256(source.stdout.replace(b"\r\n", b"\n")).hexdigest() == item["sha256"]:
                    matches.append(revision[:12])
            print(json.dumps({"file": name, "matching_revisions": matches}))
    if result.returncode:
        print("Remote check/deployment failed. Stderr suppressed; no credentials are printed.")
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
