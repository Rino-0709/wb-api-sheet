"""Exact matching for the single SKU/group selected in external-ad column H."""

from __future__ import annotations

import re
from typing import Any


EXTERNAL_SHEET = "'Внешняя реклама и самовыкупы'"


def normalize_external_target(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        value = str(int(value)) if value.is_integer() else format(value, ".15g")
    return re.sub(r" +", " ", str(value).replace("\xa0", " ")).strip(" ").lower()


def external_target_matches(value: Any, target: Any) -> bool:
    normalized = normalize_external_target(target)
    return bool(normalized) and normalize_external_target(value) == normalized


def _normalized_target_expr(ref: str) -> str:
    return f'LOWER(TRIM(SUBSTITUTE({ref}&"";CHAR(160);" ")))'


def _date_expr(ref: str) -> str:
    return (
        f'IFERROR({ref}+0;'
        f'IFERROR(DATE(VALUE(RIGHT({ref};4));VALUE(MID({ref};4;2));'
        f'VALUE(LEFT({ref};2)));0))'
    )


def external_marketing_formula(date_ref: str, target_refs: list[str]) -> str:
    """Sum each matching placement once, spread over inclusive start/end dates.

    H is one dropdown value, not a substring or wildcard pattern. A group and
    any of its members can match, but their union must not multiply the budget.
    Empty H remains cabinet-wide and is not allocated to individual reports.
    """
    if not target_refs:
        return "=0"
    start_ref = f"{EXTERNAL_SHEET}!$B$5:$B$1000"
    end_ref = f"{EXTERNAL_SHEET}!$C$5:$C$1000"
    budget_ref = f"{EXTERNAL_SHEET}!$G$5:$G$1000"
    target = _normalized_target_expr(f"{EXTERNAL_SHEET}!$H$5:$H$1000")
    matches = "+".join(
        f"({target}={_normalized_target_expr(ref)})"
        for ref in dict.fromkeys(target_refs)
    )
    start, end, day = _date_expr(start_ref), _date_expr(end_ref), _date_expr(date_ref)
    return (
        '=IFERROR(SUMPRODUCT('
        f'({start_ref}<>"")*({end_ref}<>"")*'
        f'({start}>0)*({end}>={start})*({start}<={day})*({end}>={day})*'
        f'({target}<>"")*(({matches})>0)*({budget_ref}>0)*'
        f'IFERROR({budget_ref}/({end}-{start}+1);0));0)'
    )
