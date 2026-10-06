import importlib.util
from pathlib import Path


def test_migration_preserves_sheet_id_and_only_writes_target():
    path = Path(__file__).parents[2] / 'deployment/worker/rebuild_brandmart_cluster.py'
    spec = importlib.util.spec_from_file_location('migration', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = {'properties': {'sheetId': 99, 'gridProperties': {'rowCount': 141, 'columnCount': 44}},
              'rowGroups': [{'range': {'sheetId': 99, 'dimension': 'ROWS', 'startIndex': 8,
                                       'endIndex': 38}, 'depth': 1, 'collapsed': True}],
              'data': [{'rowMetadata': [{'pixelSize': 25}], 'columnMetadata': [{'pixelSize': 300}]}]}
    destination = {'properties': {'sheetId': 4}, 'merges': [{'sheetId': 4}],
                   'conditionalFormats': [{}]}
    requests = module.replace_requests(source, destination)
    assert not any('deleteSheet' in request for request in requests)
    for request in requests:
        if 'copyPaste' in request:
            assert request['copyPaste']['source']['sheetId'] == 99
            assert request['copyPaste']['destination']['sheetId'] == 4
    updates = [r['updateSheetProperties'] for r in requests if 'updateSheetProperties' in r]
    assert updates[0]['properties']['sheetId'] == 4
    assert updates[0]['properties']['gridProperties']['rowCount'] == 141
    assert updates[0]['properties']['gridProperties']['columnCount'] == 107
    assert source['properties']['gridProperties']['columnCount'] == 44
