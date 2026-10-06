import copy
import math
import random
import re

import pytest
from googleapiclient.model import JsonModel

from services.sheets.value_batches import build_value_batches, json_payload_bytes


def written_cells(data):
    for item in data:
        match = re.match(r"(.*!)?\$?([A-Z]+)\$?(\d+)", item["range"])
        column = 0
        for letter in match[2]:
            column = column * 26 + ord(letter) - 64
        for row_index, row in enumerate(item["values"], int(match[3])):
            for column_index, value in enumerate(row, column):
                yield match[1], row_index, column_index, value


def assert_roundtrip(data, batches, cap, max_ranges=500):
    assert list(written_cells(data)) == list(written_cells([
        item for body in batches for item in body["data"]
    ]))
    for body in batches:
        assert len(JsonModel().serialize(body).encode("utf-8")) <= cap
        assert len(body["data"]) <= max_ranges


def test_payload_size_matches_google_ascii_encoding():
    body = {"valueInputOption": "USER_ENTERED", "data": [{
        "range": "'\u0420\u041d\u041f'!A1:F1",
        "values": [['=IF(A1="";"\u0442\u0435\u0441\u0442";"\U0001f600")', "", 0, None, False, 1.125]],
    }]}
    assert json_payload_bytes(body) == len(JsonModel().serialize(body).encode("utf-8"))
    assert build_value_batches(body["data"], value_input_option="USER_ENTERED") == [body]


@pytest.mark.parametrize("cap", [700, 2500, 15000])
def test_splits_long_rows_preserving_column_positions_and_inputs(cap):
    data = [{"range": "'Sheet ! with ''quotes'''!$Y$999:$DT$1001", "majorDimension": "ROWS",
             "values": [[f'=IF(A1="";"\u044f";"{index}")' * 3 for index in range(100)],
                        [None, "", 0, False, 3.5], []]}]
    original = copy.deepcopy(data)
    batches = build_value_batches(data, value_input_option="USER_ENTERED", max_payload_bytes=cap)
    assert_roundtrip(data, batches, cap)
    assert data == original


@pytest.mark.parametrize("seed", range(12))
def test_mixed_ragged_ranges_and_overlaps_keep_write_order(seed):
    rng = random.Random(seed)
    cells = [0, False, "", None, "=SUM(A1:A3)", "\u043f\u0440\u0438\u0431\u044b\u043b\u044c" * 9, 12.345]
    data = [{"range": f"'Sheet'!Y{index + 9}", "values": [
        [rng.choice(cells) for _ in range(rng.randrange(1, 30))]
        for _ in range(rng.randrange(1, 30))
    ]} for index in range(5)]
    cap = rng.randint(900, 5000)
    batches = build_value_batches(data, value_input_option="RAW", max_payload_bytes=cap, max_ranges=5)
    assert_roundtrip(data, batches, cap, max_ranges=5)
    assert all(body["valueInputOption"] == "RAW" for body in batches)


def test_exact_byte_boundary_does_not_add_another_request():
    data = [{"range": "S!A1", "values": [["x" * 400]]},
            {"range": "S!A2", "values": [["y" * 400]]}]
    cap = json_payload_bytes({"valueInputOption": "RAW", "data": data})
    batches = build_value_batches(data, value_input_option="RAW", max_payload_bytes=cap)
    assert len(batches) == 1
    assert_roundtrip(data, batches, cap)


def test_balances_last_batch_without_more_requests():
    data = [{"range": "S!A1:A1300", "values": [["x" * 100] for _ in range(1300)]}]
    cap = 100_000
    batches = build_value_batches(data, value_input_option="RAW", max_payload_bytes=cap)
    sizes = [json_payload_bytes(body) for body in batches]
    assert len(batches) == math.ceil(sum(sizes) / cap) == 2
    assert max(sizes) / min(sizes) < 1.15
    assert_roundtrip(data, batches, cap)


def test_range_count_still_limited_when_payload_is_small():
    data = [{"range": f"S!A{row}", "values": [[row]]} for row in range(1, 1002)]
    batches = build_value_batches(data, value_input_option="RAW")
    assert len(batches) == 3
    assert_roundtrip(data, batches, 1_800_000)


@pytest.mark.parametrize("data", [[], [{"range": "S!A1", "values": []}],
                                  [{"range": "S!A1", "values": [[], [], []]}]])
def test_empty_inputs(data):
    assert_roundtrip(data, build_value_batches(data, value_input_option="RAW"), 1_800_000)


def test_single_oversized_cell_is_rejected_before_returning_any_writes():
    data = [{"range": "S!A1:B1", "values": [[1, "private-value" * 200]]}]
    with pytest.raises(ValueError, match="One cell or range metadata") as error:
        build_value_batches(data, value_input_option="RAW", max_payload_bytes=1000)
    assert "private-value" not in str(error.value)


@pytest.mark.parametrize("item", [
    {"range": "S!A1", "values": [[1]], "majorDimension": "COLUMNS"},
    {"range": "named_range", "values": [[1]]},
    {"range": "S!A1", "values": [[float("nan")]]},
])
def test_unsupported_input_rejected(item):
    with pytest.raises(ValueError):
        build_value_batches([item], value_input_option="RAW")
