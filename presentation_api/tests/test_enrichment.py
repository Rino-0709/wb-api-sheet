from copy import deepcopy
import json

import pytest

from presentation_api.errors import PresentationError
from presentation_api.models import SeedDocument
from presentation_api.tests.fixtures import seed_document

pytestmark = pytest.mark.asyncio


async def test_enrichment_applies_modules_and_models_with_durable_backup(store, tmp_path):
    document = seed_document()
    document['modules']['planning'] = {'saved_plan': 777}
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    enriched = deepcopy(document)
    enriched['modules']['ai'] = {'history': [{'id': 'new-question'}]}
    enriched['read_models'] = {'expanded': True}
    backup = tmp_path / 'before.json'
    result = await store.refresh_read_models(SeedDocument.model_validate(enriched), 1, backup, apply_modules=True)
    assert result == {'changed': True, 'revision': 2}
    assert json.loads(backup.read_text('utf-8')) == before
    after = await store.bootstrap()
    assert after['modules']['planning'] == {'saved_plan': 777}
    assert after['modules']['ai'] == enriched['modules']['ai']
    assert after['read_models'] == enriched['read_models']
    assert await store.refresh_read_models(SeedDocument.model_validate(enriched), 2, tmp_path / 'noop.json', apply_modules=True) == {'changed': False, 'revision': 2}


async def test_enrichment_rejects_stale_revision_without_modification(store, tmp_path):
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    document['modules']['settings'] = {'new': True}
    with pytest.raises(PresentationError):
        await store.refresh_read_models(SeedDocument.model_validate(document), 0, tmp_path / 'stale.json', apply_modules=True)
    assert await store.bootstrap() == before
    assert not (tmp_path / 'stale.json').exists()


async def test_bad_projection_rolls_back_both_models_and_modules(store, tmp_path):
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    document['modules']['manual']['variants'][0]['product_id'] = 'missing-product'
    document['modules']['ai'] = {'history': ['must-rollback']}
    document['read_models'] = {'must_rollback': True}
    backup = tmp_path / 'failed.json'
    with pytest.raises(PresentationError):
        await store.refresh_read_models(SeedDocument.model_validate(document), 1, backup, apply_modules=True)
    assert await store.bootstrap() == before
    assert json.loads(backup.read_text('utf-8')) == before
