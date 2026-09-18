from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends
from loguru import logger
from pydantic import BaseModel, Field, ConfigDict, model_validator
from sqlalchemy import select

from api.deps import verify_sheet_api_key
from database.models import UserSheet
from database.session import get_session
from services.storage.manual_inputs_db import ManualInputsDbService

router = APIRouter(prefix="/api/v1/sheets/manual-inputs", tags=["Manual Inputs"])


class ManualInputSaveRequest(BaseModel):
    spreadsheet_id: str
    entity_type: str
    entity_key: str
    field_key: str
    report_date: date
    value: Any | None = None


class ManualInputSaveResponse(BaseModel):
    saved: bool
    message: str


PLANNING_FIELDS = {"month_plan_qty", "avg_check", "buyout_pct", "internal_ads", "external_ads"} | {
    f"day_{day:02d}" for day in range(1, 32)
}


class PlanningBatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    entity_key: str = Field(min_length=1, max_length=255)
    field_key: str
    value: float | str | None = None

    @model_validator(mode="after")
    def validate_field(self):
        if self.field_key not in PLANNING_FIELDS:
            raise ValueError("Unsupported planning field")
        if isinstance(self.value, str) and self.value != "":
            raise ValueError("Planning values must be numbers or blank")
        return self


class PlanningBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spreadsheet_id: str = Field(min_length=1)
    report_date: date
    items: list[PlanningBatchItem] = Field(min_length=1, max_length=1800)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.report_date.day != 1:
            raise ValueError("Planning date must be the first day of the month")
        keys = [(item.entity_key, item.field_key) for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate planning field")
        if len({item.entity_key for item in self.items}) > 50:
            raise ValueError("At most 50 planning rows per request")
        return self


class PlanningBatchResponse(BaseModel):
    saved: bool
    saved_count: int


@router.post("/save-planning-batch", response_model=PlanningBatchResponse,
             dependencies=[Depends(verify_sheet_api_key)])
async def save_planning_batch(body: PlanningBatchRequest) -> PlanningBatchResponse:
    async with get_session() as session:
        telegram_id = (await session.execute(
            select(UserSheet.telegram_id).where(UserSheet.spreadsheet_id == body.spreadsheet_id)
        )).scalar_one_or_none()
    await ManualInputsDbService().save_planning_batch(
        spreadsheet_id=body.spreadsheet_id,
        report_date=body.report_date,
        items=[item.model_dump() for item in body.items],
        telegram_id=telegram_id,
    )
    return PlanningBatchResponse(saved=True, saved_count=len(body.items))


class ManualInputLoadRequest(BaseModel):
    spreadsheet_id: str
    entity_type: str
    entity_key: str
    field_keys: list[str] = Field(default_factory=list)


class ManualInputItem(BaseModel):
    field_key: str
    report_date: date
    value: Any | None = None


class ManualInputLoadResponse(BaseModel):
    items: list[ManualInputItem]


@router.post(
    "/save",
    response_model=ManualInputSaveResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Save a manual user-entered value to PostgreSQL",
)
async def save_manual_input(body: ManualInputSaveRequest) -> ManualInputSaveResponse:
    logger.info(
        "manual-inputs/save request: "
        f"spreadsheet_id={body.spreadsheet_id} "
        f"entity_type={body.entity_type} "
        f"entity_key={body.entity_key} "
        f"field_key={body.field_key} "
        f"report_date={body.report_date}"
    )

    telegram_id: int | None = None
    async with get_session() as session:
        result = await session.execute(
            select(UserSheet.telegram_id).where(
                UserSheet.spreadsheet_id == body.spreadsheet_id
            )
        )
        telegram_id = result.scalar_one_or_none()

    await ManualInputsDbService().save_value(
        spreadsheet_id=body.spreadsheet_id,
        entity_type=body.entity_type,
        entity_key=body.entity_key,
        field_key=body.field_key,
        report_date=body.report_date,
        value=body.value,
        telegram_id=telegram_id,
    )
    return ManualInputSaveResponse(saved=True, message="Manual input saved")


@router.post(
    "/load",
    response_model=ManualInputLoadResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Load manual user-entered values from PostgreSQL",
)
async def load_manual_inputs(body: ManualInputLoadRequest) -> ManualInputLoadResponse:
    logger.info(
        "manual-inputs/load request: "
        f"spreadsheet_id={body.spreadsheet_id} "
        f"entity_type={body.entity_type} "
        f"entity_key={body.entity_key}"
    )
    items = await ManualInputsDbService().get_values(
        spreadsheet_id=body.spreadsheet_id,
        entity_type=body.entity_type,
        entity_key=body.entity_key,
        field_keys=body.field_keys,
    )
    return ManualInputLoadResponse(
        items=[
            ManualInputItem(
                field_key=item["field_key"],
                report_date=item["report_date"],
                value=item["value"],
            )
            for item in items
        ]
    )
