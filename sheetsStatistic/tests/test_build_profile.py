import asyncio
import pytest
from services.sheets import build_profile as p


@pytest.mark.asyncio
async def test_thread_context_and_cleanup():
    @p.profiled
    async def build():
        p.stage('db_metrics')
        await asyncio.to_thread(p.google, 'read', 'queue', .1)
        assert p._current.get()['google']['read_queue'] == .1
    await build()
    assert p._current.get() is None


@pytest.mark.asyncio
async def test_failure_propagates_and_context_clears():
    @p.profiled
    async def build():
        raise ValueError('test')
    with pytest.raises(ValueError):
        await build()
    assert p._current.get() is None
