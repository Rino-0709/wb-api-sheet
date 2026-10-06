import hashlib
from pathlib import Path
from types import SimpleNamespace
from datetime import date

from services.sheets import rnp_cluster_builder, rnp_cluster_legacy
from services.sheets.cluster_label_layout import is_legacy_layout
from services.sheets.cluster_legacy_layout import metric_format_requests
from tests.test_cluster_value_batches import FakeSheets, FakeRequest, no_external_io, run_sync


def test_legacy_builder_is_verified_production_source_with_only_private_imports():
    source = Path(rnp_cluster_legacy.__file__).read_bytes().replace(b'\r\n', b'\n')
    source = source.replace(b'from services.sheets.cluster_legacy_layout import validate_label_layout',
                            b'from services.sheets.cluster_label_layout import validate_label_layout')
    source = source.replace(b'from services.sheets.cluster_legacy_layout import metric_format_requests',
                            b'from services.sheets.number_formats import metric_format_requests')
    assert hashlib.sha256(source).hexdigest() == '194cb2fb11943c403e0fd1f490216f05c355adfdb78801ad12137267ed119553'


def test_existing_layout_routes_to_legacy_without_compact_writes(no_external_io, monkeypatch):
    labels = [[] for _ in range(609)]
    for row, label in {240: 'Расходы на рекламу', 253: 'Процент выкупа (%)',
                       346: 'Заморожено в себестоимости', 584: 'ЧП за день по склейке'}.items():
        labels[row - 6] = [label]
    assert is_legacy_layout(labels)
    service = FakeSheets()
    service.batch_get = lambda **kwargs: FakeRequest({'valueRanges': [
        {'values': labels if r.endswith('!A6:A614') else []} for r in kwargs['ranges']]})
    calls = []

    async def legacy(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(rnp_cluster_legacy, 'create_rnp_cluster_sheet', legacy)
    owner = SimpleNamespace(_svc=service, _run_sync=run_sync)
    no_external_io.run(rnp_cluster_builder.create_rnp_cluster_sheet(
        owner, 'old-client', 4, date(2026, 7, 8), date(2026, 10, 5),
        fast_values_only=True, skip_formatting=True))
    assert len(calls) == 1 and calls[0][0][0] is owner
    assert calls[0][1] == {'fast_values_only': True, 'skip_formatting': True}
    assert not service.writes


def test_legacy_formats_keep_original_coordinates():
    cells = {}
    for request in metric_format_requests('РНП по склейке', 4, 107):
        repeat = request['repeatCell']
        grid = repeat['range']
        for row in range(grid['startRowIndex'] + 1, grid['endRowIndex'] + 1):
            for col in range(grid['startColumnIndex'] + 1, grid['endColumnIndex'] + 1):
                cells[row, col] = repeat['cell']['userEnteredFormat']['numberFormat']['pattern']
    assert cells[552, 5] == '0.00"%"'
    assert cells[584, 5] == '#,##0.00'
    assert cells[245, 5] == '#,##0.000'
    assert cells[254, 5] == '#,##0'
