import os

import httpx
import psycopg
import pytest


@pytest.mark.parametrize("service", ["agent", "nimbus"])
def test_health(service):
    response = httpx.get(f"http://{service}:8000/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_schemas():
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        rows = db.execute("SELECT schema_name FROM information_schema.schemata")
        schemas = {row[0] for row in rows}
    assert {"chat", "knowledge", "nimbus"} <= schemas
