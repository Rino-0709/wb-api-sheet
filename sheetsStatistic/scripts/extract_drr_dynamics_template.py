from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
from collections import Counter
from datetime import datetime, time
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE_XLSX = PROJECT_ROOT / "local_artifacts" / "template_sources" / "drr_prototype.xlsx"
DEFAULT_OUTPUT = PROJECT_ROOT / "sheetsStatistic" / "templates" / "drr_dynamics_template.json.gz"
SOURCE_SHEET_INDEX = 5


def _normalize_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, time):
        return value.strftime("%H:%M:%S")
    return value


def _hex_to_rgb(hex_value: str | None) -> dict[str, float] | None:
    if not hex_value:
        return None
    value = str(hex_value).strip().upper()
    if len(value) == 8:
        value = value[2:]
    if len(value) != 6:
        return None
    return {
        "red": int(value[0:2], 16) / 255.0,
        "green": int(value[2:4], 16) / 255.0,
        "blue": int(value[4:6], 16) / 255.0,
    }


def _border_style(style: str | None) -> str | None:
    mapping = {
        "thin": "SOLID",
        "medium": "SOLID_MEDIUM",
        "thick": "SOLID_THICK",
        "dashed": "DASHED",
        "dotted": "DOTTED",
        "double": "DOUBLE",
        "hair": "DOTTED",
        "mediumDashed": "DASHED",
        "dashDot": "DASHED",
        "mediumDashDot": "DASHED",
        "dashDotDot": "DASHED",
        "mediumDashDotDot": "DASHED",
        "slantDashDot": "DASHED",
    }
    return mapping.get(style or "")


def _extract_borders(cell) -> dict[str, Any] | None:
    borders: dict[str, Any] = {}
    for attr, key in (("top", "top"), ("bottom", "bottom"), ("left", "left"), ("right", "right")):
        side = getattr(cell.border, attr)
        if side is None:
            continue
        style = _border_style(side.style)
        if not style:
            continue
        border: dict[str, Any] = {"style": style}
        color = None
        try:
            color = _hex_to_rgb(side.color.rgb if side.color and side.color.type == "rgb" else None)
        except Exception:
            color = None
        if color:
            border["color"] = color
        borders[key] = border
    return borders or None


def _format_type(pattern: str) -> str | None:
    text = (pattern or "").strip()
    if not text or text == "General":
        return None
    if "%" in text:
        return "PERCENT"
    if "d" in text.lower() or "m" in text.lower() or "y" in text.lower():
        return "DATE"
    return "NUMBER"


def _extract_style(cell) -> dict[str, Any]:
    style: dict[str, Any] = {}

    bg = _hex_to_rgb(getattr(cell.fill.fgColor, "rgb", None)) if cell.fill.fill_type == "solid" else None
    if bg:
        style["backgroundColor"] = bg

    text_format: dict[str, Any] = {}
    if cell.font.bold:
        text_format["bold"] = True
    if cell.font.italic:
        text_format["italic"] = True
    if cell.font.sz:
        text_format["fontSize"] = int(round(float(cell.font.sz)))
    if cell.font.name:
        text_format["fontFamily"] = str(cell.font.name)
    font_color = None
    try:
        font_color = _hex_to_rgb(cell.font.color.rgb if cell.font.color else None)
    except Exception:
        font_color = None
    if font_color:
        text_format["foregroundColor"] = font_color
    if text_format:
        style["textFormat"] = text_format

    if cell.alignment.horizontal:
        style["horizontalAlignment"] = str(cell.alignment.horizontal).upper()
    if cell.alignment.vertical:
        style["verticalAlignment"] = str(cell.alignment.vertical).upper()
    if cell.alignment.wrap_text:
        style["wrapStrategy"] = "WRAP"
    if getattr(cell.alignment, "textRotation", 0):
        style["textRotation"] = {"angle": int(cell.alignment.textRotation)}

    pattern = str(cell.number_format or "").strip()
    fmt_type = _format_type(pattern)
    if fmt_type:
        style["numberFormat"] = {"type": fmt_type, "pattern": pattern}

    borders = _extract_borders(cell)
    if borders:
        style["borders"] = borders

    return style


