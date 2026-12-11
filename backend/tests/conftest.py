import os
import uuid
from collections.abc import Generator

import pytest

TEST_DATABASE = "team_manager_test"

# Must be set before api.db.session is imported: it builds the engine from
# DATABASE_URL at import time, and the default points at the dev database.
os.environ.setdefault(
    "DATABASE_URL",
    f"postgresql+psycopg://team_manager:team_manager@localhost:5432/{TEST_DATABASE}",
)
# Settings refuses the default JWT secret outside debug, and the tests run with
# debug off like production.
os.environ.setdefault("JWT_SECRET", "test-secret")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

from api.db.models import (  # noqa: E402
    Organization,
    OrganizationMember,
    RefreshToken,
    User,
    UserRole,
)
from api.db.business import JobRole, Skill  # noqa: E402
from api.db.session import SessionLocal, engine  # noqa: E402
from api.main import app  # noqa: E402
from api.models.person import Person  # noqa: E402
from api.models.project import Project  # noqa: E402
from api.repositories.person_repository import PersonRepository  # noqa: E402
from api.repositories.project_repository import ProjectRepository  # noqa: E402
from api.repositories.team_repository import TeamRepository  # noqa: E402

# Tests marked `commits` commit for real, so refuse to run against anything but
# the test database (e.g. a DATABASE_URL exported for the dev app).
# Checked at import rather than in a session hook: from the repo root this
# conftest is only loaded during collection, after pytest_sessionstart has run.
if engine.url.database != TEST_DATABASE:
    pytest.exit(
        f"Backend tests must run against the {TEST_DATABASE!r} database, "
        f"not {engine.url.database!r}. Run them with `mise run test-api`."
    )


@pytest.fixture
def client():
    # https base_url so Secure cookies (refresh token) round-trip in httpx's jar.
    return TestClient(app, base_url="https://testserver")


@pytest.fixture(autouse=True)
def _test_transaction(request):
    """Runs the test in one transaction that is rolled back at teardown.

    Every session the app and the tests open while it runs is bound to that
    transaction's connection, each inside a savepoint, so a handler's commit only
    releases its savepoint and a failing handler still rolls back its own writes.

    Tests marked `commits` need real, separate connections (concurrent requests,
    a subprocess); they commit, and the users and organizations they create are
    deleted at teardown, which cascades to their business data.
    """
    if request.node.get_closest_marker("commits"):
        yield from _delete_created_users_and_organizations()
        return
    with engine.connect() as connection:
        transaction = connection.begin()
        SessionLocal.configure(
            bind=connection, join_transaction_mode="create_savepoint"
        )
        try:
            yield
        finally:
            SessionLocal.configure(
                bind=engine, join_transaction_mode="conditional_savepoint"
            )
            transaction.rollback()


def _delete_created_users_and_organizations() -> Generator[None]:
    with SessionLocal() as db:
        user_ids = set(db.scalars(select(User.id)))
        organization_ids = set(db.scalars(select(Organization.id)))
    yield
    with SessionLocal() as db:
        new_users = select(User.id).where(User.id.not_in(user_ids))
        new_organizations = select(Organization.id).where(
            Organization.id.not_in(organization_ids)
        )
        db.execute(
            delete(OrganizationMember).where(
                OrganizationMember.organization_id.in_(new_organizations)
                | OrganizationMember.user_id.in_(new_users)
            )
        )
        db.execute(delete(Organization).where(Organization.id.in_(new_organizations)))
        db.execute(delete(RefreshToken).where(RefreshToken.user_id.in_(new_users)))
        db.execute(delete(UserRole).where(UserRole.user_id.in_(new_users)))
        db.execute(delete(User).where(User.id.in_(new_users)))
        db.commit()


def register_and_login(client, email, password="hunter2pass") -> dict[str, str]:
    """Registers a user (accounts are managers by default) and returns auth headers."""
    client.post("/api/v1/auth/register", json={"email": email, "password": password})
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _strip_roles(email):
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).first()
        user.roles.clear()
        db.commit()


