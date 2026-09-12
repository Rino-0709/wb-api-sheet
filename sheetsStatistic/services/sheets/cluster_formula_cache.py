"""Bounded, process-local proof of a successfully installed formula layout.

Restart or failed build deliberately loses the proof and forces a full write.
No workbook values or credentials are stored here.
"""
from collections import OrderedDict
import hashlib
import json

_layouts = OrderedDict()
_MAX_LAYOUTS = 256


def take(spreadsheet_id):
    return _layouts.pop(spreadsheet_id, None)


def signature(sheet_id, first_col, last_col, start_row, matrix):
    return hashlib.sha256(json.dumps(
        [sheet_id, first_col, last_col, start_row, matrix],
        ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def reusable(previous, current, *, fast, layout_changed):
    return bool(fast and not layout_changed and previous == current)


def remember(spreadsheet_id, value):
    _layouts[spreadsheet_id] = value
    _layouts.move_to_end(spreadsheet_id)
    while len(_layouts) > _MAX_LAYOUTS:
        _layouts.popitem(last=False)
