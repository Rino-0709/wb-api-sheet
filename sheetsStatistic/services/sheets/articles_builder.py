from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from config import settings
from database.models import FunnelDaily, SupplierOrderRaw, SupplierSaleRaw, WarehouseSnapshot
from database.session import get_session
from services.storage.funnel_db import FunnelDbService
from services.storage.nm_cost_history_db import NmCostHistoryService
from services.wildberries.images import wb_image_formula
from utils.date_utils import msk_today


async def create_articles_sheet(builder: Any, sid: str, sheet_id: int) -> None:
    """Refresh data rows on 'Мои товары' while preserving template structure."""
    self = builder
    SHEET_TITLE = "Мои товары"
    FIRST_DATA_ROW = 4
    INPUT_COST_COL = 17   # Q
    HISTORY_START_COL = 19  # S
    MIN_HISTORY_END_COL = 50  # AX

    def _col_letter(n: int) -> str:
        result = ""
        while n > 0:
            n, rem = divmod(n - 1, 26)
            result = chr(65 + rem) + result
        return result

    grid_column_count = MIN_HISTORY_END_COL
    cluster_sheet_id: int | None = None
    tech_sheet_present = False
    try:
        spreadsheet_meta = await self._run_sync(
            self._svc.spreadsheets().get(
                spreadsheetId=sid,
                fields="sheets(properties(sheetId,title,gridProperties.columnCount))",
            ).execute
        )
        for sheet_meta in spreadsheet_meta.get("sheets", []):
            props = sheet_meta.get("properties", {})
            title = str(props.get("title") or "").strip()
            if title == "РНП по склейке":
                try:
                    cluster_sheet_id = int(props.get("sheetId"))
                except (TypeError, ValueError):
                    cluster_sheet_id = None
            elif title == "_Технический":
                tech_sheet_present = True
            if title == SHEET_TITLE:
                grid_column_count = max(
                    int(props.get("gridProperties", {}).get("columnCount", MIN_HISTORY_END_COL) or MIN_HISTORY_END_COL),
                    MIN_HISTORY_END_COL,
                )
    except Exception as exc:
        logger.warning(f"Мои товары: failed to read sheet column count: {exc}")

    history_end_col = MIN_HISTORY_END_COL
    try:
        header_resp = await self._run_sync(
            self._svc.spreadsheets().values().get(
                spreadsheetId=sid,
                range=f"'{SHEET_TITLE}'!Q3:{_col_letter(grid_column_count)}3",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
        headers = (header_resp.get("values", [[]]) or [[]])[0]
        for offset in range(2, len(headers) - 1, 2):
            cost_header = str(headers[offset] or "").strip()
            date_header = str(headers[offset + 1] or "").strip()
            if cost_header != "Себестоимость" or date_header != "Дата":
                break
            history_end_col = INPUT_COST_COL + offset + 1
    except Exception as exc:
        logger.warning(f"Мои товары: failed to read history headers: {exc}")

    if history_end_col % 2 != 0:
        history_end_col -= 1
    HISTORY_VALUE_COL_COUNT = history_end_col - INPUT_COST_COL + 1
    DATA_COL_COUNT = history_end_col
    LAST_COL_LETTER = _col_letter(DATA_COL_COUNT)
    COST_COLS = tuple(
        [_col_letter(INPUT_COST_COL)]
        + [_col_letter(col) for col in range(HISTORY_START_COL, history_end_col + 1, 2)]
    )

    def _variant_key(nm_id: Any, barcode: Any = "", vendor: Any = "", size: Any = "") -> str:
        nm_text = str(nm_id or "").strip()
        barcode_text = str(barcode or "").strip()
        vendor_text = str(vendor or "").strip()
        size_text = str(size or "").strip()
        if barcode_text:
            return f"{nm_text}|barcode:{barcode_text}"
        return f"{nm_text}|vendor:{vendor_text}|size:{size_text}"

    def _is_truthy(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        return text not in {"false", "0", "нет", "no", "ложь", ""}

    def _clean_cost(value: Any) -> Any:
        if isinstance(value, (int, float)):
            return round(float(value), 2)
        normalized = str(value or "").replace(" ", "").replace(",", ".").strip()
        if not normalized:
            return ""
        try:
            return round(float(normalized), 2)
        except ValueError:
            return ""

    def _parse_history_date(value: Any) -> date | None:
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if isinstance(value, datetime):
            return value.date()
        try:
            serial = float(value)
            if 30000 <= serial <= 60000:
                return date(1899, 12, 30) + timedelta(days=int(serial))
        except (TypeError, ValueError):
            pass
        text = str(value).strip()
        if not text:
            return None
        for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        return None

    # ── 1. Read existing rows ─────────────────────────────────────────────
    try:
        existing_resp = await self._run_sync(
            self._svc.spreadsheets().values().get(
                spreadsheetId=sid,
                range=f"'{SHEET_TITLE}'!A4:{LAST_COL_LETTER}",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute
        )
        existing_rows = existing_resp.get("values", [])
    except Exception as exc:
        logger.warning(f"Мои товары: failed to read existing rows: {exc}")
        existing_rows = []

    sheet_was_empty = not any(
        len(row) > 7 and str(row[7]).strip() not in ("", "0")  # H column = nm_id
        for row in existing_rows
    )

    # Map: variant_key -> saved fields, plus nm_id -> first-seen variant row.
    # We always trust the active sheet layout (A=photo, B=barcode, ..., P=active)
    # and ignore old layouts that may have lived under different column orders.
    existing_by_variant: dict[str, dict[str, Any]] = {}
    existing_by_nmid: dict[str, dict[str, Any]] = {}
    existing_order: list[str] = []  # variant_keys in original order
    for row in existing_rows:
        if len(row) < 8:
            continue
        nm_text = str(row[7]).strip()
        if not nm_text or not nm_text.replace(".", "").replace(",", "").isdigit():
            continue
        try:
            nm_id_int = int(float(nm_text))
        except (TypeError, ValueError):
            continue
        barcode = str(row[1]).strip() if len(row) > 1 and row[1] not in ("", None) else ""
        group_1 = row[4] if len(row) > 4 else ""
        group_2 = row[5] if len(row) > 5 else ""
        cluster = row[6] if len(row) > 6 else ""
        box_qty = row[8] if len(row) > 8 else ""
        supplier_days = row[9] if len(row) > 9 else ""
        wb_days = row[10] if len(row) > 10 else ""
        decision_days = row[11] if len(row) > 11 else ""
        vendor = str(row[12]).strip() if len(row) > 12 and row[12] not in ("", None) else ""
        size = str(row[13]).strip() if len(row) > 13 and row[13] not in ("", None) else ""
        raw_cost = row[14] if len(row) > 14 else ""
        active_value = row[15] if len(row) > 15 and row[15] not in ("", None) else None
        history_raw = row[16:16 + HISTORY_VALUE_COL_COUNT] if len(row) > 16 else []
        saved = {
            "barcode": barcode,
            "vendor": vendor,
            "size": size,
            "group_1": group_1,
            "group_2": group_2,
            "cluster": cluster,
            "box_qty": box_qty,
            "supplier_days": supplier_days,
            "wb_days": wb_days,
            "decision_days": decision_days,
            "active": (_is_truthy(active_value) if active_value is not None else None),
            "cost": _clean_cost(raw_cost),
            "history_raw": history_raw,  # raw cost/date pairs as read
        }
        key = _variant_key(nm_id_int, barcode, vendor, size)
        if key not in existing_by_variant:
            existing_by_variant[key] = saved
            existing_order.append(key)
        existing_by_nmid.setdefault(str(nm_id_int), saved)

    # ── 2. Load fresh nm_id list ─────────────────────────────────────────
    unique_articles = await self._get_unique_articles_from_funnel(sid)
    base_by_nm: dict[int, dict[str, Any]] = {}
    for article in unique_articles:
        nm_id_raw = article.get("nmId", "")
        if nm_id_raw in ("", None):
            continue
        try:
            nm_id_int = int(nm_id_raw)
        except (TypeError, ValueError):
            continue
        base_by_nm[nm_id_int] = {
            "brand": article.get("brandName", ""),
            "category": article.get("subjectName", ""),
            "nm_id": nm_id_int,
            "vendor": article.get("vendorCode", ""),
            "barcode": "",
            "size": "",
        }

    variants_by_key: dict[str, dict[str, Any]] = {}
    for nm_id_int, base in base_by_nm.items():
        variants_by_key[_variant_key(nm_id_int, vendor=base.get("vendor", ""))] = dict(base)

    recent_ordered_nm_ids: set[int] = set()
    recent_activity_window_loaded = False
    try:
        async with get_session() as session:
            warehouse_rows = (
                await session.execute(
                    select(WarehouseSnapshot).where(WarehouseSnapshot.spreadsheet_id == sid).order_by(
                        WarehouseSnapshot.report_date.desc(), WarehouseSnapshot.id.desc()
                    )
                )
            ).scalars().all()
            sale_rows = []
            if not settings.reduced_service_mode:
                sale_rows = (
                    await session.execute(
                        select(SupplierSaleRaw).where(SupplierSaleRaw.spreadsheet_id == sid).order_by(
                            SupplierSaleRaw.report_date.desc(), SupplierSaleRaw.id.desc()
                        )
                    )
                ).scalars().all()
            order_rows = (
                await session.execute(
                    select(SupplierOrderRaw).where(SupplierOrderRaw.spreadsheet_id == sid).order_by(
                        SupplierOrderRaw.report_date.desc(), SupplierOrderRaw.id.desc()
                    )
                )
            ).scalars().all()
            recent_activity_from = msk_today() - timedelta(days=13)
            recent_funnel_rows = (
                await session.execute(
                    select(FunnelDaily.nm_id).where(
                        FunnelDaily.spreadsheet_id == sid,
                        FunnelDaily.report_date >= recent_activity_from,
                        FunnelDaily.report_date <= msk_today(),
                        FunnelDaily.order_count > 0,
                    ).distinct()
                )
            ).all()
            for nm_row in recent_funnel_rows:
                try:
                    recent_ordered_nm_ids.add(int(nm_row[0]))
                except (TypeError, ValueError):
                    continue
            if recent_funnel_rows:
                recent_activity_window_loaded = True

        def _upsert_variant(*, nm_id: int, barcode: str = "", vendor: str = "",
                            size: str = "", brand: str = "", category: str = "") -> None:
            if nm_id <= 0:
                return
            base = base_by_nm.get(nm_id, {})
            row = {
                "nm_id": nm_id,
                "barcode": barcode,
                "brand": brand or base.get("brand", ""),
                "category": category or base.get("category", ""),
                "vendor": vendor or base.get("vendor", ""),
                "size": size,
            }
            key = _variant_key(nm_id, barcode, row["vendor"], size)
            current = variants_by_key.get(key, {})
            variants_by_key[key] = {**row, **{k: v for k, v in current.items() if v not in ("", None)}}

        for row in warehouse_rows:
            _upsert_variant(
                nm_id=int(row.nm_id or 0),
                barcode=str(row.barcode or ""),
                vendor=str(row.vendor_code or row.sa or ""),
                size=str(row.tech_size or row.size or ""),
                brand=str(row.brand or ""),
                category=str(row.subject_name or ""),
            )
        for row in sale_rows:
            _upsert_variant(
                nm_id=int(row.nm_id or 0),
                barcode=str(row.barcode or ""),
                vendor=str(row.supplier_article or ""),
                size=str(row.tech_size or ""),
                brand=str(row.brand or ""),
                category=str(row.subject or row.category or ""),
            )
        for row in order_rows:
            if row.report_date and row.report_date >= recent_activity_from:
                try:
                    recent_ordered_nm_ids.add(int(row.nm_id or 0))
                    recent_activity_window_loaded = True
                except (TypeError, ValueError):
                    pass
            _upsert_variant(
                nm_id=int(row.nm_id or 0),
                barcode=str(row.barcode or ""),
                vendor=str(row.supplier_article or ""),
                size=str(row.tech_size or ""),
                brand=str(row.brand or ""),
                category=str(row.subject or row.category or ""),
            )
    except Exception as exc:
        logger.warning(f"Мои товары: size variants loading skipped: {exc}")

    # If a real-variant exists (with size or barcode), drop the bare nm-only fallback.
    nm_ids_with_real_variants = {
        int(item.get("nm_id") or 0)
        for item in variants_by_key.values()
        if item.get("barcode") or item.get("size")
    }
    articles = [
        item for item in variants_by_key.values()
        if not (
            int(item.get("nm_id") or 0) in nm_ids_with_real_variants
            and not item.get("barcode")
            and not item.get("size")
        )
    ]

    # ── 4. Decide row order ──────────────────────────────────────────────
    # Profit lookup (used either as full sort key on first fill, or as
    # tiebreaker for newly-appeared articles).
    profit_by_nm: dict[int, float] = {}
    try:
        funnel_rows = await FunnelDbService().get_rows_upto(sid, msk_today())
        for row in funnel_rows:
            nm_id_int = int(row.nm_id or 0)
            if nm_id_int <= 0:
                continue
            saved = existing_by_nmid.get(str(nm_id_int), {})
            cost = float(saved.get("cost") or 0.0)
            profit_by_nm[nm_id_int] = (
                profit_by_nm.get(nm_id_int, 0.0)
                + float(row.buyout_sum or 0.0)
                - int(row.buyout_count or 0) * cost
            )
    except Exception as exc:
        logger.warning(f"Мои товары: profit calc skipped: {exc}")

    articles_by_key: dict[str, dict[str, Any]] = {
        _variant_key(
            int(item["nm_id"]),
            item.get("barcode", ""),
            item.get("vendor", ""),
            item.get("size", ""),
        ): item
        for item in articles
    }

    if sheet_was_empty:
        # First fill: sort everything by profit desc, then by vendor for stability.
        ordered_keys = sorted(
            articles_by_key.keys(),
            key=lambda k: (
                -float(profit_by_nm.get(int(articles_by_key[k]["nm_id"]), 0.0)),
                str(articles_by_key[k].get("vendor") or ""),
            ),
        )
    else:
        # Subsequent rebuilds: keep existing order; append new articles by profit desc.
        ordered_keys = [k for k in existing_order if k in articles_by_key]
        seen = set(ordered_keys)
        new_keys = [k for k in articles_by_key.keys() if k not in seen]
        new_keys.sort(
            key=lambda k: (
                -float(profit_by_nm.get(int(articles_by_key[k]["nm_id"]), 0.0)),
                str(articles_by_key[k].get("vendor") or ""),
            ),
        )
        ordered_keys.extend(new_keys)

    # ── 5. Build rows + collect cost history ─────────────────────────────
    def _photo_formula(nm_id: int) -> str:
        return wb_image_formula(nm_id, image_size="c246x328", height=28, width=21)

    def _nm_link_formula(nm_id: int) -> str:
        return f'=HYPERLINK("https://www.wildberries.ru/catalog/{nm_id}/detail.aspx";"{nm_id}")'

    def _display_size(value: Any) -> str:
        text = str(value or "").strip()
        return "-" if text in {"", "0"} else text

    def _current_cost_formula(row_num: int) -> str:
        cells = ";".join(f"{col}{row_num}" for col in COST_COLS)
        return f'=IFERROR(INDEX(FILTER({{{cells}}};{{{cells}}}<>"");1);"")'

    def _normalize_history(saved_history_raw: list[Any]) -> list[Any]:
        """
        Pad/truncate saved Q:last-history-col values to the current history width.
        Drops pairs where either cost or date is empty, then prepends an empty
        Q:R input buffer.
        """
        target_len = HISTORY_VALUE_COL_COUNT
        normalized = list(saved_history_raw or [])
        if len(normalized) < target_len:
            normalized.extend(["" for _ in range(target_len - len(normalized))])
        normalized = normalized[:target_len]
        # If something was sitting in Q/R (input buffer) — promote it to be the
        # newest history pair (the same logic Apps Script applies on edit).
        if any(value not in ("", None) for value in normalized[:2]):
            normalized = ["", ""] + normalized[:target_len - 2]
        # Compact: keep only valid (cost, date) pairs.
        valid_pairs: list[Any] = []
        for idx in range(2, target_len, 2):
            cost_value = normalized[idx]
            date_value = normalized[idx + 1] if idx + 1 < target_len else ""
            if cost_value in ("", None) or date_value in ("", None):
                continue
            valid_pairs.extend([cost_value, date_value])
        result = ["", ""] + valid_pairs
        while len(result) < target_len:
            result.append("")
        return result[:target_len]

    article_rows: list[list[Any]] = []
    cost_history_entries: list[tuple[int, date, float]] = []
    for row_offset, key in enumerate(ordered_keys):
        article = articles_by_key[key]
        nm_id_int = int(article["nm_id"])
        row_num = FIRST_DATA_ROW + row_offset
        saved = existing_by_variant.get(key) or existing_by_nmid.get(str(nm_id_int), {})
        history = _normalize_history(list(saved.get("history_raw") or []))

        # Collect (nm_id, date, cost) pairs for the DB.
        for pair_idx in range(2, len(history), 2):
            cost_raw = history[pair_idx]
            date_raw = history[pair_idx + 1] if pair_idx + 1 < len(history) else ""
            if cost_raw in ("", None) or date_raw in ("", None):
                continue
            try:
                cost_value = float(str(cost_raw).replace(",", ".").replace(" ", ""))
            except (TypeError, ValueError):
                continue
            date_obj = _parse_history_date(date_raw)
            if date_obj is None:
                continue
            cost_history_entries.append((nm_id_int, date_obj, cost_value))

        default_active = True
        if recent_activity_window_loaded:
            default_active = nm_id_int in recent_ordered_nm_ids
        saved_active = saved.get("active")
        article_rows.append([
            _photo_formula(nm_id_int),                      # A
            article.get("barcode", ""),                     # B (from API)
            article.get("brand", ""),                       # C
            article.get("category", ""),                    # D
            saved.get("group_1", ""),                       # E
            saved.get("group_2", ""),                       # F
            saved.get("cluster", ""),                       # G
            _nm_link_formula(nm_id_int),                    # H
            saved.get("box_qty", ""),                       # I
            saved.get("supplier_days", ""),                 # J
            saved.get("wb_days", ""),                       # K
            saved.get("decision_days", ""),                 # L
            article.get("vendor", ""),                      # M
            _display_size(article.get("size", "")),         # N
            _current_cost_formula(row_num),                 # O
            (default_active if saved_active is None else bool(saved_active)),  # P
            *history,                                       # Q..last-history-col
        ])
        # Pad to exactly DATA_COL_COUNT just in case.
        if len(article_rows[-1]) < DATA_COL_COUNT:
            article_rows[-1].extend([""] * (DATA_COL_COUNT - len(article_rows[-1])))

    data_rows = max(len(article_rows), 1)

    def _my_products_validation_requests(end_row: int) -> list[dict[str, Any]]:
        return [
            {
                "setDataValidation": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 3,        # row 4 (0-based)
                        "endRowIndex": end_row,
                        "startColumnIndex": 15,    # column P (0-based)
                        "endColumnIndex": 16,
                    },
                    "rule": {
                        "condition": {"type": "BOOLEAN"},
                        "strict": True,
                        "showCustomUi": True,
                    },
                }
            },
            {
                "setDataValidation": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 3,        # row 4 (0-based)
                        "endRowIndex": end_row,
                        "startColumnIndex": 17,    # column R (0-based)
                        "endColumnIndex": 18,
                    },
                    "rule": {
                        "condition": {"type": "DATE_IS_VALID"},
                        "strict": True,
                        "showCustomUi": True,
                    },
                }
            },
        ]

    # ── 6. Keep row capacity and validations in one structural request ──
    # The template ships with rowCount=2502; only grow if we need more.
    target_row_count = max(2502, data_rows + FIRST_DATA_ROW)
    structural_requests: list[dict[str, Any]] = [
        {
            "updateSheetProperties": {
                "properties": {
                    "sheetId": sheet_id,
                    "gridProperties": {"rowCount": target_row_count},
                },
                "fields": "gridProperties.rowCount",
            }
        }
    ]
    if article_rows:
        p_end_row = max(4 + len(article_rows), target_row_count)
        structural_requests.extend(_my_products_validation_requests(p_end_row))

    if cluster_sheet_id is not None:
        structural_requests.append({
            "setDataValidation": {
                "range": {
                    "sheetId": cluster_sheet_id,
                    "startRowIndex": 0,
                    "endRowIndex": 2,
                    "startColumnIndex": 0,
                    "endColumnIndex": 2,
                },
                "rule": {
                    "condition": {
                        "type": "ONE_OF_RANGE",
                        "values": [
                            {"userEnteredValue": "='_Технический'!$A$4:$A$500"}
                        ],
                    },
                    "inputMessage": "Выберите склейку из списка или введите новую, если она только что появилась в 'Мои товары'.",
                    "strict": False,
                    "showCustomUi": True,
                },
            }
        })

    try:
        await self._run_sync(
            self._svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": structural_requests},
            ).execute
        )
    except Exception as exc:
        logger.warning(f"Мои товары: failed to apply structural updates: {exc}")

    # Clear the existing data area so old rows don't linger if the article
    # count shrunk. Header (rows 1-3) is never touched.
    try:
        await self._run_sync(
            self._svc.spreadsheets().values().clear(
                spreadsheetId=sid,
                range=f"'{SHEET_TITLE}'!A4:{LAST_COL_LETTER}",
            ).execute
        )
    except Exception as exc:
        logger.warning(f"Мои товары: failed to clear data area: {exc}")

    # ── Write the data rows ──────────────────────────────────────────────
    if article_rows:
        values_payload = [{
            "range": f"'{SHEET_TITLE}'!A4",
            "values": article_rows,
        }]
        if tech_sheet_present:
            values_payload.append({
                "range": "'_Технический'!A4",
                "values": [[
                    '=ARRAY_CONSTRAIN(UNIQUE({IFERROR(FILTER(TO_TEXT(\'Мои товары\'!$E$4:$E);TO_TEXT(\'Мои товары\'!$E$4:$E)<>"";\'Мои товары\'!$P$4:$P=TRUE);"");IFERROR(FILTER(TO_TEXT(\'Мои товары\'!$F$4:$F);TO_TEXT(\'Мои товары\'!$F$4:$F)<>"";\'Мои товары\'!$P$4:$P=TRUE);"");IFERROR(FILTER(TO_TEXT(\'Мои товары\'!$G$4:$G);TO_TEXT(\'Мои товары\'!$G$4:$G)<>"";\'Мои товары\'!$P$4:$P=TRUE);"")});500;1)'
                ]],
            })

        await self._run_sync(
            self._svc.spreadsheets().values().batchUpdate(
                spreadsheetId=sid,
                body={
                    "valueInputOption": "USER_ENTERED",
                    "data": values_payload,
                },
            ).execute
        )

        # Re-apply validation after the final values write. Google Sheets keeps
        # the boolean value either way, but without BOOLEAN validation users see
        # plain TRUE/FALSE instead of checkboxes.
        try:
            await self._run_sync(
                self._svc.spreadsheets().batchUpdate(
                    spreadsheetId=sid,
                    body={"requests": _my_products_validation_requests(p_end_row)},
                ).execute
            )
        except Exception as exc:
            logger.warning(f"Мои товары: failed to re-apply checkbox validation: {exc}")

    # ── 7. Sync nm_cost_history ──────────────────────────────────────────
    try:
        saved_count = await NmCostHistoryService().replace_all(
            spreadsheet_id=sid,
            entries=cost_history_entries,
            telegram_id=getattr(self, "_telegram_id", None),
        )
        logger.info(
            f"nm_cost_history: synced {saved_count} entries "
            f"from '{SHEET_TITLE}'"
        )
    except Exception as exc:
        logger.warning(f"nm_cost_history: full sync skipped: {exc}")

    logger.success(
        f"Мои товары: refreshed {len(article_rows)} articles "
        f"(template provides structure, only data rows updated)"
    )
