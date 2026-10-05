"""Traffic identity and effective quota profile, separate from raw JWT type."""
import base64
import json
import math
import time

from config import settings
from services.wildberries.token_tier import detect_wb_token_tier, WB_TOKEN_PERSONAL


class WBServiceConfigurationError(RuntimeError):
    """Operator configuration failure, NOT a revoked seller token."""


def claims(token: str) -> dict:
    try:
        part = token.split(".")[1]
        value = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        if isinstance(value, dict):
            return value
    except (ValueError, TypeError, IndexError, UnicodeError):
        pass
    raise WBServiceConfigurationError("Invalid WB credential structure")


def service_secret_for(api_key: str) -> str:
    if not settings.wb_service_limits_enabled:
        return ""
    seller = claims(api_key)
    account_type = str(seller.get("acc", ""))
    # Existing own-integration credentials must not be sent with X-Client-Secret.
    if account_type == "3":
        return ""
    if account_type not in {"1", "4"} or seller.get("t") is True:
        raise WBServiceConfigurationError("Unsupported WB credential for service traffic")
    secret = settings.wb_service_token.get_secret_value().strip()
    service = claims(secret)
    try:
        expiry = float(service.get("exp", 0))
        unexpired = math.isfinite(expiry) and expiry > time.time() + 60
    except (ValueError, TypeError):
        unexpired = False
    if not service.get("asid") or not unexpired:
        raise WBServiceConfigurationError("WB service secret is missing or expired; rollout stopped")
    if account_type == "4" and seller.get("for") != "asid:" + str(service["asid"]):
        raise WBServiceConfigurationError("Seller credential belongs to a different WB service")
    return secret


def effective_token_tier(api_key: str) -> str:
    # Local decoding selects the profile only. WB validates signatures remotely.
    if service_secret_for(api_key):
        return WB_TOKEN_PERSONAL
    return detect_wb_token_tier(api_key)
