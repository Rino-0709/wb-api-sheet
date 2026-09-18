from contextlib import asynccontextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
import os
import uuid
import re
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from pydantic import ValidationError, SecretStr
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from api.endpoints import manual_inputs as api
from api import deps
from database.models import ManualInputValue
from services.storage import manual_inputs_db as storage


def payload(**changes):
    return {"spreadsheet_id": "sheet", "report_date": "2026-09-01",
            "items": [{"entity_key": "1|barcode:001", "field_key": "day_01", "value": 0}], **changes}


@pytest.mark.parametrize('changes', [
    {"items": []}, {"report_date": "2026-09-02"},
    {"items": payload()["items"] * 2},
    {"items": [{"entity_key": str(i), "field_key": "day_01", "value": 1} for i in range(51)]},
    {"items": [{"entity_key": "x", "field_key": "cost", "value": 1}]},
    {"items": [{"entity_key": "x", "field_key": "day_01", "value": "bad"}]},
    {"items": [{"entity_key": "x", "field_key": "day_01", "value": float('inf')}]},
    {"items": [{"entity_key": "x", "field_key": "day_01", "value": 1, "spreadsheet_id": "other"}]},
])
def test_invalid_batch(changes):
    with pytest.raises(ValidationError):
        api.PlanningBatchRequest(**payload(**changes))


def test_maximum_valid_batch():
    items = [{"entity_key": str(i), "field_key": field, "value": 0}
             for i in range(50) for field in sorted(api.PLANNING_FIELDS)]
    assert len(api.PlanningBatchRequest(**payload(items=items)).items) == 1800


def test_https_allowlist_exposes_batch_but_not_admin_or_bot_routes():
    config = (Path(__file__).resolve().parents[2] / 'deployment/worker/sheets-api.nginx.conf').read_text()
    pattern = re.search(r'location ~ (\S+) \{', config).group(1)
    assert re.fullmatch(pattern, '/sheets-api/api/v1/sheets/manual-inputs/save-planning-batch')
    for path in ('/sheets-api/api/v1/admin/clients', '/sheets-api/api/v1/sheets/create',
                 '/sheets-api/api/v1/sheets/manual-inputs/save-planning-batch/extra'):
        assert not re.fullmatch(pattern, path)
    assert 'limit_except POST { deny all; }' in config
    assert 'client_max_body_size 256k;' in config


@pytest.mark.asyncio
async def test_batch_auth_rejects_other_sheet_before_writing(monkeypatch):
    monkeypatch.setattr(deps.settings, "api_key", SecretStr("test-signing-key"))
    monkeypatch.setattr(deps.settings, "legacy_sheet_api_key", SecretStr(""))
    save = AsyncMock()
    monkeypatch.setattr(storage.ManualInputsDbService, "save_planning_batch", save)
    app = FastAPI(); app.include_router(api.router)
    route = next(r for r in app.routes if r.path.endswith('/save-planning-batch'))
    assert deps.verify_sheet_api_key in [d.call for d in route.dependant.dependencies]
    with pytest.raises(HTTPException) as error:
        await deps.verify_sheet_api_key(SimpleNamespace(json=AsyncMock(return_value=payload())),
                                        deps.build_sheet_api_key('other'))
    assert error.value.status_code == 403
    save.assert_not_awaited()


@pytest.mark.asyncio
async def test_endpoint_acknowledges_only_completed_save(monkeypatch):
    @asynccontextmanager
    async def db():
        yield SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: 7)))
    monkeypatch.setattr(api, 'get_session', db)
    save = AsyncMock()
    monkeypatch.setattr(storage.ManualInputsDbService, 'save_planning_batch', save)
    body = api.PlanningBatchRequest(**payload())
    result = await api.save_planning_batch(body)
    assert result.saved and result.saved_count == 1
    assert save.await_args.kwargs['telegram_id'] == 7
    save.side_effect = RuntimeError('commit failed')
    with pytest.raises(RuntimeError):
        await api.save_planning_batch(body)


@pytest_asyncio.fixture
async def pg(monkeypatch):
    url = os.environ.get('CABINET_TEST_DB_URL')
    if not url:
        pytest.skip('Set CABINET_TEST_DB_URL to an isolated test PostgreSQL')
    schema = 'planning_test_' + uuid.uuid4().hex
    admin = create_async_engine(url)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA {schema}'))
    engine = create_async_engine(url, connect_args={'server_settings': {'search_path': schema}})
    try:
        async with engine.begin() as conn:
            await conn.run_sync(ManualInputValue.__table__.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        @asynccontextmanager
        async def db():
            async with sessions.begin() as session:
                yield session
        monkeypatch.setattr(storage, 'get_session', db)
        monkeypatch.setattr(storage.ManualInputsDbService, 'ensure_tables', AsyncMock())
        yield storage.ManualInputsDbService(), sessions
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        await admin.dispose()


@pytest.mark.asyncio
async def test_transaction_upsert_clear_repeat_and_isolation(pg):
    service, sessions = pg
    items = payload()['items']
    args = dict(report_date=date(2026, 9, 1), items=items, telegram_id=7)
    await service.save_planning_batch(spreadsheet_id='sheet', **args)
    await service.save_planning_batch(spreadsheet_id='other', **args)
    await service.save_planning_batch(spreadsheet_id='sheet', **args)
    async with sessions() as s:
        assert len((await s.execute(select(ManualInputValue))).scalars().all()) == 2
    items[0]['value'] = ''
    await service.save_planning_batch(spreadsheet_id='sheet', **args)
    async with sessions() as s:
        rows = (await s.execute(select(ManualInputValue))).scalars().all()
        assert len(rows) == 1 and rows[0].spreadsheet_id == 'other' and rows[0].value_json == '0'


@pytest.mark.asyncio
async def test_delete_is_rolled_back_if_upsert_fails(pg):
    service, sessions = pg
    args = dict(spreadsheet_id='sheet', report_date=date(2026, 9, 1))
    await service.save_planning_batch(**args, items=payload()['items'])
    # Exceed the DB column length after the delete, simulating a database failure.
    with pytest.raises(DBAPIError) as error:
        await service.save_planning_batch(**args, items=[
            {**payload()['items'][0], 'value': ''},
            {'entity_key': 'x' * 256, 'field_key': 'day_02', 'value': 10},
        ])
    assert error.value.orig.sqlstate == '22001'
    async with sessions() as s:
        rows = (await s.execute(select(ManualInputValue))).scalars().all()
        assert len(rows) == 1 and rows[0].value_json == '0'


@pytest.mark.asyncio
async def test_maximum_batch_fits_postgres_bind_limit(pg):
    service, sessions = pg
    body = api.PlanningBatchRequest(**payload(items=[
        {'entity_key': str(i), 'field_key': field, 'value': 0}
        for i in range(50) for field in api.PLANNING_FIELDS
    ]))
    await service.save_planning_batch(spreadsheet_id=body.spreadsheet_id,
        report_date=body.report_date, items=[item.model_dump() for item in body.items])
    async with sessions() as s:
        assert len((await s.execute(select(ManualInputValue))).scalars().all()) == 1800
