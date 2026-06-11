from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import app  # noqa: E402
from app.services.order_service import reset_order_state  # noqa: E402


@pytest.fixture(autouse=True)
def reset_demo_state():
    reset_order_state()
    yield
    reset_order_state()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
