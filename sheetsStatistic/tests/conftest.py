"""Shared test fixtures and configuration for sheetsStatistic tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

# Keep local machine variables and production .env values out of unit tests.
os.environ["DEBUG"] = "false"
os.environ.setdefault("FERNET_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
os.environ.setdefault("BOT_TOKEN", "test-bot-token")

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def finance_detailed_sample() -> list[dict]:
    """Load the recorded WB finance detailed response fixture."""
    path = FIXTURES_DIR / "finance_detailed_sample.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)
