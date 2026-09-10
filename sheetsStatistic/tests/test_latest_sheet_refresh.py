from __future__ import annotations

import asyncio

import pytest

from api.endpoints import sheets


@pytest.fixture(autouse=True)
def clear_refresh_state(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sheets, "_LATEST_REFRESH_DEBOUNCE_SECONDS", 0.01)
    registries = (
        sheets._RNP_SKU_REFRESH_TASKS,
        sheets._RNP_CLUSTER_REFRESH_TASKS,
        sheets._PLANNING_REFRESH_TASKS,
        sheets._PLAN_FACT_REFRESH_TASKS,
        sheets._RNP_SKU_REFRESH_PENDING,
        sheets._RNP_CLUSTER_REFRESH_PENDING,
        sheets._PLANNING_REFRESH_PENDING,
        sheets._PLAN_FACT_REFRESH_PENDING,
    )
    for registry in registries:
        registry.clear()
    yield
    for registry in registries:
        registry.clear()


@pytest.mark.asyncio
async def test_rapid_sku_requests_execute_only_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed: list[str | None] = []

    async def fake_refresh(body: sheets.RefreshRnpSkuRequest) -> None:
        executed.append(body.vendor_code)

    monkeypatch.setattr(sheets, "run_rnp_sku_refresh_in_background", fake_refresh)

    await sheets.refresh_rnp_sku(
        sheets.RefreshRnpSkuRequest(spreadsheet_id="sheet-1", vendor_code="first")
    )
    await sheets.refresh_rnp_sku(
        sheets.RefreshRnpSkuRequest(spreadsheet_id="sheet-1", vendor_code="last")
    )
    await sheets._RNP_SKU_REFRESH_TASKS["sheet-1"]

    assert executed == ["last"]


@pytest.mark.asyncio
async def test_requests_during_refresh_coalesce_to_latest() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    executed: list[str] = []

    async def first_refresh() -> None:
        executed.append("first")
        started.set()
        await release.wait()

    async def stale_refresh() -> None:
        executed.append("stale")

    async def latest_refresh() -> None:
        executed.append("latest")

    task = sheets._schedule_latest_refresh(
        "sheet-1",
        label="test-refresh",
        refresh_factory=first_refresh,
        tasks=sheets._PLANNING_REFRESH_TASKS,
        pending=sheets._PLANNING_REFRESH_PENDING,
    )
    await started.wait()

    sheets._schedule_latest_refresh(
        "sheet-1",
        label="test-refresh",
        refresh_factory=stale_refresh,
        tasks=sheets._PLANNING_REFRESH_TASKS,
        pending=sheets._PLANNING_REFRESH_PENDING,
    )
    sheets._schedule_latest_refresh(
        "sheet-1",
        label="test-refresh",
        refresh_factory=latest_refresh,
        tasks=sheets._PLANNING_REFRESH_TASKS,
        pending=sheets._PLANNING_REFRESH_PENDING,
    )
    release.set()
    await task

    assert executed == ["first", "latest"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("endpoint", "request_factory", "task_registry", "runner_name"),
    (
        (
            sheets.refresh_rnp_cluster,
            lambda: sheets.RefreshRnpClusterRequest(spreadsheet_id="sheet-1"),
            sheets._RNP_CLUSTER_REFRESH_TASKS,
            "run_rnp_cluster_refresh_in_background",
        ),
        (
            sheets.refresh_planning,
            lambda: sheets.RefreshPlanningRequest(spreadsheet_id="sheet-1"),
            sheets._PLANNING_REFRESH_TASKS,
            "run_planning_refresh_in_background",
        ),
        (
            sheets.refresh_plan_fact,
            lambda: sheets.RefreshPlanFactRequest(spreadsheet_id="sheet-1"),
            sheets._PLAN_FACT_REFRESH_TASKS,
            "run_plan_fact_refresh_in_background",
        ),
    ),
)
async def test_rapid_sheet_requests_run_once(
    monkeypatch: pytest.MonkeyPatch,
    endpoint,
    request_factory,
    task_registry,
    runner_name: str,
) -> None:
    executions = 0

    async def fake_runner(*args, **kwargs) -> None:
        nonlocal executions
        executions += 1

    monkeypatch.setattr(sheets, runner_name, fake_runner)

    await endpoint(request_factory())
    await endpoint(request_factory())
    await task_registry["sheet-1"]

    assert executions == 1
