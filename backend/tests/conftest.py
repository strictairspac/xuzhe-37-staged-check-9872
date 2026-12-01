import os
import pytest

# Configure the service before importing src modules, which read env at import.
os.environ.setdefault("COMPOSE_PROJECT_NAME", "xuzhe-37-staged-check-test")
os.environ.setdefault("JWT_SECRET", "test-signing-secret-that-is-long-enough-32")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")
os.environ.setdefault("DEMO_PASSWORD", "Xuzhe-lab-2026")
os.environ.setdefault("DB_DRIVER", "postgresql+psycopg")
os.environ.setdefault("DB_USER", "scenario")
os.environ.setdefault("DB_PASSWORD", "x")
os.environ.setdefault("DB_NAME", "scenario")
os.environ.setdefault("SEED_DEMO", "false")


@pytest.fixture(scope="session", autouse=True)
def schema():
    from sqlalchemy import text
    from src.database import engine
    from src.models import metadata

    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS btree_gist")
    metadata.drop_all(engine)
    metadata.create_all(engine)
    yield
    metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def clean_tables(schema):
    from sqlalchemy import text
    from src.database import engine

    with engine.begin() as connection:
        connection.execute(text(
            "TRUNCATE users, input_batches, runs, run_evidence, audit_events, "
            "limit_versions, limit_segments, handoffs RESTART IDENTITY CASCADE"
        ))
    yield


@pytest.fixture(scope="session")
def client_factory():
    from fastapi.testclient import TestClient
    from src.main import app

    return TestClient(app)


@pytest.fixture
def users():
    from src.config import DEMO_PASSWORD
    from src.constants import Role
    from src.database import engine
    from src.models import users as table
    from src.security.passwords import hash_password

    with engine.begin() as connection:
        connection.execute(table.insert(), [
            {"email": f"{role.value}@demo.local", "role": role.value,
             "password_hash": hash_password(DEMO_PASSWORD)} for role in Role
        ])


def bearer(client, email="operator@demo.local"):
    response = client.post("/api/auth/login", json={"email": email, "password": "Xuzhe-lab-2026"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def run_all():
    from src.services.execution import execute_next

    progressed = True
    while progressed:
        progressed = execute_next()


def tray(code, cultivar, weighed_at_ms, in_grams, out_grams):
    return {
        "code": code, "cultivar": cultivar, "weighed_at_ms": weighed_at_ms,
        "in_grams": in_grams, "out_grams": out_grams,
    }
