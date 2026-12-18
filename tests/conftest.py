"""Pytest fixtures providing an isolated SQLite database and FastAPI TestClient."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.db import init_db
from backend.main import app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_roorkee_split.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("JWT_SECRET", "test-secret-key-for-pytest")
    init_db(db_file)
    with TestClient(app) as test_client:
        yield test_client
