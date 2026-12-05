from collections.abc import Generator

import pytest
from sqlalchemy.exc import OperationalError

from api.db.session import get_db
from api.main import app

CONNECTION_STRING = "postgresql+psycopg://team_manager:s3cret@db:5432/team_manager"


class _UnreachableDatabase:
    def execute(self, statement):
        raise OperationalError(
            statement, {}, Exception(f"could not connect to {CONNECTION_STRING}")
        )


def _unreachable_db() -> Generator[_UnreachableDatabase]:
    yield _UnreachableDatabase()


@pytest.fixture
def database_down():
    app.dependency_overrides[get_db] = _unreachable_db
    yield
    del app.dependency_overrides[get_db]


def test_health_does_not_need_the_database(client, database_down):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_when_the_database_answers(client):
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_not_ready_when_the_database_is_unreachable(client, database_down):
    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
    assert "s3cret" not in response.text
