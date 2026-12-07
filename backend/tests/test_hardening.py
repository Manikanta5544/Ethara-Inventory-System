import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from app.core.config import Settings
from app.middleware.rate_limit import WriteRateLimitMiddleware


def test_missing_order_is_404_not_409(client):
    assert client.get("/api/v1/orders/99999").status_code == 404
    assert client.post("/api/v1/orders/99999/cancel").status_code == 404
    assert client.delete("/api/v1/orders/99999").status_code == 404


# ---- configuration -------------------------------------------------------------

def test_database_url_is_normalised_for_psycopg2():
    for raw in ("postgres://u:p@h/db", "postgresql://u:p@h/db"):
        assert Settings(DATABASE_URL=raw).DATABASE_URL == "postgresql+psycopg2://u:p@h/db"
    assert Settings(DATABASE_URL="sqlite://").DATABASE_URL == "sqlite://"


def test_migrations_prefer_the_direct_connection():
    pooled = "postgresql://u:p@ep-x-pooler.example/db"
    direct = "postgresql://u:p@ep-x.example/db"
    both = Settings(DATABASE_URL=pooled, DIRECT_DATABASE_URL=direct)
    assert both.migration_database_url == "postgresql+psycopg2://u:p@ep-x.example/db"
    assert Settings(DATABASE_URL=pooled).migration_database_url == both.DATABASE_URL


def test_production_refuses_localhost_cors_and_placeholder_db():
    with pytest.raises(ValueError, match="FRONTEND_URL"):
        Settings(ENVIRONMENT="production", DATABASE_URL="postgresql://u:real@h/db")
    with pytest.raises(ValueError, match="placeholder"):
        Settings(
            ENVIRONMENT="production",
            FRONTEND_URL="https://app.example.com",
            DATABASE_URL="postgresql://user:pass@h/db",
        )
    ok = Settings(
        ENVIRONMENT="production",
        FRONTEND_URL="https://app.example.com/",
        DATABASE_URL="postgresql://u:real@h/db",
    )
    assert ok.cors_origins == ["https://app.example.com"]


# ---- write rate limiter --------------------------------------------------------

def _limited_client(limit):
    async def ok(request):
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/x", ok, methods=["GET", "POST", "DELETE"])])
    app.add_middleware(WriteRateLimitMiddleware, limit_per_minute=limit)
    return TestClient(app)


def test_rate_limit_blocks_writes_but_never_reads():
    c = _limited_client(3)
    assert [c.post("/x").status_code for _ in range(3)] == [200, 200, 200]
    blocked = c.post("/x")
    assert blocked.status_code == 429
    assert blocked.json()["success"] is False
    assert int(blocked.headers["retry-after"]) >= 1
    assert c.delete("/x").status_code == 429
    assert [c.get("/x").status_code for _ in range(20)] == [200] * 20


def test_rate_limit_disabled_when_zero():
    c = _limited_client(0)
    assert all(c.post("/x").status_code == 200 for _ in range(50))
