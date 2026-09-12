import ast
from pathlib import Path
from typing import Any


def test_oos_row_is_blank_without_shifting_layout_and_is_cleared():
    path = Path(__file__).parents[1] / "services/sheets/rnp_cluster_builder.py"
    source = path.read_text(encoding="utf-8")
    builder = next(n for n in ast.parse(source).body
                   if isinstance(n, ast.AsyncFunctionDef)
                   and n.name == "create_rnp_cluster_sheet")
    start = next(i for i, n in enumerate(builder.body)
                 if isinstance(n, ast.AnnAssign) and n.target.id == "entries")
    end = next(i for i, n in enumerate(builder.body)
               if isinstance(n, ast.Assign)
               and isinstance(n.targets[0], ast.Name)
               and n.targets[0].id == "total_rows")
    # Execute the actual layout declaration without Google or database calls.
    scope = {"Any": Any, "DATA_START_ROW": 6, "MAX_MEMBERS": 30}
    exec(compile(ast.Module(body=builder.body[start:end + 1], type_ignores=[]),
                 str(path), "exec"), scope)
    row = scope["entries"][431 - 6]
    assert row["type"] == "blank" and row["label"] == ""
    assert scope["entries"][432 - 6]["key"] == "moving_total"
    assert scope["entries"][341 - 6]["key"] == "cpo"
    assert scope["entries"][342 - 6]["key"] == "cps"
    from services.sheets.cluster_ad_costs import SERVER_AD_KEYS
    for number, key in enumerate(SERVER_AD_KEYS, 332):
        assert scope["entries"][number - 6]["key"] == key
        assert key not in scope["detail_ranges"]
    assert "cpo" not in scope["detail_ranges"]
    assert "cps" not in scope["detail_ranges"]
    assert scope["total_rows"] == 706
    cleanup = next(n for n in builder.body if isinstance(n, ast.Assign)
                   and isinstance(n.targets[0], ast.Name)
                   and n.targets[0].id == "removed_cluster_rows")
    exec(compile(ast.Module(body=[cleanup], type_ignores=[]), str(path), "exec"), scope)
    assert 431 in scope["removed_cluster_rows"]
    assert "days_to_oos" not in source
