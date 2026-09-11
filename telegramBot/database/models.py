"""
SQLAlchemy 2.0 ORM models.

Tables
------
users          — Telegram users registered with the bot
subscriptions  — One active subscription record per user
payments       — YooKassa payment history
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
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
    """Shared declarative base for all models."""


def _enum_values(enum_cls: type[enum.Enum]) -> list[str]:
    return [member.value for member in enum_cls]


# ── Enums ─────────────────────────────────────────────────────────────────────


class SubscriptionStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    PENDING = "pending"       # payment initiated but not yet confirmed


class PaymentStatus(str, enum.Enum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    CANCELED = "canceled"
    REFUNDED = "refunded"


# ── Models ────────────────────────────────────────────────────────────────────


class User(Base):
    """A Telegram user who has interacted with the bot."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Telegram user_id IS the primary key — no surrogate key needed.

    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    first_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    language_code: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)

    # Encrypted WB Statistics API key (Fernet token, stored as bytes in hex/base64)
    wb_api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Google Sheet URL provided by the backend service
    sheet_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Whether this user is blocked / banned from the bot
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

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
    subscriptions: Mapped[list[Subscription]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    payments: Mapped[list[Payment]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<User telegram_id={self.telegram_id} username={self.username}>"


class Subscription(Base):
    """Active or historical subscription for a user.

    We keep one row per billing cycle so the history is preserved.
    The *current* active subscription is the one with status=ACTIVE and the
    latest ``expires_at`` date.
    """

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id", ondelete="CASCADE"), nullable=False, index=True
    )

    status: Mapped[SubscriptionStatus] = mapped_column(
        Enum(SubscriptionStatus), default=SubscriptionStatus.PENDING, nullable=False
    )

    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    # YooKassa data for recurrent payments
    yookassa_payment_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    yookassa_payment_method_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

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
    user: Mapped[User] = relationship(back_populates="subscriptions")

    def __repr__(self) -> str:
        return (
            f"<Subscription user_id={self.user_id} status={self.status} "
            f"expires_at={self.expires_at}>"
        )


class Payment(Base):
    """YooKassa payment record."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id", ondelete="CASCADE"), nullable=False, index=True
    )

    yookassa_payment_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    yookassa_payment_method_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    amount_rub: Mapped[int] = mapped_column(Integer, nullable=False)          # in full rubles
    status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus), default=PaymentStatus.PENDING, nullable=False
    )

    # Raw confirmation URL sent to the user
    confirmation_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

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
    user: Mapped[User] = relationship(back_populates="payments")

    def __repr__(self) -> str:
        return (
            f"<Payment user_id={self.user_id} yookassa_id={self.yookassa_payment_id} "
            f"status={self.status}>"
        )


class DelayedNotification(Base):
    """Persistent delayed Telegram notification queue."""

    __tablename__ = "delayed_notification"
    __table_args__ = (
        Index("ix_delayed_notification_due", "sent_at", "due_at"),
        Index("ix_delayed_notification_user_kind", "user_id", "kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    payload_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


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


class ClientSecret(Base):
    __tablename__ = "client_secret"
    __table_args__ = (
        UniqueConstraint("client_id", "secret_type", name="uq_client_secret_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(Integer, ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False)
    secret_type: Mapped[SecretType] = mapped_column(
        Enum(SecretType, values_callable=_enum_values),
        nullable=False,
        default=SecretType.WB_API_KEY,
    )
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_rotated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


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
    client_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("client_account.id", ondelete="SET NULL"),
        nullable=True,
    )
    platform: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    platform_user_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    payload_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ClientSpreadsheet(Base):
    __tablename__ = "client_spreadsheet"
    __table_args__ = (
        UniqueConstraint("client_id", name="uq_client_spreadsheet_client"),
        UniqueConstraint("spreadsheet_id", name="uq_client_spreadsheet_sheet"),
    )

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
    __table_args__ = (
        UniqueConstraint("payment_provider", "provider_payment_id", name="uq_client_payment_provider_payment"),
    )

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
