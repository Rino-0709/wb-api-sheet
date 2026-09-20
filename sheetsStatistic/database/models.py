"""
ORM models for sheetsStatistic.

Shares the PostgreSQL database with telegramBot.
We extend it with new tables: user_sheets, update_log.

The `users` table is owned by telegramBot — we reference it but
never drop/alter it here. We use separate tables to stay decoupled.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Float,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Declarative base for sheetsStatistic models."""


class WBRequestBudget(Base):
    __tablename__ = "wb_request_budget"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_allowed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WBRequestPage(Base):
    __tablename__ = "wb_request_page"
    scope: Mapped[str] = mapped_column(String(200), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)


def _enum_values(enum_cls: type[enum.Enum]) -> list[str]:
    return [member.value for member in enum_cls]


# ── Enums ─────────────────────────────────────────────────────────────────────


class UpdateStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


class ClientPlatform(str, enum.Enum):
    TELEGRAM = "telegram"
    MAX = "max"
    MANUAL = "manual"


class ClientStatus(str, enum.Enum):
    NEW = "new"
    BACKFILLING = "backfilling"
    ACTIVE = "active"
    GRACE_PERIOD = "grace_period"
    PAUSED_NONPAYMENT = "paused_nonpayment"
    FAILED = "failed"
    ARCHIVED = "archived"


class SecretType(str, enum.Enum):
    WB_API_KEY = "wb_api_key"
    WB_ANALYTICS_KEY = "wb_analytics_key"
    WB_ADVERT_KEY = "wb_advert_key"
    API_KEY = "api_key"
    OTHER = "other"


class SubscriptionState(str, enum.Enum):
    PENDING = "pending"
    ACTIVE = "active"
    GRACE_PERIOD = "grace_period"
    PAST_DUE = "past_due"
    CANCELED = "canceled"
    EXPIRED = "expired"