def _freeze_counts(freeze_panes: Any) -> tuple[int, int]:
    if not freeze_panes:
        return 0, 0
    coord = str(freeze_panes)
    letters = "".join(ch for ch in coord if ch.isalpha())
    digits = "".join(ch for ch in coord if ch.isdigit())
    row = int(digits) if digits else 1
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch.upper()) - 64)
    return max(row - 1, 0), max(col - 1, 0)


def _compress_row_runs(ws) -> list[dict[str, int]]:
    runs: list[dict[str, int]] = []
    for r in range(1, ws.max_row + 1):
        start_c = 1
        prev_style = ws.cell(r, 1).style_id
        for c in range(2, ws.max_column + 1):
            style_id = ws.cell(r, c).style_id
            if style_id != prev_style:
                runs.append(
                    {
                        "row": r,
                        "start_col": start_c,
                        "end_col": c - 1,
                        "style_id": int(prev_style),
                    }
                )
                start_c = c
                prev_style = style_id
        runs.append(
            {
                "row": r,
                "start_col": start_c,
                "end_col": ws.max_column,
                "style_id": int(prev_style),
            }
        )
    return runs


def _compress_dimension_runs(size_map: list[float | None]) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    if not size_map:
        return runs
    start = 1
    prev = size_map[0]
    for index, value in enumerate(size_map[1:], start=2):
        if value != prev:
            runs.append({"start": start, "end": index - 1, "size": prev})
            start = index
            prev = value
    runs.append({"start": start, "end": len(size_map), "size": prev})
    return runs


def extract_template(source_xlsx: str, output_path: str) -> None:
    wb = load_workbook(source_xlsx)
    ws = wb.worksheets[SOURCE_SHEET_INDEX]

    values: list[list[Any]] = []
    style_samples: dict[int, Any] = {}
    style_counter: Counter[int] = Counter()

    for row in ws.iter_rows():
        out_row: list[Any] = []
        for cell in row:
            out_row.append(_normalize_value(cell.value))
            style_counter[int(cell.style_id)] += 1
            style_samples.setdefault(int(cell.style_id), cell)
        values.append(out_row)

    styles = {
        str(style_id): _extract_style(style_samples[style_id])
        for style_id in sorted(style_samples)
    }

    row_heights = _compress_dimension_runs(
        [ws.row_dimensions[i].height for i in range(1, ws.max_row + 1)]
    )
    col_widths = _compress_dimension_runs(
        [ws.column_dimensions[chr(64 + i)].width if i <= 26 else None for i in range(1, 1)]
    )

    def _col_letter(n: int) -> str:
        result = ""
        while n > 0:
            n, rem = divmod(n - 1, 26)
            result = chr(65 + rem) + result
        return result

    col_widths = _compress_dimension_runs(
        [ws.column_dimensions[_col_letter(i)].width for i in range(1, ws.max_column + 1)]
    )

    frozen_rows, frozen_cols = _freeze_counts(ws.freeze_panes)

    payload = {
        "sheet_title": ws.title,
        "max_row": ws.max_row,
        "max_col": ws.max_column,
        "frozen_rows": frozen_rows,
        "frozen_cols": frozen_cols,
        "merged_ranges": [str(rng) for rng in ws.merged_cells.ranges],
        "row_height_runs": row_heights,
        "col_width_runs": col_widths,
        "styles": styles,
        "style_runs": _compress_row_runs(ws),
        "values": values,
    }

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_path, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))

    print(f"Template extracted: {out_path}")
    print(f"styles: {len(styles)}")
    print(f"style_runs: {len(payload['style_runs'])}")
    print(f"rows: {ws.max_row}, cols: {ws.max_column}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extract 'Динамика ДРР' into an internal template file")
    parser.add_argument("--source-xlsx", default=DEFAULT_SOURCE_XLSX)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    extract_template(args.source_xlsx, args.output)
