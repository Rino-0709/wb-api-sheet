from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Cabinet(Model):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    name: str = Field(min_length=1, max_length=100)
    status: Literal["connecting", "active", "paused", "error"]
    digest_enabled: bool = False


class Offer(Model):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    title: str = Field(min_length=1, max_length=100)
    amount: str = Field(pattern=r"^[0-9]{1,8}\.[0-9]{2}$")
    currency: Literal["RUB"] = "RUB"
    days: int = Field(ge=1, le=366)


class Context(Model):
    product: Literal["web"]
    capabilities: list[Literal["cabinets", "connect", "key", "subscription", "checkout", "digest", "disconnect", "profile_delete", "login"]]
    cabinets: list[Cabinet] = Field(default_factory=list, max_length=20)
    subscription_status: Literal["none", "trial", "active", "grace", "expired"] = "none"
    valid_until: AwareDatetime | None = None
    offers: list[Offer] = Field(default_factory=list, max_length=5)


class Accepted(Model):
    accepted: Literal[True]


class Checkout(Model):
    payment_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    confirmation_url: str


class Payment(Model):
    status: Literal["pending", "active", "cancelled", "refunded"]


class LoginPreview(Model):
    comparison_code: str = Field(pattern=r"^[A-Z0-9-]{4,16}$")
    expires_at: AwareDatetime
    status: Literal["pending"]