@pytest.fixture
def manager_headers(client):
    return register_and_login(client, "manager@example.com")


@pytest.fixture
def unprivileged_headers(client):
    """Headers for a logged-in account holding no roles, to exercise permission-denied paths."""
    email = "unprivileged@example.com"
    headers = register_and_login(client, email)
    _strip_roles(email)
    return headers


def create_org(client, headers, name="Acme Corp") -> str:
    """Creates an organization owned by `headers`'s user and returns its id."""
    response = client.post(
        "/api/v1/organizations/", json={"name": name}, headers=headers
    )
    assert response.status_code == 201
    return response.json()["id"]


@pytest.fixture
def org_headers(client, manager_headers):
    """Auth + X-Organization-Id headers for a manager who owns an organization.

    The org-scoped routers (people/roles/skills/projects/assignments/teams)
    require this header on every request.
    """
    organization_id = create_org(client, manager_headers)
    return {**manager_headers, "X-Organization-Id": organization_id}


# A skill need anyone can fill (a missing skill counts as level 0), for tests that
# need a valid project but don't exercise skills.
ONE_FTE_NEED = {"id": "general", "min_level": 0, "fte": 1}

# Every phase of a saved project needs dates; tests that don't exercise them use these.
PHASE_DATES = {"start": "2026-01-05", "end": "2026-01-30"}


def one_phase(
    skill_requirements: list[dict] | None = None, date_range: dict = PHASE_DATES
) -> list[dict]:
    """The `phases` of a one-shot project: a single `main` phase."""
    return [
        {
            "id": "main",
            "skill_requirements": [ONE_FTE_NEED]
            if skill_requirements is None
            else skill_requirements,
            "date_range": dict(date_range),
        }
    ]


def seed_person(organization_id: str, person_id: str, **fields) -> None:
    """Stores a person with a chosen id straight in the database.

    The API generates person ids, so tests that need fixed ids seed through the
    repository. The person's role and skills are added to the catalogs first.
    """
    person = Person.model_validate(
        {
            "name": person_id,
            "role": "dev",
            "seniority": "mid",
            **fields,
            "id": person_id,
            "organization_id": organization_id,
        }
    )
    with SessionLocal() as db:
        _ensure_catalog_entries(db, organization_id, JobRole, [person.role])
        _ensure_catalog_entries(
            db, organization_id, Skill, [skill.id for skill in person.skills]
        )
        PersonRepository(db).create(person.model_dump(), organization_id)
        db.commit()


def seed_project(organization_id: str, project_id: str, **fields) -> None:
    """Stores a project with a chosen id straight in the database.

    Defaults to a single dated `main` phase. Unlike the API, it accepts what
    `Project` loads, such as undated phases. The phases' skills are added to the
    catalog first.
    """
    project = Project.model_validate(
        {
            "name": project_id,
            "phases": one_phase(),
            **fields,
            "id": project_id,
            "organization_id": organization_id,
        }
    )
    with SessionLocal() as db:
        _ensure_catalog_entries(
            db,
            organization_id,
            Skill,
            [
                requirement.id
                for phase in project.phases
                for requirement in phase.skill_requirements
            ],
        )
        ProjectRepository(db).create(project.model_dump(), organization_id)
        db.commit()


def seed_team(organization_id: str, team_id: str, **fields) -> None:
    """Stores a team with a chosen id straight in the database, as `Team` loads it."""
    with SessionLocal() as db:
        TeamRepository(db).create({**fields, "id": team_id}, organization_id)
        db.commit()


def _ensure_catalog_entries(db, organization_id, row_type, ids) -> None:
    org = uuid.UUID(organization_id)
    for entry_id in dict.fromkeys(ids):
        if db.get(row_type, (org, entry_id)) is None:
            db.add(row_type(organization_id=org, id=entry_id, description=""))
    db.flush()
