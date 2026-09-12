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
    pass


def _enum_values(enum_cls: type[enum.Enum]) -> list[str]:
    return [member.value for member in enum_cls]


class SubscriptionStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    PENDING = "pending"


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


class SubscriptionState(str, enum.Enum):
    PENDING = "pending"
    ACTIVE = "active"
    GRACE_PERIOD = "grace_period"
    PAST_DUE = "past_due"
    CANCELED = "canceled"
    EXPIRED = "expired"


class PaymentProvider(str, enum.Enum):
    YOOKASSA = "yookassa"
    MANUAL = "manual"
    OTHER = "other"


class PaymentState(str, enum.Enum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"
    REFUNDED = "refunded"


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


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    first_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    language_code: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    wb_api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sheet_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[SubscriptionStatus] = mapped_column(
        Enum(SubscriptionStatus),
        default=SubscriptionStatus.PENDING,
        nullable=False,
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    yookassa_payment_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    yookassa_payment_method_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class WorkerNode(Base):
    __tablename__ = "worker_node"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    label: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    api_base_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    internal_base_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    region: Mapped[str] = mapped_column(String(64), default="ru", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    max_clients: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    current_clients: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ClientAccount(Base):
    __tablename__ = "client_account"
    __table_args__ = (
        UniqueConstraint("platform", "platform_user_id", name="uq_client_account_platform_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[ClientPlatform] = mapped_column(
        Enum(ClientPlatform, values_callable=_enum_values),
        nullable=False,
        default=ClientPlatform.TELEGRAM,
    )
    platform_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    platform_username: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    legacy_telegram_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    worker_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("worker_node.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[ClientStatus] = mapped_column(
        Enum(ClientStatus, values_callable=_enum_values),
        nullable=False,
        default=ClientStatus.NEW,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    became_client_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    grace_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class UserCabinet(Base):
    """Read-only projection of worker-owned cabinets; never includes WB tokens."""

    __tablename__ = "user_sheets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    client_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cabinet_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    spreadsheet_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ClientSpreadsheet(Base):
    __tablename__ = "client_spreadsheet"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(Integer, ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False)
    spreadsheet_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    spreadsheet_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    starter_spreadsheet_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(64), default="pending", nullable=False)
    apps_script_configured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ClientSubscription(Base):
    __tablename__ = "client_subscription"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(Integer, ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False)
    plan_code: Mapped[str] = mapped_column(String(64), default="base", nullable=False)
    state: Mapped[SubscriptionState] = mapped_column(
        Enum(SubscriptionState, values_callable=_enum_values),
        nullable=False,
        default=SubscriptionState.PENDING,
    )
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    grace_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    next_charge_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_provider: Mapped[PaymentProvider] = mapped_column(
        Enum(PaymentProvider, values_callable=_enum_values),
        nullable=False,
        default=PaymentProvider.YOOKASSA,
    )
    provider_customer_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    provider_subscription_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    provider_payment_method_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ClientPayment(Base):
    __tablename__ = "client_payment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(Integer, ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False)
    payment_provider: Mapped[PaymentProvider] = mapped_column(
        Enum(PaymentProvider, values_callable=_enum_values),
        nullable=False,
        default=PaymentProvider.YOOKASSA,
    )
    provider_payment_id: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_subscription_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    provider_payment_method_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    amount_rub: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="RUB", nullable=False)
    status: Mapped[PaymentState] = mapped_column(
        Enum(PaymentState, values_callable=_enum_values),
        nullable=False,
        default=PaymentState.PENDING,
    )
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class AdminContact(Base):
    __tablename__ = "admin_contact"
    __table_args__ = (
        UniqueConstraint("platform", "platform_user_id", name="uq_admin_contact_platform_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[AdminContactPlatform] = mapped_column(
        Enum(AdminContactPlatform, values_callable=_enum_values),
        nullable=False,
        default=AdminContactPlatform.TELEGRAM,
    )
    platform_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    platform_username: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    chat_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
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
    client_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("client_account.id", ondelete="SET NULL"), nullable=True)
    platform: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    platform_user_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    payload_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AdminAlertSnooze(Base):
    """Snooze on a per-event-type basis: don't send events of this type
    until `snoozed_until`.

    Запись добавляется когда админ нажимает «🔕 Snooze N» под алёртом
    в Telegram. Один record per event_type — повторное нажатие
    обновляет snoozed_until.
    """

    __tablename__ = "admin_alert_snooze"
    __table_args__ = (
        Index("ix_admin_alert_snooze_until", "snoozed_until"),
    )

    event_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    snoozed_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    snoozed_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


# ── Sync-job mirror (read-only) ──────────────────────────────────────
# Эти модели определены и пишутся воркером (sheetsStatistic). Здесь —
# read-only mirror, чтобы admin-bot мог отображать /jobs, /active и т.д.

class SyncJobType(str, enum.Enum):
    INITIAL_BACKFILL = "initial_backfill"
    NIGHTLY_UPDATE = "nightly_update"
    INTERACTIVE = "interactive"
    BACKFILL_TICK = "backfill_tick"


class SyncJobStatus(str, enum.Enum):
    QUEUED = "queued"
    RUNNING = "running"
    RATE_LIMITED = "rate_limited"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class ClientSyncJob(Base):
    """Read-only mirror of `client_sync_job` (owned by sheetsStatistic)."""

    __tablename__ = "client_sync_job"
    __table_args__ = (
        Index("ix_admin_csj_client_status", "client_id", "status"),
        Index("ix_admin_csj_status_created", "status", "created_at"),
        {"extend_existing": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="CASCADE"),
        nullable=False,
    )
    worker_id: Mapped[Optional[int]] = mapped_column(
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
    scheduled_for: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    target_date_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    target_date_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    summary_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    client: Mapped["ClientAccount"] = relationship()
