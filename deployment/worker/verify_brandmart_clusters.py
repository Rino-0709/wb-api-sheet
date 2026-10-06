"""Explicit BrandMart-only live check. No WB calls, no costs/plans/active-flag edits.

Run from the worker directory with PYTHONPATH=. and a private --backup-dir.
setup makes a Drive backup, then fills only empty E cells with three test groups.
cluster uses the regular API and waits for background completion before measuring.
"""
import argparse
import asyncio
import copy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import socket
import subprocess
import time
from urllib.request import Request, urlopen

SID = '1VWHvUXgp2VmjD7nPDa18YdQzh-pKoryz8dmAgPX3ONk'
START, END = date(2026, 7, 8), date(2026, 10, 5)
GROUPS = [
    ('Тест: шоколадные батончики', {'Батончики шоколадные'}),
    ('Тест: товары для бассейнов', {'Средства для бассейнов', 'Средства для очистки воды'}),
    ('Тест: плавательные жилеты', {'Плавательные жилеты'}),
]
PROTECTED = ["'Мои товары'!A4:P2502", "'Планирование'!A1:AS",
             "'Внешняя реклама и самовыкупы'!A1:M", "'Дата'!B2:C3"]


def read_inputs(service):
    result = service.spreadsheets().values().batchGet(
        spreadsheetId=SID, ranges=PROTECTED, valueRenderOption='FORMULA').execute()
    return [item.get('values', []) for item in result['valueRanges']]