class PaymentState(str, enum.Enum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"
    REFUNDED = "refunded"


class PaymentProvider(str, enum.Enum):
    YOOKASSA = "yookassa"
    MANUAL = "manual"
    OTHER = "other"


class SyncJobType(str, enum.Enum):
    INITIAL_BACKFILL = "initial_backfill"
    NIGHTLY_UPDATE = "nightly_update"
    INTERACTIVE_REFRESH = "interactive_refresh"
    MANUAL_REBUILD = "manual_rebuild"
    MANUAL_INPUT_SYNC = "manual_input_sync"


class SyncJobStatus(str, enum.Enum):
    QUEUED = "queued"
    RUNNING = "running"
    RATE_LIMITED = "rate_limited"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELED = "canceled"


# ── Models ────────────────────────────────────────────────────────────────────


class UserSheet(Base):
    """
    Maps one named WB cabinet to its owner and Google Sheet.

    One row per cabinet; telegram_id is the owner, id is the job scope. We store:
    - spreadsheet_id   — the Google Sheets file ID
    - spreadsheet_url  — shareable URL returned to the bot
    - wb_api_key_encrypted — Fernet-encrypted key (mirrored from bot DB for convenience)
    """

    __tablename__ = "user_sheets"
    __table_args__ = (
        UniqueConstraint("telegram_id", "seller_sid", name="uq_cabinet_owner_seller"),
        UniqueConstraint("seller_sid", name="uq_cabinet_seller"),
    )

    cabinet_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    seller_sid: Mapped[str | None] = mapped_column(String(128), nullable=True)
    client_id: Mapped[int | None] = mapped_column(
        ForeignKey("client_account.id"), unique=True, nullable=True
    )
    link_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, index=True
    )

    spreadsheet_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    spreadsheet_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Encrypted WB API key (Fernet)
    wb_api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Whether this user is currently active (subscription active)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Update scheduling: offset in minutes from midnight UTC (= user_id % 1440)
    update_offset_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    update_logs: Mapped[list[UpdateLog]] = relationship(
        back_populates="user_sheet", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<UserSheet telegram_id={self.telegram_id} sheet={self.spreadsheet_id}>"


class CabinetDailyDigest(Base):
    __tablename__ = "cabinet_daily_digest"

    cabinet_id: Mapped[int] = mapped_column(ForeignKey("user_sheets.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    last_report_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_error: Mapped[str | None] = mapped_column(String(100), nullable=True)


class UpdateLog(Base):
    """
    One row per scheduled update attempt per user.

    Tracks success/failure, timing, and the summary stats
    that are included in the Telegram notification.
    """

    __tablename__ = "update_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_sheet_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("user_sheets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    status: Mapped[UpdateStatus] = mapped_column(
        Enum(UpdateStatus), default=UpdateStatus.PENDING, nullable=False
    )

    # Basic stats written to the Telegram notification
    total_orders_rub: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_sales_rub: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    top_product_name: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    top_product_orders: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Error details on failure
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Relationships
    user_sheet: Mapped[UserSheet] = relationship(back_populates="update_logs")

    def __repr__(self) -> str:
        return (
            f"<UpdateLog id={self.id} user_sheet_id={self.user_sheet_id} "
            f"status={self.status}>"
        )


class FunnelDaily(Base):
    """
    Raw daily funnel data per spreadsheet × date × nmId.

    This is the first raw WB dataset we cache in PostgreSQL instead of treating
    Google Sheets as the only storage layer.
    """

    __tablename__ = "funnel_daily"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "report_date",
            "nm_id",
            name="uq_funnel_daily_sheet_date_nm",
        ),
        Index("ix_funnel_daily_sheet_date", "spreadsheet_id", "report_date"),
        Index("ix_funnel_daily_sheet_nm_date", "spreadsheet_id", "nm_id", "report_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    nm_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    vendor_code: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    brand: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    subject: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    open_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cart_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    add_to_cart_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cart_to_order_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    buyout_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    stocks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    order_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    order_sum: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    buyout_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    buyout_sum: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cancel_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cancel_sum: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    feedback_rating: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    spp_discount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    spp_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    def __repr__(self) -> str:
        return (
            f"<FunnelDaily spreadsheet_id={self.spreadsheet_id} "
            f"date={self.report_date} nm_id={self.nm_id}>"
        )


class AdCampaignDaily(Base):
    """Raw ad-campaign stats per spreadsheet × date × advertId × nmId."""

    __tablename__ = "ad_campaign_daily"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "report_date",
            "advert_id",
            "nm_id",
            name="uq_ad_campaign_daily_sheet_date_ad_nm",
        ),
        Index("ix_ad_campaign_daily_sheet_date", "spreadsheet_id", "report_date"),
        Index(
            "ix_ad_campaign_daily_sheet_nm_date",
            "spreadsheet_id",
            "nm_id",
            "report_date",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    advert_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    nm_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    imt_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    nm_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    advert_type: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    cpm: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    views: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ctr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    clicks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cpc: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    spend: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    atbs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    basket_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    shks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    order_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    sum_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class AdCampaignFetchDay(Base):
    """Marks days for which WB advertising data was fetched successfully."""

    __tablename__ = "ad_campaign_fetch_day"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "report_date",
            name="uq_ad_campaign_fetch_day_sheet_date",
        ),
        Index(
            "ix_ad_campaign_fetch_day_sheet_date",
            "spreadsheet_id",
            "report_date",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)
    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class WarehouseSnapshot(Base):
    """Warehouse remains snapshot rows per spreadsheet × report_date."""

    __tablename__ = "warehouse_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "report_date",
            "nm_id",
            "warehouse_name",
            "barcode",
            "tech_size",
            name="uq_warehouse_snapshot_sheet_date_nm_wh_barcode_tech",
        ),
        Index("ix_warehouse_snapshot_sheet_date", "spreadsheet_id", "report_date"),
        Index(
            "ix_warehouse_snapshot_sheet_nm_date",
            "spreadsheet_id",
            "nm_id",
            "report_date",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    nm_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    vendor_code: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    barcode: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    subject_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    warehouse_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    volume: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tech_size: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    brand: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    size: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    sa: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class PaidStorageDaily(Base):
    """WB paid storage report rows per spreadsheet and report date."""

    __tablename__ = "paid_storage_daily"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "report_date",
            "nm_id",
            "office_id",
            "gi_id",
            "chrt_id",
            "barcode",
            "original_date",
            name="uq_paid_storage_daily_sheet_scope",
        ),
        Index("ix_paid_storage_daily_sheet_date", "spreadsheet_id", "report_date"),
        Index(
            "ix_paid_storage_daily_sheet_nm_date",
            "spreadsheet_id",
            "nm_id",
            "report_date",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    original_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    tariff_fix_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    tariff_lower_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    office_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    warehouse: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    warehouse_coef: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    log_warehouse_coef: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    gi_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chrt_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    size: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    barcode: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    subject: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    brand: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    vendor_code: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    nm_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)

    volume: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    calc_type: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    warehouse_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    barcodes_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pallet_place_code: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pallet_count: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    loyalty_discount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class FinanceDetailedDaily(Base):
    """WB finance detailed rows per spreadsheet and report date.

    Columns mirror the ``POST /api/finance/v1/sales-reports/detailed`` response
    and are intentionally trimmed to the subset used by the RNP reports.
    """

    __tablename__ = "finance_detailed_daily"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "rrd_id",
            name="uq_finance_detailed_daily_sheet_rrd",
        ),
        Index("ix_finance_detailed_daily_sheet_date", "spreadsheet_id", "report_date"),
        Index(
            "ix_finance_detailed_daily_sheet_nm_date",
            "spreadsheet_id",
            "nm_id",
            "report_date",
        ),
        Index(
            "ix_finance_detailed_daily_sheet_rr_date",
            "spreadsheet_id",
            "rr_date",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    # Report metadata
    report_id: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    date_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    date_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    create_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    report_type: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rrd_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)

    nm_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)
    vendor_code: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    doc_type_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    seller_oper_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    quantity: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    retail_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    retail_price_with_disc: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    rr_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    ppvz_sales_commission: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    for_pay: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ppvz_reward: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    acquiring_fee: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    vw: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    vw_nds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    penalty: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    additional_payment: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rebill_logistic_cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    paid_storage: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    paid_acceptance: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    deduction: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    delivery_service: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    delivery_amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    return_amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cashback_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cashback_discount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cashback_commission_change: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class FinanceFetchLog(Base):
    """Log of finance detailed API attempts, used for rate-limit planning."""

    __tablename__ = "finance_fetch_log"
    __table_args__ = (
        Index(
            "ix_finance_fetch_log_sheet_started",
            "spreadsheet_id",
            "started_at",
        ),
        Index(
            "ix_finance_fetch_log_sheet_status_started",
            "spreadsheet_id",
            "status",
            "started_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    request_kind: Mapped[str] = mapped_column(String(32), default="initial", nullable=False)
    date_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    date_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    rrd_id_from: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    rrd_id_to: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    pages: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_written: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    retry_after_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="started", nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class WarehouseRankingInfluence(Base):
    """Warehouse influence coefficients by customer region for supply planning."""

    __tablename__ = "warehouse_ranking_influence"
    __table_args__ = (
        UniqueConstraint(
            "region_name",
            "warehouse_name",
            name="uq_warehouse_ranking_influence_region_warehouse",
        ),
        Index("ix_warehouse_ranking_influence_region", "region_name"),
        Index("ix_warehouse_ranking_influence_warehouse", "warehouse_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    region_name: Mapped[str] = mapped_column(String(255), nullable=False)
    warehouse_name: Mapped[str] = mapped_column(String(255), nullable=False)
    influence_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    source: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class FeedbackLatest(Base):
    """Latest feedback entries cached for a spreadsheet."""

    __tablename__ = "feedback_latest"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "feedback_id",
            name="uq_feedback_latest_sheet_feedback",
        ),
        Index("ix_feedback_latest_sheet_nm", "spreadsheet_id", "nm_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    nm_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    review_rank: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    feedback_id: Mapped[str] = mapped_column(String(255), nullable=False)
    created_date: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    product_valuation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    user_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    state: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    is_answered: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    order_status: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    matching_size: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    subject_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    color: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    pros: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cons: Mapped[str] = mapped_column(Text, default="", nullable=False)
    answer_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    bables: Mapped[str] = mapped_column(Text, default="", nullable=False)
    photo_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    has_video: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    was_viewed: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    last_order_created_at: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    last_order_shk_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    parent_feedback_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    child_feedback_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class SupplierOrderRaw(Base):
    """Raw order events per spreadsheet, one WB row per one ordered item."""

    __tablename__ = "supplier_order_raw"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "srid",
            name="uq_supplier_order_raw_sheet_srid",
        ),
        Index("ix_supplier_order_raw_sheet_date", "spreadsheet_id", "report_date"),
        Index(
            "ix_supplier_order_raw_sheet_nm_date",
            "spreadsheet_id",
            "nm_id",
            "report_date",
        ),
        Index(
            "ix_supplier_order_raw_sheet_last_change",
            "spreadsheet_id",
            "last_change_datetime",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    order_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    last_change_datetime: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    cancel_datetime: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    warehouse_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    country_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    oblast_okrug_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    region_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    supplier_article: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    nm_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    barcode: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    subject: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    brand: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    tech_size: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    income_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    is_supply: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_realization: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    total_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    discount_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    spp: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    finished_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    price_with_disc: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    is_cancel: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sticker: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    g_number: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    srid: Mapped[str] = mapped_column(String(255), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class SupplierSaleRaw(Base):
    """Raw sale and return events per spreadsheet, one WB row per one sold/returned item."""

    __tablename__ = "supplier_sale_raw"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "sale_id",
            name="uq_supplier_sale_raw_sheet_sale_id",
        ),
        Index("ix_supplier_sale_raw_sheet_date", "spreadsheet_id", "report_date"),
        Index(
            "ix_supplier_sale_raw_sheet_nm_date",
            "spreadsheet_id",
            "nm_id",
            "report_date",
        ),
        Index(
            "ix_supplier_sale_raw_sheet_last_change",
            "spreadsheet_id",
            "last_change_datetime",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    sale_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    last_change_datetime: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )

    warehouse_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    country_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    oblast_okrug_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    region_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    supplier_article: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    nm_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    barcode: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    subject: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    brand: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    tech_size: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    income_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    is_supply: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_realization: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    total_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    discount_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    spp: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    payment_sale_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    for_pay: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    finished_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    price_with_disc: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    sale_id: Mapped[str] = mapped_column(String(255), nullable=False)
    sticker: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    g_number: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    srid: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ManualInputValue(Base):
    """Manual user-entered value stored in PostgreSQL instead of Google Sheets."""

    __tablename__ = "manual_input_value"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id",
            "entity_type",
            "entity_key",
            "field_key",
            "report_date",
            name="uq_manual_input_value_sheet_scope",
        ),
        Index(
            "ix_manual_input_value_sheet_entity_date",
            "spreadsheet_id",
            "entity_type",
            "entity_key",
            "report_date",
        ),
        Index(
            "ix_manual_input_value_sheet_entity_field",
            "spreadsheet_id",
            "entity_type",
            "entity_key",
            "field_key",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)

    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_key: Mapped[str] = mapped_column(String(255), nullable=False)
    field_key: Mapped[str] = mapped_column(String(255), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False, default="null")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class WorkerNode(Base):
    """A worker/backend node that serves a subset of clients."""

    __tablename__ = "worker_node"
    __table_args__ = (
        UniqueConstraint("code", name="uq_worker_node_code"),
        Index("ix_worker_node_is_active", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    api_base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    internal_base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    region: Mapped[str] = mapped_column(String(64), default="ru", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    max_clients: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    current_clients: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    clients: Mapped[list["ClientAccount"]] = relationship(back_populates="worker")
    sync_jobs: Mapped[list["ClientSyncJob"]] = relationship(back_populates="worker")


class ClientAccount(Base):
    """Cross-platform client record used by workers, bots and future admin tools."""

    __tablename__ = "client_account"
    __table_args__ = (
        UniqueConstraint(
            "platform",
            "platform_user_id",
            name="uq_client_account_platform_user",
        ),
        Index("ix_client_account_status", "status"),
        Index("ix_client_account_worker_status", "worker_id", "status"),
        Index("ix_client_account_legacy_telegram", "legacy_telegram_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[ClientPlatform] = mapped_column(
        Enum(ClientPlatform, values_callable=_enum_values),
        nullable=False,
        default=ClientPlatform.TELEGRAM,
    )
    platform_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    platform_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    legacy_telegram_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("worker_node.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[ClientStatus] = mapped_column(
        Enum(ClientStatus, values_callable=_enum_values),
        nullable=False,
        default=ClientStatus.NEW,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    became_client_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    worker: Mapped[WorkerNode | None] = relationship(back_populates="clients")
    secrets: Mapped[list["ClientSecret"]] = relationship(
        back_populates="client", cascade="all, delete-orphan"
    )
    spreadsheets: Mapped[list["ClientSpreadsheet"]] = relationship(
        back_populates="client", cascade="all, delete-orphan"
    )
    subscriptions: Mapped[list["ClientSubscription"]] = relationship(
        back_populates="client", cascade="all, delete-orphan"
    )
    payments: Mapped[list["ClientPayment"]] = relationship(
        back_populates="client", cascade="all, delete-orphan"
    )
    sync_jobs: Mapped[list["ClientSyncJob"]] = relationship(
        back_populates="client", cascade="all, delete-orphan"
    )
    sync_progress_items: Mapped[list["ClientSyncProgress"]] = relationship(
        back_populates="client", cascade="all, delete-orphan"
    )


class ClientSecret(Base):
    """Encrypted client secrets such as WB API keys."""

    __tablename__ = "client_secret"
    __table_args__ = (
        UniqueConstraint("client_id", "secret_type", name="uq_client_secret_type"),
        Index("ix_client_secret_client", "client_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="CASCADE"),
        nullable=False,
    )
    secret_type: Mapped[SecretType] = mapped_column(
        Enum(SecretType, values_callable=_enum_values),
        nullable=False,
        default=SecretType.WB_API_KEY,
    )
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    client: Mapped[ClientAccount] = relationship(back_populates="secrets")


class ClientSpreadsheet(Base):
    """Spreadsheet ownership and state for a client."""

    __tablename__ = "client_spreadsheet"
    __table_args__ = (
        UniqueConstraint("client_id", name="uq_client_spreadsheet_client"),
        UniqueConstraint("spreadsheet_id", name="uq_client_spreadsheet_sheet"),
        Index("ix_client_spreadsheet_client", "client_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="CASCADE"),
        nullable=False,
    )
    spreadsheet_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    spreadsheet_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    starter_spreadsheet_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(64), default="pending", nullable=False)
    apps_script_configured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    client: Mapped[ClientAccount] = relationship(back_populates="spreadsheets")


class ClientSubscription(Base):
    """Generic subscription state used by both Telegram and Max bots."""

    __tablename__ = "client_subscription"
    __table_args__ = (
        Index("ix_client_subscription_client_state", "client_id", "state"),
        Index("ix_client_subscription_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="CASCADE"),
        nullable=False,
    )
    plan_code: Mapped[str] = mapped_column(String(64), default="base", nullable=False)
    state: Mapped[SubscriptionState] = mapped_column(
        Enum(SubscriptionState, values_callable=_enum_values),
        nullable=False,
        default=SubscriptionState.PENDING,
    )
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_charge_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_provider: Mapped[PaymentProvider] = mapped_column(
        Enum(PaymentProvider, values_callable=_enum_values),
        nullable=False,
        default=PaymentProvider.YOOKASSA,
    )
    provider_customer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_payment_method_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    client: Mapped[ClientAccount] = relationship(back_populates="subscriptions")


class ClientPayment(Base):
    """Generic payment event history for all client platforms."""

    __tablename__ = "client_payment"
    __table_args__ = (
        UniqueConstraint(
            "payment_provider",
            "provider_payment_id",
            name="uq_client_payment_provider_payment",
        ),
        Index("ix_client_payment_client_status", "client_id", "status"),
        Index("ix_client_payment_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="CASCADE"),
        nullable=False,
    )
    payment_provider: Mapped[PaymentProvider] = mapped_column(
        Enum(PaymentProvider, values_callable=_enum_values),
        nullable=False,
        default=PaymentProvider.YOOKASSA,
    )
    provider_payment_id: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_payment_method_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    amount_rub: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="RUB", nullable=False)
    status: Mapped[PaymentState] = mapped_column(
        Enum(PaymentState, values_callable=_enum_values),
        nullable=False,
        default=PaymentState.PENDING,
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    client: Mapped[ClientAccount] = relationship(back_populates="payments")


class ClientSyncJob(Base):
    """Queue/history of backfill, nightly and interactive jobs."""

    __tablename__ = "client_sync_job"
    __table_args__ = (
        Index("ix_client_sync_job_client_status", "client_id", "status"),
        Index("ix_client_sync_job_worker_status", "worker_id", "status"),
        Index("ix_client_sync_job_type_status", "job_type", "status"),
        Index("ix_client_sync_job_scheduled", "scheduled_for"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="CASCADE"),
        nullable=False,
    )
    worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("worker_node.id", ondelete="SET NULL"),
        nullable=True,
    )
    job_type: Mapped[SyncJobType] = mapped_column(
        Enum(SyncJobType, values_callable=_enum_values),
        nullable=False,
        default=SyncJobType.NIGHTLY_UPDATE,
    )
    status: Mapped[SyncJobStatus] = mapped_column(
        Enum(SyncJobStatus, values_callable=_enum_values),
        nullable=False,
        default=SyncJobStatus.QUEUED,
    )
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    target_date_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    target_date_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    client: Mapped[ClientAccount] = relationship(back_populates="sync_jobs")
    worker: Mapped[WorkerNode | None] = relationship(back_populates="sync_jobs")


class ClientSyncProgress(Base):
    """Checkpoint/cursor per client and per stream for resumable jobs."""

    __tablename__ = "client_sync_progress"
    __table_args__ = (
        UniqueConstraint("client_id", "stream_key", name="uq_client_sync_progress_stream"),
        Index("ix_client_sync_progress_client", "client_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="CASCADE"),
        nullable=False,
    )
    stream_key: Mapped[str] = mapped_column(String(64), nullable=False)
    cursor_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    cursor_int: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cursor_text: Mapped[str | None] = mapped_column(String(255), nullable=True)
    checkpoint_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    client: Mapped[ClientAccount] = relationship(back_populates="sync_progress_items")


class AdminContactPlatform(str, enum.Enum):
    TELEGRAM = "telegram"
    MAX = "max"


class AdminEventLevel(str, enum.Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class AdminEventType(str, enum.Enum):
    USER_STARTED = "user_started"
    PAYMENT_SUCCEEDED = "payment_succeeded"
    PAYMENT_FAILED = "payment_failed"
    SUBSCRIPTION_RENEWED = "subscription_renewed"
    CLIENT_ADDED = "client_added"
    SERVICE_DOWN = "service_down"
    SERVICE_RECOVERED = "service_recovered"
    MANUAL_ACTION = "manual_action"
    AUTH_TOKEN_FAILED = "auth_token_failed"        # Google OAuth/SA или WB API key
    WB_API_FAILED = "wb_api_failed"                # 401/403/постоянные 5xx
    SYNC_JOB_FAILED = "sync_job_failed"            # ночные задачи / backfill
    RATE_LIMIT_HIT = "rate_limit_hit"              # Sheets/WB API quota
    DB_CONNECTION_LOST = "db_connection_lost"      # PG недоступен


class AdminContact(Base):
    __tablename__ = "admin_contact"
    __table_args__ = (
        UniqueConstraint(
            "platform",
            "platform_user_id",
            name="uq_admin_contact_platform_user",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[AdminContactPlatform] = mapped_column(
        Enum(AdminContactPlatform, values_callable=_enum_values),
        nullable=False,
        default=AdminContactPlatform.TELEGRAM,
    )
    platform_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    platform_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    chat_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class AdminEvent(Base):
    __tablename__ = "admin_event"
    __table_args__ = (
        Index("ix_admin_event_sent_created", "sent_at", "created_at"),
        Index("ix_admin_event_type_created", "event_type", "created_at"),
        Index("ix_admin_event_level_created", "level", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[AdminEventType] = mapped_column(
        Enum(AdminEventType, values_callable=_enum_values),
        nullable=False,
        default=AdminEventType.MANUAL_ACTION,
    )
    level: Mapped[AdminEventLevel] = mapped_column(
        Enum(AdminEventLevel, values_callable=_enum_values),
        nullable=False,
        default=AdminEventLevel.INFO,
    )
    source: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    client_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="SET NULL"),
        nullable=True,
    )
    platform: Mapped[str | None] = mapped_column(String(64), nullable=True)
    platform_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AdminAlertSnooze(Base):
    """Mirror of admin_alert_snooze table for the worker side. The worker
    reads it (in admin_alerts.py) before pushing a new event so that it
    can mark snoozed events as already-delivered (delivery_error="snoozed")
    instead of letting them queue up."""

    __tablename__ = "admin_alert_snooze"
    __table_args__ = (
        Index("ix_admin_alert_snooze_until", "snoozed_until"),
    )

    event_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    snoozed_until: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    snoozed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )



class FbsStockDaily(Base):
    """Daily FBS (seller warehouse) stock snapshot per nm_id."""

    __tablename__ = "fbs_stock_daily"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id", "report_date", "nm_id",
            name="uq_fbs_stock_daily_sheet_date_nm",
        ),
        Index("ix_fbs_stock_daily_sheet_date", "spreadsheet_id", "report_date"),
        Index("ix_fbs_stock_daily_sheet_nm_date", "spreadsheet_id", "nm_id", "report_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    nm_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class NmCostHistory(Base):
    """Legacy cost history retained for migration compatibility only.

    The shortened workbook no longer reads or writes this table.
    Current costs come exclusively from 'Мои товары' column O.
    """

    __tablename__ = "nm_cost_history"
    __table_args__ = (
        UniqueConstraint(
            "spreadsheet_id", "nm_id", "effective_date",
            name="uq_nm_cost_history_sheet_nm_date",
        ),
        Index("ix_nm_cost_history_sheet", "spreadsheet_id"),
        Index("ix_nm_cost_history_sheet_nm", "spreadsheet_id", "nm_id"),
        Index("ix_nm_cost_history_sheet_nm_date", "spreadsheet_id", "nm_id", "effective_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False)
    telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)
    nm_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ─────────────────────────────────────────────────────────────────────────────
# WB Tariffs cache — shared across all sellers
# ─────────────────────────────────────────────────────────────────────────────
#
# These tables store the WB common-api tariff catalogue. Tariffs are
# IDENTICAL for every seller, so we fetch once per day and reuse the
# rows for every spreadsheet's 'Тарифы и комиссии WB' tab.
#
# Endpoints and field reference:
#   GET /api/v1/tariffs/box?date=YYYY-MM-DD       → WbTariffBoxDaily
#   GET /api/v1/tariffs/pallet?date=YYYY-MM-DD    → WbTariffPalletDaily
#   GET /api/v1/tariffs/commission                → WbTariffCommission
#   GET /api/v1/tariffs/return?date=YYYY-MM-DD    → WbTariffReturnDaily
#
# Rate limits (personal/service tokens):
#   box / pallet / return — 60 req/min, burst 5/sec
#   commission            — 1 req/min,  burst 2/min  (basic key: 5/h)
# We only call each endpoint once per day so this is comfortable.


class WbTariffBoxDaily(Base):
    """One row per (effective_date × warehouse) for the FBO/FBS box tariff.

    Effective dates come from the API response: ``dtTillMax`` is the last
    day this snapshot is valid for, ``dtNextBox`` is when the next change
    kicks in. We persist the snapshot under the date we fetched it for
    (the ``date`` query parameter).
    """

    __tablename__ = "wb_tariff_box_daily"
    __table_args__ = (
        UniqueConstraint(
            "effective_date",
            "warehouse_name",
            name="uq_wb_tariff_box_daily_date_wh",
        ),
        Index("ix_wb_tariff_box_daily_date", "effective_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    dt_next_box: Mapped[date | None] = mapped_column(Date, nullable=True)
    dt_till_max: Mapped[date | None] = mapped_column(Date, nullable=True)

    geo_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    warehouse_name: Mapped[str] = mapped_column(String(255), nullable=False)

    # FBO box
    box_delivery_base: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    box_delivery_coef_expr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    box_delivery_liter: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # FBS (Marketplace) box
    box_delivery_marketplace_base: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    box_delivery_marketplace_coef_expr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    box_delivery_marketplace_liter: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # Storage (per litre per day)
    box_storage_base: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    box_storage_coef_expr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    box_storage_liter: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WbTariffPalletDaily(Base):
    """Mono-pallet tariff snapshot. Same one-row-per-warehouse layout."""

    __tablename__ = "wb_tariff_pallet_daily"
    __table_args__ = (
        UniqueConstraint(
            "effective_date",
            "warehouse_name",
            name="uq_wb_tariff_pallet_daily_date_wh",
        ),
        Index("ix_wb_tariff_pallet_daily_date", "effective_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    dt_next_pallet: Mapped[date | None] = mapped_column(Date, nullable=True)
    dt_till_max: Mapped[date | None] = mapped_column(Date, nullable=True)

    warehouse_name: Mapped[str] = mapped_column(String(255), nullable=False)

    pallet_delivery_expr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    pallet_delivery_value_base: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    pallet_delivery_value_liter: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    pallet_storage_expr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    pallet_storage_value_expr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WbTariffCommission(Base):
    """WB commission rates per (parentID × subjectID) for every sales model.

    This endpoint has no per-day breakdown — it's a single snapshot that
    we replace on every fetch. ``effective_date`` is the day the fetch
    happened so we can audit changes over time.
    """

    __tablename__ = "wb_tariff_commission"
    __table_args__ = (
        UniqueConstraint(
            "effective_date",
            "subject_id",
            name="uq_wb_tariff_commission_date_subject",
        ),
        Index("ix_wb_tariff_commission_date", "effective_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)

    parent_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    parent_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    subject_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    subject_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    kgvp_marketplace: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # FBS
    kgvp_supplier: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)      # DBS / DBW
    kgvp_supplier_express: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # EDBS
    kgvp_pickup: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)        # C&C
    kgvp_booking: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)       # Booking
    paid_storage_kgvp: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # FBW

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WbTariffReturnDaily(Base):
    """Return tariffs by warehouse. Three transport classes per warehouse:
       Kgt = крупногабарит (oversize), Srg = неопознанные товары
       (unidentified), Sup = обычные товары (standard)."""

    __tablename__ = "wb_tariff_return_daily"
    __table_args__ = (
        UniqueConstraint(
            "effective_date",
            "warehouse_name",
            name="uq_wb_tariff_return_daily_date_wh",
        ),
        Index("ix_wb_tariff_return_daily_date", "effective_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    dt_next_delivery_dump_kgt: Mapped[date | None] = mapped_column(Date, nullable=True)
    dt_next_delivery_dump_srg: Mapped[date | None] = mapped_column(Date, nullable=True)
    dt_next_delivery_dump_sup: Mapped[date | None] = mapped_column(Date, nullable=True)

    warehouse_name: Mapped[str] = mapped_column(String(255), nullable=False)

    # Oversize (Kgt)
    delivery_dump_kgt_office_base: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    delivery_dump_kgt_office_liter: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    delivery_dump_kgt_return_expr: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    # Unidentified (Srg)
    delivery_dump_srg_office_expr: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    delivery_dump_srg_return_expr: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    # Standard (Sup)
    delivery_dump_sup_courier_base: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    delivery_dump_sup_courier_liter: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    delivery_dump_sup_office_base: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    delivery_dump_sup_office_liter: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    delivery_dump_sup_return_expr: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WorkerNotification(Base):
    __tablename__ = "worker_notification"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    parse_mode: Mapped[str] = mapped_column(Text, server_default="HTML", nullable=False)
    silent: Mapped[bool] = mapped_column(Boolean, server_default="false", nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class CabinetNotification(Base):
    __tablename__ = "cabinet_notification"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cabinet_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cabinet_name: Mapped[str] = mapped_column(String(100), nullable=False)
    sheet_url: Mapped[str] = mapped_column(Text, nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    delivery_error: Mapped[str | None] = mapped_column(Text, nullable=True)
