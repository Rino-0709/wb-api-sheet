import ast
from pathlib import Path
from typing import Any

import pytest

from services.sheets.cluster_label_layout import DETAIL_RANGES, validate_label_layout


def layout():
    path = Path(__file__).parents[1] / "services/sheets/rnp_cluster_builder.py"
    builder = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
                   if isinstance(n, ast.AsyncFunctionDef)
                   and n.name == "create_rnp_cluster_sheet")
    start = next(i for i, n in enumerate(builder.body)
                 if isinstance(n, ast.AnnAssign) and n.target.id == "entries")
    end = next(i for i, n in enumerate(builder.body)
               if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
               and n.targets[0].id == "total_rows")
    scope = {"Any": Any, "DATA_START_ROW": 6, "MAX_MEMBERS": 30}
    exec(compile(ast.Module(body=builder.body[start:end + 1], type_ignores=[]),
                 str(path), "exec"), scope)
    return scope, builder


def test_actual_layout_and_label_payload_exclude_static_headers():
    scope, builder = layout()
    validate_label_layout(scope["entries"], scope["detail_ranges"])
    start = next(i for i, n in enumerate(builder.body)
                 if isinstance(n, ast.AnnAssign) and n.target.id == "detail_label_data")
    scope["_member_label"] = lambda index: f"member-{index}"
    exec(compile(ast.Module(body=builder.body[start:start + 2], type_ignores=[]),
                 "label_payload", "exec"), scope)
    assert len(scope["detail_label_data"]) == len(DETAIL_RANGES)
    for payload, (first, last) in zip(scope["detail_label_data"], DETAIL_RANGES.values()):
        assert payload["range"] == f"'РНП по склейке'!A{first}:A{last}"
        assert len(payload["values"]) == 30
    # Guard runs before the first await (including Google reads/writes).
    guard = next(i for i, n in enumerate(builder.body)
                 if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                 and isinstance(n.value.func, ast.Name)
                 and n.value.func.id == "validate_label_layout")
    assert not any(isinstance(n, ast.Await)
                   for stmt in builder.body[:guard] for n in ast.walk(stmt))


def test_shifted_detail_range_is_rejected():
    scope, _ = layout()
    scope["detail_ranges"]["frozen_cost_stock"] = (347, 376)
    with pytest.raises(ValueError):
        validate_label_layout(scope["entries"], scope["detail_ranges"])


def test_static_label_inside_detail_range_is_rejected():
    scope, _ = layout()
    scope["entries"][348 - 6]["label"] = "Static metric"
    with pytest.raises(ValueError):
        validate_label_layout(scope["entries"], scope["detail_ranges"])
