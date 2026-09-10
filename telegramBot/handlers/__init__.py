"""
Handler package.

Import all routers here so main.py can include them in one place.
"""

from config import settings

from .start import router as start_router
from .key_input import router as key_input_router
from .sheet import router as sheet_router
from .support import router as support_router
from .common import router as common_router

if not settings.is_free_mode:
    from .payment import router as payment_router
else:
    payment_router = None

__all__ = [
    "start_router",
    "key_input_router",
    "sheet_router",
    "support_router",
    "common_router",
]

if payment_router is not None:
    __all__.append("payment_router")
