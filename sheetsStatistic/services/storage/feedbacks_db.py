from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import FeedbackLatest
from database.session import get_session

_POSTGRES_SAFE_BATCH_SIZE = 1000


def _row_to_payload(
    spreadsheet_id: str,
    row: dict[str, Any],
    telegram_id: int | None = None,
) -> dict[str, Any]:
    return {
        "spreadsheet_id": spreadsheet_id,
        "telegram_id": telegram_id,
        "nm_id": int(row.get("nmId") or 0),
        "review_rank": int(row.get("reviewRank") or 0),
        "feedback_id": str(row.get("feedbackId", "") or ""),
        "created_date": str(row.get("createdDate", "") or ""),
        "product_valuation": int(row.get("productValuation") or 0),
        "user_name": str(row.get("userName", "") or ""),
        "state": str(row.get("state", "") or ""),
        "is_answered": str(row.get("isAnswered", "") or ""),
        "order_status": str(row.get("orderStatus", "") or ""),
        "matching_size": str(row.get("matchingSize", "") or ""),
        "subject_name": str(row.get("subjectName", "") or ""),
        "color": str(row.get("color", "") or ""),
        "text": str(row.get("text", "") or ""),
        "pros": str(row.get("pros", "") or ""),
        "cons": str(row.get("cons", "") or ""),
        "answer_text": str(row.get("answerText", "") or ""),
        "bables": str(row.get("bables", "") or ""),
        "photo_count": int(row.get("photoCount") or 0),
        "has_video": str(row.get("hasVideo", "") or ""),
        "was_viewed": str(row.get("wasViewed", "") or ""),
        "last_order_created_at": str(row.get("lastOrderCreatedAt", "") or ""),
        "last_order_shk_id": str(row.get("lastOrderShkId", "") or ""),
        "parent_feedback_id": str(row.get("parentFeedbackId", "") or ""),
        "child_feedback_id": str(row.get("childFeedbackId", "") or ""),
    }


class FeedbacksDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    async def replace_all(
        self,
        spreadsheet_id: str,
        rows: list[dict[str, Any]],
        telegram_id: int | None = None,
    ) -> None:
        payloads = [_row_to_payload(spreadsheet_id, row, telegram_id) for row in rows]
        async with get_session() as session:
            await session.execute(
                delete(FeedbackLatest).where(
                    FeedbackLatest.spreadsheet_id == spreadsheet_id,
                )
            )
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                await session.execute(insert(FeedbackLatest).values(batch))

    async def replace_nmids(
        self,
        spreadsheet_id: str,
        nm_ids: list[int],
        rows: list[dict[str, Any]],
        telegram_id: int | None = None,
    ) -> None:
        payloads = [_row_to_payload(spreadsheet_id, row, telegram_id) for row in rows]
        async with get_session() as session:
            if nm_ids:
                await session.execute(
                    delete(FeedbackLatest).where(
                        FeedbackLatest.spreadsheet_id == spreadsheet_id,
                        FeedbackLatest.nm_id.in_(nm_ids),
                    )
                )
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                await session.execute(insert(FeedbackLatest).values(batch))

    async def replace_nmid_status(
        self,
        *,
        spreadsheet_id: str,
        nm_id: int,
        is_answered: bool,
        rows: list[dict[str, Any]],
        telegram_id: int | None = None,
    ) -> None:
        payloads = [_row_to_payload(spreadsheet_id, row, telegram_id) for row in rows]
        status_value = "да" if is_answered else "нет"
        async with get_session() as session:
            await session.execute(
                delete(FeedbackLatest).where(
                    FeedbackLatest.spreadsheet_id == spreadsheet_id,
                    FeedbackLatest.nm_id == nm_id,
                    FeedbackLatest.is_answered == status_value,
                )
            )
            if payloads:
                await session.execute(insert(FeedbackLatest).values(payloads))

    async def get_rows(self, spreadsheet_id: str) -> list[dict[str, Any]]:
        async with get_session() as session:
            result = await session.execute(
                select(FeedbackLatest)
                .where(FeedbackLatest.spreadsheet_id == spreadsheet_id)
                .order_by(
                    FeedbackLatest.nm_id.asc(),
                    FeedbackLatest.review_rank.asc(),
                    FeedbackLatest.created_date.desc(),
                )
            )
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for model in models:
            rows.append(
                {
                    "nmId": model.nm_id,
                    "reviewRank": model.review_rank,
                    "feedbackId": model.feedback_id,
                    "createdDate": model.created_date,
                    "productValuation": model.product_valuation,
                    "userName": model.user_name,
                    "state": model.state,
                    "isAnswered": model.is_answered,
                    "orderStatus": model.order_status,
                    "matchingSize": model.matching_size,
                    "subjectName": model.subject_name,
                    "color": model.color,
                    "text": model.text,
                    "pros": model.pros,
                    "cons": model.cons,
                    "answerText": model.answer_text,
                    "bables": model.bables,
                    "photoCount": model.photo_count,
                    "hasVideo": model.has_video,
                    "wasViewed": model.was_viewed,
                    "lastOrderCreatedAt": model.last_order_created_at,
                    "lastOrderShkId": model.last_order_shk_id,
                    "parentFeedbackId": model.parent_feedback_id,
                    "childFeedbackId": model.child_feedback_id,
                }
            )
        return rows

    async def get_rows_for_nm(self, spreadsheet_id: str, nm_id: int) -> list[dict[str, Any]]:
        async with get_session() as session:
            result = await session.execute(
                select(FeedbackLatest)
                .where(
                    FeedbackLatest.spreadsheet_id == spreadsheet_id,
                    FeedbackLatest.nm_id == int(nm_id or 0),
                )
                .order_by(
                    FeedbackLatest.review_rank.asc(),
                    FeedbackLatest.created_date.desc(),
                )
            )
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for model in models:
            rows.append(
                {
                    "nmId": model.nm_id,
                    "reviewRank": model.review_rank,
                    "feedbackId": model.feedback_id,
                    "createdDate": model.created_date,
                    "productValuation": model.product_valuation,
                    "userName": model.user_name,
                    "state": model.state,
                    "isAnswered": model.is_answered,
                    "orderStatus": model.order_status,
                    "matchingSize": model.matching_size,
                    "subjectName": model.subject_name,
                    "color": model.color,
                    "text": model.text,
                    "pros": model.pros,
                    "cons": model.cons,
                    "answerText": model.answer_text,
                    "bables": model.bables,
                    "photoCount": model.photo_count,
                    "hasVideo": model.has_video,
                    "wasViewed": model.was_viewed,
                    "lastOrderCreatedAt": model.last_order_created_at,
                    "lastOrderShkId": model.last_order_shk_id,
                    "parentFeedbackId": model.parent_feedback_id,
                    "childFeedbackId": model.child_feedback_id,
                }
            )
        return rows

    async def get_rows_for_nms(
        self,
        spreadsheet_id: str,
        nm_ids: list[int] | set[int],
    ) -> list[dict[str, Any]]:
        nm_id_set = {int(nm_id) for nm_id in (nm_ids or []) if int(nm_id or 0) > 0}
        if not nm_id_set:
            return []
        async with get_session() as session:
            result = await session.execute(
                select(FeedbackLatest)
                .where(
                    FeedbackLatest.spreadsheet_id == spreadsheet_id,
                    FeedbackLatest.nm_id.in_(sorted(nm_id_set)),
                )
                .order_by(
                    FeedbackLatest.nm_id.asc(),
                    FeedbackLatest.review_rank.asc(),
                    FeedbackLatest.created_date.desc(),
                )
            )
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for model in models:
            rows.append(
                {
                    "nmId": model.nm_id,
                    "reviewRank": model.review_rank,
                    "feedbackId": model.feedback_id,
                    "createdDate": model.created_date,
                    "productValuation": model.product_valuation,
                    "userName": model.user_name,
                    "state": model.state,
                    "isAnswered": model.is_answered,
                    "orderStatus": model.order_status,
                    "matchingSize": model.matching_size,
                    "subjectName": model.subject_name,
                    "color": model.color,
                    "text": model.text,
                    "pros": model.pros,
                    "cons": model.cons,
                    "answerText": model.answer_text,
                    "bables": model.bables,
                    "photoCount": model.photo_count,
                    "hasVideo": model.has_video,
                    "wasViewed": model.was_viewed,
                    "lastOrderCreatedAt": model.last_order_created_at,
                    "lastOrderShkId": model.last_order_shk_id,
                    "parentFeedbackId": model.parent_feedback_id,
                    "childFeedbackId": model.child_feedback_id,
                }
            )
        return rows
