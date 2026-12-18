"""Shared test settings: no artificial pause between streamed words (tests stay fast)."""

import pytest

from app import config


@pytest.fixture(autouse=True)
def fast_offline_stream(monkeypatch):
    monkeypatch.setattr(config, "STREAM_DELAY_MS", 0)