def save(directory, name, value):
    (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def setup(service, directory):
    from services.sheets.auth import get_drive_service
    assert not (directory / 'test-inputs.json').exists(), 'Already initialized; do not overwrite backup'
    before = read_inputs(service)
    groups = [{'name': name, 'rows': [], 'nm_ids': [], 'vendors': []} for name, _ in GROUPS]
    writes = []
    products = service.spreadsheets().values().get(spreadsheetId=SID, range=PROTECTED[0],
        valueRenderOption='UNFORMATTED_VALUE').execute().get('values', [])
    for index, values in enumerate(products, 4):
        row = values + [''] * (16 - len(values))
        if not row[7]:
            continue
        assert not any(row[4:7]), 'Existing groups must not be overwritten'
        if str(row[15]).strip().lower() in {'false', '0', 'нет', 'no'}:
            continue
        for group, (_, categories) in zip(groups, GROUPS):
            if row[3] not in categories:
                continue
            group['rows'].append(index)
            nm_id = int(row[7])
            if nm_id not in group['nm_ids']:
                group['nm_ids'].append(nm_id)
                group['vendors'].append(str(row[12]).strip())
            writes.append({'range': f"'Мои товары'!E{index}", 'values': [[group['name']]]})
    assert [len(group['nm_ids']) for group in groups] == [7, 7, 6], 'Product set changed'
    selector = service.spreadsheets().values().get(
        spreadsheetId=SID, range="'РНП по склейке'!A1").execute().get('values', [])
    assert not selector or not selector[0][0], 'User selected a group; inspect first'
    backup = get_drive_service().files().copy(fileId=SID, body={
        'name': 'Backup BrandMart before warehouse/group test ' + datetime.now().isoformat(timespec='seconds')},
        fields='id,name').execute()
    save(directory, 'test-inputs.json', {'before': before, 'selector': selector, 'groups': groups, 'backup': backup})
    assert read_inputs(service) == before, 'Inputs changed while making backup'
    service.spreadsheets().values().batchUpdate(spreadsheetId=SID, body={
        'valueInputOption': 'RAW', 'data': writes}).execute()
    print(json.dumps({'backup': backup['id'], 'groups': groups}, ensure_ascii=False), flush=True)


def check_inputs(service, directory):
    saved = json.loads((directory / 'test-inputs.json').read_text('utf-8'))
    expected = copy.deepcopy(saved['before'])
    for group in saved['groups']:
        for row in group['rows']:
            expected[0][row - 4][4] = group['name']
    assert read_inputs(service) == expected, 'An input other than the seeded group cells changed'
    return saved


def refresh(service, endpoint, force_full=False):
    config = service.spreadsheets().values().get(
        spreadsheetId=SID, range="'__service_config'!A1:B20").execute()['values']
    key = dict(row[:2] for row in config if len(row) >= 2)['SHEETS_API_KEY']
    payload = {'spreadsheet_id': SID}
    if endpoint == 'refresh-rnp-cluster':
        payload.update(date_from=START.isoformat(), date_to=END.isoformat(), force_full=force_full)
    log = Path('logs/sheets.log')
    offset = log.stat().st_size
    started = time.perf_counter()
    request = Request('http://127.0.0.1:8000/api/v1/sheets/' + endpoint,
                      data=json.dumps(payload).encode(), method='POST',
                      headers={'Content-Type': 'application/json', 'X-API-Key': key})
    with urlopen(request, timeout=30) as response:
        assert response.status == 200
    profiles = []
    for _ in range(300):
        time.sleep(1)
        with log.open('rb') as handle:
            handle.seek(offset)
            lines = handle.read().decode('utf-8', errors='replace').splitlines()
            offset = handle.tell()
        for line in lines:
            if 'Cluster profile ' in line:
                profiles.append(json.loads(line.split('Cluster profile ', 1)[1]))
            if endpoint + ' background ' not in line or 'spreadsheet_id=' + SID not in line:
                continue
            assert 'background complete ' in line, 'Refresh failed/cancelled; inspect worker logs'
            return {'wall_seconds': round(time.perf_counter() - started, 2), 'profiles': profiles}
    raise TimeoutError('Refresh did not finish within five minutes')


def select_and_wait(service, group):
    """Exercise the existing fallback poller without starting a competing API job."""
    log = Path('logs/sheets.log')
    offset = log.stat().st_size
    started = time.perf_counter()
    service.spreadsheets().values().update(spreadsheetId=SID, range="'РНП по склейке'!A1",
        valueInputOption='RAW', body={'values': [[group['name']]]}).execute()
    detected = None
    for _ in range(300):
        time.sleep(1)
        with log.open('rb') as handle:
            handle.seek(offset)
            lines = handle.read().decode('utf-8', errors='replace').splitlines()
            offset = handle.tell()
        for line in lines:
            if 'Selector polling: cluster selector changed for ' + SID in line:
                detected = round(time.perf_counter() - started, 2)
            if detected is not None and 'Cluster profile ' in line:
                profile = json.loads(line.split('Cluster profile ', 1)[1])
                assert profile['result'] == 'success'
                assert profile['size']['members'] == len(group['nm_ids'])
                return {'wall_seconds': round(time.perf_counter() - started, 2),
                        'selector_detected_seconds': detected, 'profiles': [profile]}
    raise TimeoutError('Selector polling did not complete; do not start another build blindly')


def grid(service, title, last_cell):
    response = service.spreadsheets().get(spreadsheetId=SID, ranges=[f"'{title}'!A1:{last_cell}"],
        fields='sheets(properties(sheetId),data(startRow,startColumn,rowData(values(effectiveValue))))').execute()
    cells, errors = {}, []
    for sheet in response['sheets']:
        for block in sheet.get('data', []):
            for row, values in enumerate(block.get('rowData', []), block.get('startRow', 0) + 1):
                for col, value in enumerate(values.get('values', []), block.get('startColumn', 0) + 1):
                    effective = value.get('effectiveValue', {})
                    if 'errorValue' in effective:
                        errors.append({'row': row, 'col': col, 'error': effective['errorValue']})
                    cells[row, col] = next(iter(effective.values()), '')
    return cells, errors


def verify_cluster(service, group):
    from services.storage.rnp_cluster_metrics import RnpClusterMetricsService
    metrics = asyncio.run(RnpClusterMetricsService().build_metrics(SID, group['nm_ids'], START, END))
    cells, errors = grid(service, 'РНП по склейке', 'DC141')
    mismatches, count = [], 0

    def equal(row, col, expected):
        nonlocal count
        count += 1
        actual = cells.get((row, col), '')
        if isinstance(expected, tuple):
            matches = actual in expected
        else:
            matches = abs(actual - expected) < .011 if isinstance(actual, (int, float)) and isinstance(expected, (int, float)) else actual == expected
        if not matches:
            mismatches.append({'row': row, 'col': col, 'actual': actual, 'expected': expected})

    equal(1, 1, group['name'])
    for index in range(30):
        label = group['vendors'][index] if index < len(group['vendors']) else ''
        equal(9 + index, 1, label)
        equal(42 + index, 1, label)
    day_cols, week_cols = [], []
    for col in range(5, 108):
        header = cells.get((4, col))
        if cells.get((5, col)) == 'неделя':
            week_cols.append(col)
            continue
        if isinstance(header, (int, float)):
            key = (date(1899, 12, 30) + timedelta(days=int(header))).isoformat()
        else:
            key = datetime.strptime(header, '%d.%m.%Y').date().isoformat()
        day_cols.append(col)
        metric = metrics[key]
        expected = {6: metric.order_count, 39: metric.order_sum, 76: metric.cart_count,
                    104: metric.buyout_count, 105: metric.buyout_sum, 106: metric.fbs_qty,
                    107: metric.warehouse_total_qty, 110: metric.warehouse_to_customer_qty,
                    111: metric.warehouse_return_qty, 81: metric.avg_price_before,
                    82: metric.spp_pct, 83: metric.avg_price_after, 103: metric.buyout_pct}
        for row, value in expected.items():
            equal(row, col, '-' if value is None else value)
        for start in (9, 42):
            for index in range(len(group['vendors']), 30):
                equal(start + index, col, ('', '-'))
    equal(6, 3, sum(metric.order_count for metric in metrics.values()))
    for week_col in week_cols:
        week_days = [col for col in day_cols if col < week_col and col > max([0] + [w for w in week_cols if w < week_col])]
        equal(6, week_col, sum(cells.get((6, col), 0) for col in week_days))
    return {'comparisons': count, 'mismatches': mismatches, 'formula_errors': errors,
            'days': len(day_cols), 'weeks': len(week_cols),
            'orders_90d': sum(metric.order_count for metric in metrics.values()),
            'last_stock': cells.get((107, 107)), 'status': cells.get((3, 1))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['setup', 'store', 'cluster', 'select', 'check'])
    parser.add_argument('--backup-dir', required=True)
    parser.add_argument('--group', type=int, choices=[0, 1, 2], default=0)
    parser.add_argument('--force-full', action='store_true')
    args = parser.parse_args()
    assert socket.gethostname() == '31562.example.ru'
    assert Path.cwd() == Path('/opt/wbstatistic/sheetsStatistic')
    directory = Path(args.backup_dir).resolve()
    assert directory.is_relative_to('/root/wbstatistic-releases') and directory.is_dir()
    binding = subprocess.check_output(['runuser', '-u', 'postgres', '--', 'psql', '-X', '-d',
        'wbstatistic', '-Atc', "BEGIN READ ONLY; SELECT spreadsheet_id FROM user_sheets "
        "WHERE id=7 AND lower(cabinet_name)='brandmart' AND is_active; COMMIT;"], text=True)
    assert SID in binding.splitlines(), 'BrandMart binding changed'
    from services.sheets.auth import get_sheets_service
    service = get_sheets_service()
    if args.action == 'setup':
        setup(service, directory)
    saved = check_inputs(service, directory)
    result = {'action': args.action}
    if args.action == 'store':
        result.update(refresh(service, 'refresh-rnp-store'))
        cells, errors = grid(service, 'РНП по кабинету', 'CQ105')
        result.update(formula_errors=errors, warehouses=[
            {'row': row, 'name': cells.get((row, 1)), 'last_stock': cells.get((row, 95))}
            for row in range(58, 78) if cells.get((row, 1))])
        assert result['warehouses'], 'Warehouse labels are still empty'
    elif args.action in {'cluster', 'select'}:
        group = saved['groups'][args.group]
        current = service.spreadsheets().values().get(spreadsheetId=SID,
            range="'РНП по склейке'!A1").execute().get('values', [])
        result.update(group=group['name'], force_full=args.force_full)
        if args.action == 'select':
            assert current != [[group['name']]], 'Choose a different group for polling'
            assert not args.force_full, 'Polling uses the normal fast build'
            result.update(select_and_wait(service, group))
        else:
            assert current == [[group['name']]], 'Use select first and wait for polling completion'
            result.update(refresh(service, 'refresh-rnp-cluster', args.force_full))
        result.update(verify_cluster(service, group))
    check_inputs(service, directory)
    result['protected_inputs_unchanged'] = True
    save(directory, args.action + '-' + datetime.now().strftime('%H%M%S') + '.json', result)
    printable = dict(result)
    for key in ('mismatches', 'formula_errors'):
        if key in printable:
            printable[key + '_count'] = len(printable[key])
            printable[key] = printable[key][:10]
    print(json.dumps(printable, ensure_ascii=False), flush=True)
    assert not result.get('formula_errors'), 'Formula errors; inspect saved results'
    assert not result.get('mismatches'), 'Metric mismatches; inspect saved results'


if __name__ == '__main__':
    main()
