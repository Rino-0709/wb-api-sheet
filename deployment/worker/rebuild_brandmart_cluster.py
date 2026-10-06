"""One-shot, explicitly requested BrandMart cluster migration. Run with worker stopped.

Preserves gid=4, backs up the workbook and verifies other sheets' entered cells.
Never calls WB, replaces the workbook, or changes the cabinet's DB binding.
"""
import argparse
import asyncio
import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import socket
import subprocess
from types import SimpleNamespace

TEMPLATE = '1WfX6tytRmS6IT3vsJufHv04wX4Yhm3GTLpfFTgEzpuU'
TARGET = '1VWHvUXgp2VmjD7nPDa18YdQzh-pKoryz8dmAgPX3ONk'
TITLE = 'РНП по склейке'
ROOT = Path('/opt/wbstatistic/sheetsStatistic')


def remap_ids(value, target_id):
    if isinstance(value, dict):
        return {key: target_id if key == 'sheetId' else remap_ids(item, target_id)
                for key, item in value.items()}
    if isinstance(value, list):
        return [remap_ids(item, target_id) for item in value]
    return value


def replace_requests(source, destination, target_id=4):
    """Copy staged template into the existing grid without breaking sheet references."""
    assert source['properties']['gridProperties']['rowCount'] == 141
    assert not source.get('protectedRanges') and not destination.get('protectedRanges')
    source_id = source['properties']['sheetId']
    requests = []
    for key in ('rowGroups', 'columnGroups'):
        for group in sorted(destination.get(key, []), key=lambda g: -g['depth']):
            requests.append({'deleteDimensionGroup': {'range': group['range']}})
    for index in reversed(range(len(destination.get('conditionalFormats', [])))):
        requests.append({'deleteConditionalFormatRule': {'sheetId': target_id, 'index': index}})
    for band in destination.get('bandedRanges', []):
        requests.append({'deleteBanding': {'bandedRangeId': band['bandedRangeId']}})
    requests.extend({'unmergeCells': {'range': merged}} for merged in destination.get('merges', []))
    requests.append({'updateCells': {'range': {'sheetId': target_id},
                                     'fields': 'userEnteredValue,userEnteredFormat,dataValidation,note,textFormatRuns'}})
    props = copy.deepcopy(source['properties'])
    props['sheetId'] = target_id
    props['title'] = TITLE
    props.pop('index', None)
    props['gridProperties']['columnCount'] = max(107, props['gridProperties']['columnCount'])
    requests.append({'updateSheetProperties': {
        'properties': {'sheetId': target_id, 'gridProperties': props['gridProperties']},
        'fields': 'gridProperties'}})
    source_range = {'sheetId': source_id, 'startRowIndex': 0, 'endRowIndex': 141,
                    'startColumnIndex': 0,
                    'endColumnIndex': source['properties']['gridProperties']['columnCount']}
    destination_range = dict(source_range, sheetId=target_id)
    requests.append({'copyPaste': {'source': source_range, 'destination': destination_range,
                                  'pasteType': 'PASTE_NORMAL'}})
    requests.append({'copyPaste': {'source': source_range, 'destination': destination_range,
                                  'pasteType': 'PASTE_DATA_VALIDATION'}})
    # Copy widths/heights and visibility explicitly; cell copy does not include them.
    for grid in source.get('data', []):
        for dimension, key, offset_key in [('ROWS', 'rowMetadata', 'startRow'),
                                           ('COLUMNS', 'columnMetadata', 'startColumn')]:
            for index, metadata in enumerate(grid.get(key, []), grid.get(offset_key, 0)):
                properties = {k: v for k, v in metadata.items() if k in {'pixelSize', 'hiddenByUser'}}
                properties.setdefault('hiddenByUser', False)
                requests.append({'updateDimensionProperties': {
                    'range': {'sheetId': target_id, 'dimension': dimension,
                              'startIndex': index, 'endIndex': index + 1},
                    'properties': properties, 'fields': ','.join(properties)}})
    for key in ('rowGroups', 'columnGroups'):
        for group in sorted(source.get(key, []), key=lambda g: g['depth']):
            requests.append({'addDimensionGroup': {'range': remap_ids(group['range'], target_id)}})
        for group in source.get(key, []):
            requests.append({'updateDimensionGroup': {
                'dimensionGroup': remap_ids(group, target_id), 'fields': 'collapsed'}})
    for index, rule in enumerate(source.get('conditionalFormats', [])):
        requests.append({'addConditionalFormatRule': {'index': index, 'rule': remap_ids(rule, target_id)}})
    return requests


def entered_cells(service):
    response = service.spreadsheets().get(spreadsheetId=TARGET, fields=
        'sheets(properties(sheetId,title),data(startRow,startColumn,rowData(values(userEnteredValue))))').execute()
    result = {}
    for sheet in response['sheets']:
        cells = {}
        for grid in sheet.get('data', []):
            for row, record in enumerate(grid.get('rowData', []), grid.get('startRow', 0)):
                for col, cell in enumerate(record.get('values', []), grid.get('startColumn', 0)):
                    if cell.get('userEnteredValue'):
                        cells[f'{row}:{col}'] = cell['userEnteredValue']
        result[str(sheet['properties']['sheetId'])] = cells
    return result


