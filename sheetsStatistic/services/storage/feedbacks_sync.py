from __future__ import annotations

from datetime import datetime, timezone
from config import settings

from services.storage.feedbacks_db import FeedbacksDbService
from services.storage.funnel_db import FunnelDbService
from services.wildberries.feedbacks import FeedbacksService


async def sync_feedbacks_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
) -> None:
    if not settings.enable_feedbacks_sync:
        return
    db = FeedbacksDbService()
    await db.ensure_tables()
    articles = await FunnelDbService().get_unique_articles(spreadsheet_id)
    nm_ids = [int(article["nmId"]) for article in articles if article.get("nmId")]
    rows = await FeedbacksService(wb_api_key).fetch_latest_for_nmids(nm_ids)
    await db.replace_all(spreadsheet_id=spreadsheet_id, rows=rows)


async def sync_feedbacks_chunk_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    offset: int = 0,
    limit: int = 10,
    latest_per_nm: int = 10,
    max_retry_wait_seconds: float | None = 10.0,
) -> dict[str, int]:
    if not settings.enable_feedbacks_sync:
        return {"processed_nm_ids": 0, "rows": 0, "total_nm_ids": 0}
    db = FeedbacksDbService()
    await db.ensure_tables()
    articles = await FunnelDbService().get_unique_articles(spreadsheet_id)
    nm_ids = [int(article["nmId"]) for article in articles if article.get("nmId")]
    chunk = nm_ids[offset : offset + limit]
    if not chunk:
        return {
            "processed_nm_ids": 0,
            "rows": 0,
            "total_nm_ids": len(nm_ids),
        }

    rows = await FeedbacksService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
    ).fetch_latest_for_nmids(
        chunk,
        latest_per_nm=latest_per_nm,
    )
    await db.replace_nmids(
        spreadsheet_id=spreadsheet_id,
        nm_ids=chunk,
        rows=rows,
    )
    return {
        "processed_nm_ids": len(chunk),
        "rows": len(rows),
        "total_nm_ids": len(nm_ids),
    }


async def sync_feedbacks_status_to_db(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    offset: int,
    is_answered: bool,
    latest_per_nm: int = 10,
    max_retry_wait_seconds: float | None = 10.0,
) -> dict[str, int]:
    """Fetch one status for one SKU and preserve progress between Basic-token calls."""
    if not settings.enable_feedbacks_sync:
        return {"processed_nm_ids": 0, "rows": 0, "total_nm_ids": 0}
    db = FeedbacksDbService()
    await db.ensure_tables()
    articles = await FunnelDbService().get_unique_articles(spreadsheet_id)
    nm_ids = [int(article["nmId"]) for article in articles if article.get("nmId")]
    if offset >= len(nm_ids):
        return {"processed_nm_ids": 0, "rows": 0, "total_nm_ids": len(nm_ids)}

    nm_id = nm_ids[offset]
    rows = await FeedbacksService(
        wb_api_key,
        max_retry_wait_seconds=max_retry_wait_seconds,
    ).fetch_latest_for_nmid_status(
        nm_id=nm_id,
        is_answered=is_answered,
        latest_per_nm=latest_per_nm,
    )
    if not is_answered:
        await db.replace_nmid_status(
            spreadsheet_id=spreadsheet_id,
            nm_id=nm_id,
            is_answered=False,
            rows=rows,
        )
    else:
        existing = await db.get_rows_for_nm(spreadsheet_id, nm_id)
        merged = _merge_latest_rows(existing, rows, limit=latest_per_nm)
        await db.replace_nmids(
            spreadsheet_id=spreadsheet_id,
            nm_ids=[nm_id],
            rows=merged,
        )
    return {
        "processed_nm_ids": 1,
        "rows": len(rows),
        "total_nm_ids": len(nm_ids),
    }


def _feedback_created_at(row: dict) -> datetime:
    value = str(row.get("createdDate") or "").strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _merge_latest_rows(
    existing: list[dict],
    incoming: list[dict],
    *,
    limit: int,
) -> list[dict]:
    # Incoming rows win ties when a previously unanswered review has just
    # received an answer but keeps the same feedback id and createdDate.
    rows = list(incoming) + list(existing)
    rows.sort(key=_feedback_created_at, reverse=True)
    result: list[dict] = []
    seen_ids: set[str] = set()
    for row in rows:
        feedback_id = str(row.get("feedbackId") or "").strip()
        if feedback_id and feedback_id in seen_ids:
            continue
        if feedback_id:
            seen_ids.add(feedback_id)
        normalized = dict(row)
        normalized["reviewRank"] = len(result) + 1
        result.append(normalized)
        if len(result) >= limit:
            break
    return result
