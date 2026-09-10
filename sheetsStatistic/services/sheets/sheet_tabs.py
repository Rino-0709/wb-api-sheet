"""Helpers for keeping spreadsheet tab order and colors stable."""

from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger


# Order and tab colors copied from the prototype workbook.
# Sheets that do not exist in a client spreadsheet are ignored.
PROTOTYPE_TAB_LAYOUT: list[tuple[str, str | None]] = [
    ("РНП по кабинету", "38761D"),
    ("РНП по SKU", "38761D"),
    ("РНП по склейке", "38761D"),
    ("Внешняя реклама и самовыкупы", "B45F06"),
    ("Мои товары", "B45F06"),
    ("Дата", "B45F06"),
    ("Планирование", "BF9000"),
    ("План/Факт", "BF9000"),
    ("__service_config", None),
    ("_Технический", None),
]

TAB_TITLE_ALIASES: dict[str, str] = {
    "План  Факт": "План/Факт",
}


def _canonical_title(title: str) -> str:
    return TAB_TITLE_ALIASES.get(title, title)


def _rgb_color(hex_rgb: str) -> dict[str, float]:
    clean = hex_rgb[-6:]
    return {
        "red": int(clean[0:2], 16) / 255,
        "green": int(clean[2:4], 16) / 255,
        "blue": int(clean[4:6], 16) / 255,
    }


def _prototype_index_map() -> dict[str, int]:
    return {title: index for index, (title, _color) in enumerate(PROTOTYPE_TAB_LAYOUT)}


def _prototype_color_map() -> dict[str, str | None]:
    return {title: color for title, color in PROTOTYPE_TAB_LAYOUT}


async def _run_sync(func: Any) -> Any:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, func)


async def apply_prototype_tab_layout(
    sheets_service: Any,
    spreadsheet_id: str,
) -> None:
    """Apply prototype tab order and colors to existing sheets only."""

    meta = await _run_sync(
        sheets_service.spreadsheets()
        .get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title,index,tabColor))",
        )
        .execute
    )
    sheets = meta.get("sheets", [])
    index_by_title = _prototype_index_map()
    color_by_title = _prototype_color_map()

    matched: list[dict[str, Any]] = []
    for sheet in sheets:
        props = sheet.get("properties", {})
        title = str(props.get("title", ""))
        canonical = _canonical_title(title)
        if canonical in index_by_title:
            matched.append(
                {
                    "sheetId": props["sheetId"],
                    "title": title,
                    "canonical": canonical,
                    "prototypeIndex": index_by_title[canonical],
                    "currentIndex": props.get("index", 0),
                }
            )

    requests: list[dict[str, Any]] = []
    for target_index, item in enumerate(sorted(matched, key=lambda row: row["prototypeIndex"])):
        canonical = item["canonical"]
        properties: dict[str, Any] = {
            "sheetId": item["sheetId"],
            "index": target_index,
        }
        fields = "index"
        color = color_by_title.get(canonical)
        if color:
            properties["tabColor"] = _rgb_color(color)
            fields += ",tabColor"

        requests.append(
            {
                "updateSheetProperties": {
                    "properties": properties,
                    "fields": fields,
                }
            }
        )

    if not requests:
        return

    await _run_sync(
        sheets_service.spreadsheets()
        .batchUpdate(spreadsheetId=spreadsheet_id, body={"requests": requests})
        .execute
    )
    logger.info(f"Applied prototype tab layout to {len(requests)} sheets")
