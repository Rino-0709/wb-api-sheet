import pytest
from services.sheets import cluster_formula_cache as cache


@pytest.fixture(autouse=True)
def reset():
    cache._layouts.clear()
    yield
    cache._layouts.clear()


def test_only_successful_identical_fast_layout_is_reusable():
    key = cache.signature(4,'E','AN',6,[['=A1', '']])
    assert not cache.reusable(cache.take('sheet'),key,fast=True,layout_changed=False)
    cache.remember('sheet',key)
    previous = cache.take('sheet')
    assert cache.reusable(previous,key,fast=True,layout_changed=False)
    assert not cache.reusable(previous,key,fast=False,layout_changed=False)
    assert not cache.reusable(previous,key,fast=True,layout_changed=True)
    assert cache.take('sheet') is None  # no success -> no proof retained


def test_same_width_different_formulas_are_not_reused():
    a = cache.signature(4,'E','F',6,[['=A1','=B1']])
    b = cache.signature(4,'E','F',6,[['=A1','=C1']])
    assert not cache.reusable(a,b,fast=True,layout_changed=False)
    assert a != cache.signature(4,'F','G',6,[['=A1','=B1']])


def test_workbooks_isolated_and_cache_bounded():
    cache.remember('one','signature')
    assert cache.take('two') is None
    for i in range(300):
        cache.remember(str(i),'signature')
    assert len(cache._layouts)==256
    assert cache.take('one') is None
