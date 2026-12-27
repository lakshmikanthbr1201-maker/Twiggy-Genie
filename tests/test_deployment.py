from secrets import token_urlsafe
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
import pytest

from backend.config import WebSettings, postgres_url
from backend.main import create_app


def test_render_postgres_url_selects_installed_driver():
    result = postgres_url(SecretStr("postgresql://local@example.invalid/twiggy"))
    assert result.drivername == "postgresql+psycopg"
    assert result.database == "twiggy"


def test_production_cors_allows_only_the_configured_origin(monkeypatch, engine, auth_settings):
    origin = "https://frontend.example.invalid"
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", f'["{origin}"]')
    with TestClient(create_app(engine, auth_settings=auth_settings)) as client:
        preflight = {
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        }
        allowed = client.options("/api/agent/chat", headers={"Origin": origin, **preflight})
        rejected = client.options("/api/agent/chat", headers={"Origin": "https://untrusted.example.invalid", **preflight})
        assert allowed.status_code == 200 and allowed.headers["Access-Control-Allow-Origin"] == origin
        assert rejected.status_code == 400 and "Access-Control-Allow-Origin" not in rejected.headers
        assert client.get("/health", headers={"Origin": origin}).headers["Access-Control-Allow-Origin"] == origin
        unauthorized = client.post("/mcp", headers={"Origin": origin})
        assert unauthorized.status_code == 401


def test_genie_uses_render_host_inside_mcp_without_widening_the_host_list(monkeypatch, engine, auth_settings):
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", '["custom.example.invalid"]')
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "backend.example.invalid")
    with TestClient(create_app(engine, auth_settings=auth_settings)) as client:
        credentials = {"email": f"{uuid4().hex}@example.com", "password": token_urlsafe(24)}
        assert client.post("/api/auth/register", json={"name": "Deployment tester", **credentials}).status_code == 201
        login = client.post("/api/auth/login", json=credentials)
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        chat = client.post("/api/agent/chat", json={"message": "Show my cart."}, headers=headers)
        assert chat.json()["cart"]["item_count"] == 0
        mcp_token = client.post("/api/auth/mcp-token", headers=headers).json()["access_token"]
        rejected = client.get("/mcp", headers={"Host": "127.0.0.1", "Authorization": f"Bearer {mcp_token}"})
        assert rejected.status_code == 421


@pytest.mark.parametrize("value", ["*", "https://*.example.invalid", "https://vite.example.invalid/path"])
def test_cors_settings_reject_broad_or_non_origin_values(value):
    with pytest.raises(ValidationError):
        WebSettings(cors_allowed_origins=[value])
