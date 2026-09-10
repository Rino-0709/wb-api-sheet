"""
Validation helpers for user-supplied data.
"""

import re

# Wildberries Statistics API tokens are JWT-like strings.
# Format: three base64url segments separated by dots.
# Min length is typically 100+ characters.
_WB_KEY_RE = re.compile(
    r"^[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+$"
)
_WB_KEY_MIN_LEN = 50


def is_valid_wb_api_key(key: str) -> bool:
    """
    Basic structural validation for a Wildberries Statistics API token.

    The check is intentionally lenient — we only verify that the token
    *looks like* a JWT (three base64url parts separated by dots) and has
    a reasonable length. Full validation happens on the backend when the
    key is first used to call the WB API.
    """
    key = key.strip()
    if len(key) < _WB_KEY_MIN_LEN:
        return False
    return bool(_WB_KEY_RE.match(key))
