"""Bounded, ordered values.batchUpdate bodies for the default Google JsonModel."""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from typing import Any


MAX_VALUE_PAYLOAD_BYTES = 1_800_000
MAX_VALUE_RANGES = 500
_CELL_RANGE = re.compile(r"(?P<sheet>.*!)?\$?(?P<col>[A-Z]+)\$?(?P<row>[1-9][0-9]*)(?::\$?[A-Z]+\$?[1-9][0-9]*)?$")


def json_payload_bytes(value: Any) -> int:
    # JsonModel uses json.dumps defaults: ASCII escapes and spaces are on the wire.
    return len(json.dumps(value, allow_nan=False).encode("utf-8"))


def _column_name(number: int) -> str:
    name = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        name = chr(65 + remainder) + name
    return name


class _ValueRange:
    def __init__(self, item: dict[str, Any]) -> None:
        if item.get("majorDimension", "ROWS") != "ROWS":
            raise ValueError("Value batching supports ROWS only")
        match = _CELL_RANGE.fullmatch(item["range"])
        if not match:
            raise ValueError("Value batching requires a cell-based A1 range")
        self.item = item
        self.rows = item["values"]
        self.sheet = match["sheet"] or ""
        self.row = int(match["row"])
        self.col = 0
        for letter in match["col"]:
            self.col = self.col * 26 + ord(letter) - 64
        self.width = max((len(row) for row in self.rows), default=1)
        self.metadata = {key: value for key, value in item.items() if key not in ("range", "values")}
        self.row_prefix = [0]
        for row in self.rows:
            self.row_prefix.append(self.row_prefix[-1] + json_payload_bytes(row) + 2)
        self.size = json_payload_bytes({**item, "values": []}) + self.row_prefix[-1] - (2 if self.rows else 0)
        self.cell_prefixes: dict[int, list[int]] = {}

    def fragment(self, row: int, end_row: int, col: int = 0, end_col: int | None = None) -> dict[str, Any]:
        width = self.width if end_col is None else end_col
        start = f"{_column_name(self.col + col)}{self.row + row}"
        end = f"{_column_name(self.col + max(width, col + 1) - 1)}{self.row + end_row - 1}"
        return {**self.metadata, "range": f"{self.sheet}{start}:{end}", "values": []}

    def row_fragment_size(self, row: int, end_row: int) -> int:
        return json_payload_bytes(self.fragment(row, end_row)) + self.row_prefix[end_row] - self.row_prefix[row] - 2

    def cell_prefix(self, row: int) -> list[int]:
        if row not in self.cell_prefixes:
            prefix = [0]
            for cell in self.rows[row]:
                prefix.append(prefix[-1] + json_payload_bytes(cell) + 2)
            self.cell_prefixes[row] = prefix
        return self.cell_prefixes[row]


def build_value_batches(
    data: list[dict[str, Any]],
    *,
    value_input_option: str,
    max_payload_bytes: int = MAX_VALUE_PAYLOAD_BYTES,
    max_ranges: int = MAX_VALUE_RANGES,
) -> list[dict[str, Any]]:
    """Plan all writes before I/O; split rows/cells without changing write order.

    The byte cap includes the complete JSON body. A cell is never split. After
    dense packing, rebalance towards equal sizes without adding more requests.
    Only ROWS with explicit A1 cell coordinates are supported.
    """
    if value_input_option not in ("RAW", "USER_ENTERED") or max_ranges < 1:
        raise ValueError("Invalid value batch options")
    empty_body = {"valueInputOption": value_input_option, "data": []}
    envelope_size = json_payload_bytes(empty_body)
    if max_payload_bytes <= envelope_size:
        raise ValueError("Payload cap is too small for a values.batchUpdate body")
    ranges = [_ValueRange(item) for item in data]

    def pack(cap: int) -> list[dict[str, Any]]:
        batches: list[dict[str, Any]] = []
        current: list[dict[str, Any]] = []
        current_size = envelope_size

        def flush() -> None:
            nonlocal current, current_size
            if current:
                batches.append({"valueInputOption": value_input_option, "data": current})
            current, current_size = [], envelope_size

        def append(item: dict[str, Any], size: int) -> None:
            nonlocal current_size
            current_size += size + (2 if current else 0)
            current.append(item)

        for source in ranges:
            row = col = 0
            while row < len(source.rows) or not source.rows:
                if len(current) == max_ranges:
                    flush()
                available = cap - current_size - (2 if current else 0)
                if row == col == 0 and source.size <= available:
                    append(source.item, source.size)
                    break

                # Pack as many complete rows as fit before splitting a large row.
                if col == 0 and source.rows:
                    low, high = row, len(source.rows)
                    while low < high:
                        middle = (low + high + 1) // 2
                        if source.row_fragment_size(row, middle) <= available:
                            low = middle
                        else:
                            high = middle - 1
                    if low > row:
                        fragment = source.fragment(row, low)
                        fragment["values"] = source.rows[row:low]
                        append(fragment, source.row_fragment_size(row, low))
                        row = low
                        continue

                if source.rows and col < len(source.rows[row]):
                    packed_cells = False
                    prefix = source.cell_prefix(row)
                    # Range endpoint length may change at Z/AA, so verify the
                    # small candidate found from the serialized cell sizes.
                    overhead = json_payload_bytes(source.fragment(row, row + 1, col, col + 1))
                    end = min(len(prefix) - 1, bisect_right(prefix, prefix[col] + available - overhead) - 1)
                    while end > col:
                        fragment = source.fragment(row, row + 1, col, end)
                        size = json_payload_bytes(fragment) + prefix[end] - prefix[col]
                        if size <= available:
                            fragment["values"] = [source.rows[row][col:end]]
                            append(fragment, size)
                            col = end
                            if col == len(source.rows[row]):
                                row, col = row + 1, 0
                            packed_cells = True
                            break
                        end -= 1
                    if packed_cells:
                        continue

                if current:
                    flush()
                else:
                    raise ValueError("One cell or range metadata exceeds the JSON payload cap")
        flush()
        return batches

    batches = pack(max_payload_bytes)
    if len(batches) > 1:
        low = (sum(json_payload_bytes(body) for body in batches) + len(batches) - 1) // len(batches)
        high = max_payload_bytes
        while high - low > 4096:
            target = (low + high) // 2
            try:
                candidate = pack(target)
            except ValueError:
                low = target + 1
                continue
            if len(candidate) <= len(batches):
                batches, high = candidate, target
            else:
                low = target + 1
    # Guard the size arithmetic against future changes before sending any writes.
    if any(json_payload_bytes(body) > max_payload_bytes for body in batches):
        raise ValueError("Value batching produced an oversized JSON body")
    return batches
