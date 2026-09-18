from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date
from typing import Any

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import ManualInputValue
from database.session import get_session


class ManualInputsDbService:
    _tables_ready = False

    async def ensure_tables(self) -> None:
        if self.__class__._tables_ready:
            return
        await create_tables()
        self.__class__._tables_ready = True

    async def save_planning_batch(
        self, spreadsheet_id: str, report_date: date,
        items: list[dict[str, Any]], telegram_id: int | None = None,
    ) -> None:
        """Commit a bounded planning edit as one transaction, including clears."""
        await self.ensure_tables()
        cleared = []
        payload = []
        for item in items:
            if item["value"] in (None, ""):
                cleared.append((item["entity_key"], item["field_key"]))
            else:
                payload.append({
                    "spreadsheet_id": spreadsheet_id, "telegram_id": telegram_id,
                    "entity_type": "planning_variant", "report_date": report_date,
                    "entity_key": item["entity_key"], "field_key": item["field_key"],
                    "value_json": json.dumps(item["value"], ensure_ascii=False, allow_nan=False),
                })
        async with get_session() as session:
            if cleared:
                await session.execute(delete(ManualInputValue).where(
                    ManualInputValue.spreadsheet_id == spreadsheet_id,
                    ManualInputValue.entity_type == "planning_variant",
                    ManualInputValue.report_date == report_date,
                    tuple_(ManualInputValue.entity_key, ManualInputValue.field_key).in_(cleared),
                ))
            if payload:
                stmt = insert(ManualInputValue).values(payload)
                await session.execute(stmt.on_conflict_do_update(
                    constraint="uq_manual_input_value_sheet_scope",
                    set_={"telegram_id": stmt.excluded.telegram_id,
                          "value_json": stmt.excluded.value_json, "updated_at": func.now()},
                ))

    async def save_value(
        self,
        spreadsheet_id: str,
        entity_type: str,
        entity_key: str,
        field_key: str,
        report_date: date,
        value: Any,
        telegram_id: int | None = None,
    ) -> None:
        await self.ensure_tables()

        async with get_session() as session:
            if value in (None, ""):
                await session.execute(
                    delete(ManualInputValue).where(
                        ManualInputValue.spreadsheet_id == spreadsheet_id,
                        ManualInputValue.entity_type == entity_type,
                        ManualInputValue.entity_key == entity_key,
                        ManualInputValue.field_key == field_key,
                        ManualInputValue.report_date == report_date,
                    )
                )
                return

            payload = {
                "spreadsheet_id": spreadsheet_id,
                "telegram_id": telegram_id,
                "entity_type": entity_type,
                "entity_key": entity_key,
                "field_key": field_key,
                "report_date": report_date,
                "value_json": json.dumps(value, ensure_ascii=False),
            }
            stmt = insert(ManualInputValue).values(payload)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_manual_input_value_sheet_scope",
                set_={
                    "telegram_id": stmt.excluded.telegram_id,
                    "value_json": stmt.excluded.value_json,
                    "updated_at": func.now(),
                },
            )
            await session.execute(stmt)

    async def get_values(
        self,
        spreadsheet_id: str,
        entity_type: str,
        entity_key: str,
        field_keys: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        await self.ensure_tables()

        async with get_session() as session:
            stmt = (
                select(ManualInputValue)
                .where(
                    ManualInputValue.spreadsheet_id == spreadsheet_id,
                    ManualInputValue.entity_type == entity_type,
                    ManualInputValue.entity_key == entity_key,
                )
                .order_by(
                    ManualInputValue.field_key.asc(),
                    ManualInputValue.report_date.asc(),
                )
            )
            field_keys_list = list(field_keys or [])
            if field_keys_list:
                stmt = stmt.where(ManualInputValue.field_key.in_(field_keys_list))

            result = await session.execute(stmt)
            rows = list(result.scalars().all())

        items: list[dict[str, Any]] = []
        for row in rows:
            try:
                value = json.loads(row.value_json)
            except Exception:
                value = row.value_json
            items.append(
                {
                    "field_key": row.field_key,
                    "report_date": row.report_date,
                    "value": value,
                }
            )
        return items


    async def get_values_multi_entity_types(
        self,
        spreadsheet_id: str,
        entity_types: list[str],
        entity_key: str,
    ) -> list[dict[str, Any]]:
        """Load values for multiple entity_types in a single DB query."""
        await self.ensure_tables()

        async with get_session() as session:
            stmt = (
                select(ManualInputValue)
                .where(
                    ManualInputValue.spreadsheet_id == spreadsheet_id,
                    ManualInputValue.entity_type.in_(entity_types),
                    ManualInputValue.entity_key == entity_key,
                )
                .order_by(
                    ManualInputValue.entity_type.asc(),
                    ManualInputValue.field_key.asc(),
                    ManualInputValue.report_date.asc(),
                )
            )
            result = await session.execute(stmt)
            rows = list(result.scalars().all())

        items: list[dict[str, Any]] = []
        for row in rows:
            try:
                value = json.loads(row.value_json)
            except Exception:
                value = row.value_json
            items.append(
                {
                    "entity_type": row.entity_type,
                    "field_key": row.field_key,
                    "report_date": row.report_date,
                    "value": value,
                }
            )
        return items