def sheet_metadata(service, sid, sheet_id):
    meta = service.spreadsheets().get(spreadsheetId=sid, fields=
        'sheets(properties,merges,rowGroups,columnGroups,conditionalFormats,bandedRanges,protectedRanges,'
        'data(startRow,startColumn,rowMetadata(pixelSize,hiddenByUser),columnMetadata(pixelSize,hiddenByUser)))').execute()
    return next(sheet for sheet in meta['sheets'] if sheet['properties']['sheetId'] == sheet_id)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--backup-dir', required=True)
    args = parser.parse_args()
    assert args.apply, 'Explicit --apply required'
    assert socket.gethostname() == '31562.example.ru' and Path.cwd() == ROOT
    assert subprocess.run(['systemctl', 'is-active', '--quiet', 'wb-sheets-worker.service']).returncode != 0
    directory = Path(args.backup_dir).resolve()
    assert directory.is_relative_to(Path('/root/wbstatistic-releases')) and directory.is_dir()
    binding = subprocess.run(['runuser', '-u', 'postgres', '--', 'psql', '-X', '-d',
        'wbstatistic', '-Atc', "BEGIN READ ONLY; SELECT spreadsheet_id FROM user_sheets "
        "WHERE id=7 AND lower(cabinet_name)='brandmart' AND is_active; COMMIT;"],
        check=True, capture_output=True, text=True).stdout.splitlines()
    assert TARGET in binding, 'BrandMart binding changed; inspect before proceeding'

    from services.sheets.auth import get_sheets_service, get_drive_service
    from services.sheets.cluster_label_layout import validate_sheet_labels
    from services.sheets.rnp_cluster_builder import create_rnp_cluster_sheet
    from utils.date_utils import msk_today
    service = get_sheets_service()
    drive = get_drive_service()
    template = sheet_metadata(service, TEMPLATE, 4)
    assert template['properties']['gridProperties']['rowCount'] == 141
    labels = service.spreadsheets().values().get(
        spreadsheetId=TEMPLATE, range=f"'{TITLE}'!A6:A141").execute().get('values', [])
    validate_sheet_labels(labels)
    destination = sheet_metadata(service, TARGET, 4)
    assert destination['properties']['title'] == TITLE
    before = entered_cells(service)
    (directory / 'entered-before.json').write_text(json.dumps(before, ensure_ascii=False))
    (directory / 'cluster-before.json').write_text(json.dumps(destination, ensure_ascii=False))
    old_selector = before['4'].get('0:0', {}).get('stringValue', '')
    assert not any(int(key.split(':')[0]) < 3 and int(key.split(':')[1]) >= 4
                   for key in before['4']), 'Preserve existing notes before replacing the header'
    dates = service.spreadsheets().values().get(
        spreadsheetId=TARGET, range="'Дата'!B2:C3", valueRenderOption='FORMATTED_VALUE').execute()['values']
    start = datetime.strptime(dates[0][0], '%d.%m.%Y').date()
    end = msk_today() - timedelta(days=1)
    assert (end - start).days < 366
    backup = drive.files().copy(fileId=TARGET, body={
        'name': 'Backup BrandMart before cluster141 ' + datetime.now().isoformat(timespec='seconds')},
        fields='id,name').execute()
    (directory / 'workbook-backup.json').write_text(json.dumps(backup))
    print(json.dumps({'backup': backup['id'], 'period': [str(start), str(end)]}), flush=True)
    copied = service.spreadsheets().sheets().copyTo(spreadsheetId=TEMPLATE, sheetId=4,
                                                  body={'destinationSpreadsheetId': TARGET}).execute()
    staged_id = copied['sheetId']
    (directory / 'staged-sheet.json').write_text(json.dumps(copied))
    staged = sheet_metadata(service, TARGET, staged_id)
    requests = replace_requests(staged, destination)
    # Selection belongs to the client, never to the template.
    requests.append({'updateCells': {'range': {'sheetId': 4, 'startRowIndex': 0,
        'endRowIndex': 1, 'startColumnIndex': 0, 'endColumnIndex': 1},
        'rows': [{'values': [{'userEnteredValue': {'stringValue': old_selector}}]}],
        'fields': 'userEnteredValue'}})
    service.spreadsheets().batchUpdate(spreadsheetId=TARGET, body={'requests': requests}).execute()
    service.spreadsheets().batchUpdate(spreadsheetId=TARGET, body={
        'requests': [{'deleteSheet': {'sheetId': staged_id}}]}).execute()

    async def run_sync(fn):
        return await asyncio.to_thread(fn)

    async def fill():
        owner = SimpleNamespace(_svc=service, _run_sync=run_sync)
        await create_rnp_cluster_sheet(owner, TARGET, 4, start, end,
                                      fast_values_only=True, skip_formatting=False)

    asyncio.run(fill())
    after = entered_cells(service)
    differences = [key for key in before if key != '4' and before[key] != after.get(key)]
    (directory / 'entered-after.json').write_text(json.dumps(after, ensure_ascii=False))
    assert not differences, 'Other sheet inputs changed: ' + ','.join(differences)
    check = service.spreadsheets().get(spreadsheetId=TARGET, ranges=[f"'{TITLE}'!A1:DC141"], fields=
        'sheets(properties(sheetId,gridProperties),data(startRow,startColumn,rowData(values(effectiveValue))))').execute()
    errors = []
    for sheet in check['sheets']:
        for grid in sheet.get('data', []):
            for row, record in enumerate(grid.get('rowData', []), grid.get('startRow', 0) + 1):
                for col, cell in enumerate(record.get('values', []), grid.get('startColumn', 0) + 1):
                    error = cell.get('effectiveValue', {}).get('errorValue')
                    if error:
                        errors.append({'row': row, 'col': col, 'error': error})
    report = {'target': TARGET, 'sheet_id': 4, 'backup': backup['id'],
              'rows': 141, 'period': [str(start), str(end)], 'other_inputs_unchanged': True,
              'formula_errors': errors, 'selected_group': old_selector}
    (directory / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False), flush=True)
    assert not errors, 'Google formula errors; see verification.json'


if __name__ == '__main__':
    main()
