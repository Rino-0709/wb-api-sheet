from __future__ import annotations

import gzip
import json
import os
from pathlib import Path

import pytest

os.environ["FERNET_KEY"] = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
os.environ["BOT_TOKEN"] = "test-bot-token"
os.environ["DEBUG"] = "false"

from scripts import build_warehouse_accounting_sheet as wh
from scripts.build_warehouse_accounting_sheet import ArticleBlockMeta


def _load_template() -> dict:
    path = Path(__file__).resolve().parents[1] / "templates" / "warehouse_accounting_template.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module")
def template() -> dict:
    return _load_template()


def _copy_paste_pairs(requests: list[dict]) -> set[tuple[int, int, int]]:
    pairs: set[tuple[int, int, int]] = set()
    for request in requests:
        copy_paste = request.get("copyPaste")
        if not copy_paste:
            continue
        source = copy_paste["source"]
        destination = copy_paste["destination"]
        pairs.add(
            (
                int(source["startRowIndex"]) + 1,
                int(destination["startRowIndex"]) + 1,
                int(destination["endRowIndex"]) - int(destination["startRowIndex"]),
            )
        )
    return pairs


def _row_height_map(requests: list[dict]) -> dict[tuple[int, int], int]:
    result: dict[tuple[int, int], int] = {}
    for request in requests:
        update = request.get("updateDimensionProperties")
        if not update:
            continue
        if update["range"].get("dimension") != "ROWS":
            continue
        start_row = int(update["range"]["startIndex"]) + 1
        end_row = int(update["range"]["endIndex"])
        result[(start_row, end_row)] = int(update["properties"]["pixelSize"])
    return result


@pytest.mark.parametrize(
    ("block_metas", "expected_pairs", "expected_heights"),
    [
        (
            [
                ArticleBlockMeta(start_row=8, detail_count=0),
                ArticleBlockMeta(start_row=11, detail_count=2),
                ArticleBlockMeta(start_row=16, detail_count=1),
            ],
                {
                    # Block 2
                    (8, 11, 1),
                    (9, 12, 1),
                    (10, 13, 1),
                    (11, 14, 2),
                    # Block 3
                    (8, 16, 1),
                    (9, 17, 1),
                    (10, 18, 1),
                    (11, 19, 1),
                },
            {
                (8, 8): 32,
                (9, 10): 17,
                (11, 11): 32,
                (12, 15): 17,
                (16, 16): 32,
                (17, 19): 17,
            },
        ),
        (
            [
                # Reordered articles with wildly different numbers of sizes.
                ArticleBlockMeta(start_row=20, detail_count=4),
                ArticleBlockMeta(start_row=27, detail_count=0),
                ArticleBlockMeta(start_row=30, detail_count=3),
            ],
                {
                    (8, 20, 1),
                    (9, 21, 1),
                    (10, 22, 1),
                    (11, 23, 4),
                    (8, 27, 1),
                    (9, 28, 1),
                    (10, 29, 1),
                    (8, 30, 1),
                    (9, 31, 1),
                    (10, 32, 1),
                    (11, 33, 3),
                },
            {
                (20, 20): 32,
                (21, 26): 17,
                (27, 27): 32,
                (28, 29): 17,
                (30, 30): 32,
                (31, 35): 17,
            },
        ),
    ],
)
def test_data_block_format_requests_follow_block_shapes(
    template: dict,
    block_metas: list[ArticleBlockMeta],
    expected_pairs: set[tuple[int, int, int]],
    expected_heights: dict[tuple[int, int], int],
) -> None:
    requests = wh._build_data_block_format_requests(
        123,
        template,
        active_col_count=33,
        block_metas=block_metas,
    )

    pairs = _copy_paste_pairs(requests)
    heights = _row_height_map(requests)

    for pair in expected_pairs:
        assert pair in pairs

    for row_range, pixel_size in expected_heights.items():
        assert heights.get(row_range) == pixel_size


def test_data_block_format_requests_restore_canonical_source_rows(template: dict) -> None:
    requests = wh._build_data_block_format_requests(
        123,
        template,
        active_col_count=33,
        block_metas=[ArticleBlockMeta(start_row=40, detail_count=2)],
    )

    source_row_style_targets = set()
    for request in requests:
        repeat = request.get("repeatCell")
        if not repeat:
            continue
        row = int(repeat["range"]["startRowIndex"]) + 1
        source_row_style_targets.add(row)

    assert {8, 9, 10, 11}.issubset(source_row_style_targets)
