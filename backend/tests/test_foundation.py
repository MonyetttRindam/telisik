from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.models  # noqa: F401
from app.core.database import Base
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.core.storage import LocalStorageService
from app.main import app as fastapi_app


def test_health_endpoint() -> None:
    client = TestClient(fastapi_app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["llm_provider"] in {"gemini", "groq", "openrouter"}
    assert body["sandbox_provider"] in {"e2b", "local"}
    assert body["database_connected"] is None

    models_resp = client.get("/api/models")
    assert models_resp.status_code == 200
    mbody = models_resp.json()
    assert mbody["default_provider"] in {"gemini", "groq", "openrouter"}
    assert len(mbody["models"]) >= 3
    assert all("provider" in m and "model" in m and "available" in m for m in mbody["models"])


def test_erd_tables_and_columns_match_design_document() -> None:
    expected = {
        "users": {"id", "name", "email", "password_hash", "created_at"},
        "analysis_sessions": {"id", "user_id", "title", "mentor_mode", "created_at", "updated_at"},
        "datasets": {
            "id",
            "session_id",
            "filename",
            "storage_path",
            "file_size",
            "row_count",
            "column_count",
            "profile_json",
            "uploaded_at",
        },
        "messages": {"id", "session_id", "role", "content", "created_at"},
        "agent_steps": {
            "id",
            "message_id",
            "step_order",
            "agent",
            "code",
            "output_text",
            "chart_path",
            "status",
            "attempt",
            "duration_ms",
            "created_at",
        },
        "exports": {"id", "session_id", "format", "file_path", "created_at"},
    }

    assert set(Base.metadata.tables.keys()) == set(expected.keys())
    for table_name, cols in expected.items():
        actual_cols = set(Base.metadata.tables[table_name].columns.keys())
        assert actual_cols == cols, f"Kolom tabel {table_name} tidak cocok: {actual_cols} != {cols}"


def test_password_hashing_and_jwt_roundtrip() -> None:
    hashed = hash_password("rahasia-telisik-123")
    assert hashed != "rahasia-telisik-123"
    assert verify_password("rahasia-telisik-123", hashed)
    assert not verify_password("salah", hashed)

    token = create_access_token("user-uuid-123", {"email": "bil@telisik.app"})
    payload = decode_access_token(token)
    assert payload["sub"] == "user-uuid-123"
    assert payload["email"] == "bil@telisik.app"


@pytest.mark.asyncio
async def test_local_storage_roundtrip(tmp_path: Path) -> None:
    storage = LocalStorageService(base_dir=str(tmp_path))
    stored_path = await storage.upload_bytes("datasets/demo.csv", b"a,b\n1,2\n", "text/csv")
    assert stored_path == "datasets/demo.csv"
    assert await storage.download_bytes("datasets/demo.csv") == b"a,b\n1,2\n"
    assert (await storage.get_download_url("datasets/demo.csv")).startswith("/api/files/")

    await storage.delete("datasets/demo.csv")
    assert not (tmp_path / "datasets" / "demo.csv").exists()
