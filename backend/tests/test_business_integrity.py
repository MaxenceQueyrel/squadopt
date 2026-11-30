import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.repositories.assignment_repository import AssignmentRepository
from tests.conftest import (
    ONE_FTE_NEED,
    one_phase,
    seed_person,
    seed_project,
    seed_team,
)

JANUARY = {"start": "2026-01-05", "end": "2026-01-30"}
FEBRUARY = {"start": "2026-02-02", "end": "2026-02-27"}


@pytest.fixture
def org_id(org_headers):
    return org_headers["X-Organization-Id"]


def _assignment(client, headers, person_id, project_id, ratio=1.0, phase_id="main"):
    response = client.post(
        "/api/v1/assignments/",
        json={
            "person_id": person_id,
            "project_id": project_id,
            "phase_id": phase_id,
            "ratio": ratio,
            **JANUARY,
        },
        headers=headers,
    )
    assert response.status_code == 201
    return response.json()


def _team(client, headers, project_id, members):
    response = client.post(
        "/api/v1/teams/",
        json={
            "project_id": project_id,
            "members": [
                {"person_id": person_id, "fte_allocation": fte, "phase_id": "main"}
                for person_id, fte in members
            ],
            "optimization_score": 1.0,
            "optimization_max_score": 1.0,
        },
        headers=headers,
    )
    assert response.status_code == 201
    return response.json()["id"]


def _person_payload(**overrides):
    return {"name": "Carol", "role": "dev", "seniority": "mid", **overrides}


def _get(client, headers, path):
    return client.get(f"/api/v1/{path}", headers=headers)


def test_deleting_a_person_deletes_their_data_and_unsets_their_reports(
    client, org_headers, org_id
):
    seed_person(org_id, "alice", skills=[{"id": "python", "level": 3}])
    seed_person(org_id, "bob", manager_id="alice", affinities={"alice": 3})
    seed_person(org_id, "carol", affinities={"bob": 1})
    client.post("/api/v1/tags/", json={"id": "remote"}, headers=org_headers)
    client.put(
        "/api/v1/people/alice",
        json=_person_payload(
            name="alice",
            skills=[{"id": "python", "level": 3}],
            tags=["remote"],
            affinities={"bob": -2},
        ),
        headers=org_headers,
    )
    seed_project(org_id, "apollo")
    _assignment(client, org_headers, "alice", "apollo", ratio=0.4)
    kept_assignment = _assignment(client, org_headers, "bob", "apollo", ratio=0.4)
    _team(client, org_headers, "apollo", [("alice", 0.4), ("bob", 0.4)])
    kept_team = _team(client, org_headers, "apollo", [("bob", 0.4)])

    response = client.delete("/api/v1/people/alice", headers=org_headers)

    assert response.status_code == 204
    assert _get(client, org_headers, "people/alice").status_code == 404
    bob = _get(client, org_headers, "people/bob").json()
    assert bob["manager_id"] is None
    assert bob["affinities"] == {}
    assert _get(client, org_headers, "people/carol").json()["affinities"] == {"bob": 1}
    assert _get(client, org_headers, "assignments/").json() == [kept_assignment]
    assert [t["id"] for t in _get(client, org_headers, "teams/").json()] == [kept_team]
    # Nothing references the skill and tag any more, so they can go.
    assert (
        client.delete("/api/v1/skills/python", headers=org_headers).status_code == 204
    )
    assert client.delete("/api/v1/tags/remote", headers=org_headers).status_code == 204


def test_deleting_a_project_deletes_its_assignments_and_teams(
    client, org_headers, org_id
):
    seed_person(org_id, "alice")
    seed_project(org_id, "apollo")
    seed_project(org_id, "gemini")
    _assignment(client, org_headers, "alice", "apollo", ratio=0.4)
    kept_assignment = _assignment(client, org_headers, "alice", "gemini", ratio=0.4)
    _team(client, org_headers, "apollo", [("alice", 0.4)])
    kept_team = _team(client, org_headers, "gemini", [("alice", 0.4)])

    response = client.delete("/api/v1/projects/apollo", headers=org_headers)

    assert response.status_code == 204
    assert _get(client, org_headers, "projects/apollo").status_code == 404
    assert _get(client, org_headers, "assignments/").json() == [kept_assignment]
    assert [t["id"] for t in _get(client, org_headers, "teams/").json()] == [kept_team]


def test_deleting_a_skill_in_use_returns_409_naming_its_users(
    client, org_headers, org_id
):
    seed_person(org_id, "alice", name="Alice", skills=[{"id": "python", "level": 3}])
    seed_project(
        org_id,
        "apollo",
        name="Apollo",
        phases=one_phase([{"id": "python", "min_level": 1, "fte": 1}]),
    )

    response = client.delete("/api/v1/skills/python", headers=org_headers)

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Skill 'python' is in use by people: Alice; "
        "project phases: Apollo / main"
    }
    assert _get(client, org_headers, "skills/python").status_code == 200


def test_deleting_a_skill_only_a_phase_requires_returns_409(
    client, org_headers, org_id
):
    seed_project(
        org_id,
        "apollo",
        name="Apollo",
        phases=one_phase([{"id": "python", "min_level": 1, "fte": 1}]),
    )

    response = client.delete("/api/v1/skills/python", headers=org_headers)

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Skill 'python' is in use by project phases: Apollo / main"
    }


def test_deleting_a_role_in_use_returns_409_naming_its_people(
    client, org_headers, org_id
):
    seed_person(org_id, "alice", name="Alice")
    seed_person(org_id, "bob", name="Bob")

    response = client.delete("/api/v1/roles/dev", headers=org_headers)

    assert response.status_code == 409
    assert response.json() == {"detail": "Role 'dev' is in use by people: Alice, Bob"}
    assert _get(client, org_headers, "roles/dev").status_code == 200


@pytest.mark.parametrize(
    ("overrides", "detail"),
    [
        ({"manager_id": "ghost"}, "Unknown manager: ghost"),
        (
            {"affinities": {"alice": 2, "ghost": 1}},
            "Unknown people in affinities: ghost",
        ),
        ({"skills": [{"id": "cobol", "level": 1}]}, "Unknown skills: cobol"),
    ],
)
def test_person_with_an_unknown_reference_returns_400(
    client, org_headers, org_id, overrides, detail
):
    seed_person(org_id, "alice")

    created = client.post(
        "/api/v1/people/", json=_person_payload(**overrides), headers=org_headers
    )
    updated = client.put(
        "/api/v1/people/alice", json=_person_payload(**overrides), headers=org_headers
    )

    assert created.status_code == 400
    assert created.json() == {"detail": detail}
    assert updated.status_code == 400
    assert updated.json() == {"detail": detail}


def test_person_with_a_repeated_skill_returns_422(client, org_headers, org_id):
    seed_person(org_id, "alice", skills=[{"id": "python", "level": 1}])

    response = client.post(
        "/api/v1/people/",
        json=_person_payload(
            skills=[{"id": "python", "level": 1}, {"id": "python", "level": 2}]
        ),
        headers=org_headers,
    )

    assert response.status_code == 422


def test_person_with_an_affinity_out_of_range_returns_422(client, org_headers, org_id):
    seed_person(org_id, "alice")

    created = client.post(
        "/api/v1/people/",
        json=_person_payload(affinities={"alice": 7}),
        headers=org_headers,
    )
    updated = client.put(
        "/api/v1/people/alice",
        json=_person_payload(affinities={"alice": -6}),
        headers=org_headers,
    )

    assert created.status_code == 422
    assert updated.status_code == 422


def test_updating_a_person_replaces_their_links_and_keeps_incoming_ones(
    client, org_headers, org_id
):
    seed_person(org_id, "alice", skills=[{"id": "python", "level": 1}])
    seed_person(org_id, "bob", affinities={"alice": 4}, manager_id="alice")
    client.post(
        "/api/v1/skills/", json={"id": "go", "description": "Go"}, headers=org_headers
    )

    response = client.put(
        "/api/v1/people/alice",
        json=_person_payload(
            name="Alice",
            skills=[{"id": "go", "level": 2, "description": "ignored"}],
            affinities={"bob": -1},
        ),
        headers=org_headers,
    )

    assert response.status_code == 200
    alice = _get(client, org_headers, "people/alice").json()
    assert alice == response.json()
    assert alice["skills"] == [{"id": "go", "description": "Go", "level": 2.0}]
    assert alice["affinities"] == {"bob": -1.0}
    bob = _get(client, org_headers, "people/bob").json()
    assert bob["affinities"] == {"alice": 4.0}
    assert bob["manager_id"] == "alice"


def test_a_person_can_be_managed_by_someone_later_in_an_import(client, org_headers):
    header = "id,name,role,seniority,working_days_per_week,manager_id,skills,vacations,availability_windows,preferences,growth_targets,affinities,tags"
    rows = [
        'p1,Ann,dev,mid,5,p2,[],[],[],[],[],"{""p2"": 1}",[]',
        "p2,Ben,dev,mid,5,,[],[],[],[],[],{},[]",
    ]

    response = client.post(
        "/api/v1/people/import",
        files={"file": ("people.csv", "\n".join([header, *rows]), "text/csv")},
        headers=org_headers,
    )

    assert response.status_code == 200
    assert response.json()["created"] == ["p1", "p2"]
    ann = _get(client, org_headers, "people/p1").json()
    assert ann["manager_id"] == "p2"
    assert ann["affinities"] == {"p2": 1.0}


def test_an_import_with_an_unknown_manager_writes_nothing(client, org_headers):
    header = "id,name,role,seniority,working_days_per_week,manager_id,skills,vacations,availability_windows,preferences,growth_targets,affinities,tags"
    row = "p1,Ann,dev,mid,5,ghost,[],[],[],[],[],{},[]"

    response = client.post(
        "/api/v1/people/import",
        files={"file": ("people.csv", f"{header}\n{row}", "text/csv")},
        headers=org_headers,
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Unknown manager: ghost"}
    assert _get(client, org_headers, "people/").json() == []
    assert _get(client, org_headers, "roles/").json() == []


def test_a_project_requiring_a_new_skill_adds_it_to_the_catalog(client, org_headers):
    response = client.post(
        "/api/v1/projects/",
        json={
            "name": "Apollo",
            "phases": one_phase(
                [{"id": "rust", "description": "Rust", "min_level": 1, "fte": 1}]
            ),
        },
        headers=org_headers,
    )

    assert response.status_code == 201
    assert _get(client, org_headers, "skills/rust").json()["description"] == "Rust"


def test_updating_a_project_keeps_the_assignments_of_kept_phases(
    client, org_headers, org_id
):
    seed_person(org_id, "alice")
    phases = [
        {"id": "design", "skill_requirements": [ONE_FTE_NEED], "date_range": JANUARY},
        {"id": "build", "skill_requirements": [ONE_FTE_NEED], "date_range": FEBRUARY},
    ]
    seed_project(org_id, "apollo", phases=phases)
    design = _assignment(client, org_headers, "alice", "apollo", 0.4, "design")
    _assignment(client, org_headers, "alice", "apollo", 0.4, "build")

    response = client.put(
        "/api/v1/projects/apollo",
        json={
            "name": "Apollo 2",
            "phases": [
                {**phases[0], "date_range": FEBRUARY},
                {
                    "id": "run",
                    "skill_requirements": [ONE_FTE_NEED],
                    "date_range": JANUARY,
                },
            ],
        },
        headers=org_headers,
    )

    assert response.status_code == 200
    project = _get(client, org_headers, "projects/apollo").json()
    assert project == response.json()
    assert [(p["id"], p["date_range"]) for p in project["phases"]] == [
        ("design", FEBRUARY),
        ("run", JANUARY),
    ]
    # The removed phase's assignments go with it.
    assert _get(client, org_headers, "assignments/").json() == [design]


def test_team_with_an_unknown_member_returns_400(client, org_headers, org_id):
    seed_project(org_id, "apollo")

    response = client.post(
        "/api/v1/teams/",
        json={
            "project_id": "apollo",
            "members": [
                {"person_id": "ghost", "fte_allocation": 1, "phase_id": "main"}
            ],
            "optimization_score": 1.0,
            "optimization_max_score": 1.0,
        },
        headers=org_headers,
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Unknown people in members: ghost"}


def test_applying_an_imported_team_naming_a_deleted_person_returns_400(
    client, org_headers, org_id
):
    seed_project(org_id, "apollo")
    seed_team(
        org_id,
        "imported",
        project_id="apollo",
        members=[{"person_id": "ghost", "fte_allocation": 1, "phase_id": "main"}],
    )

    response = client.post("/api/v1/teams/imported/apply", headers=org_headers)

    assert response.status_code == 400
    assert response.json() == {"detail": "Unknown people in members: ghost"}
    assert _get(client, org_headers, "assignments/").json() == []


def test_apply_team_failing_after_its_first_write_changes_nothing(
    org_headers, org_id, monkeypatch
):
    seed_person(org_id, "alice")
    seed_person(org_id, "bob")
    seed_project(org_id, "apollo", phases=one_phase(date_range=JANUARY))
    with TestClient(app, base_url="https://testserver") as client:
        replaced = _assignment(client, org_headers, "bob", "apollo", ratio=0.4)
        team_id = client.post(
            "/api/v1/teams/",
            json={
                "project_id": "apollo",
                "members": [
                    {"person_id": "alice", "fte_allocation": 1, "phase_id": "main"}
                ],
                "optimization_score": 1.0,
                "optimization_max_score": 1.0,
                # Applying at a shifted start updates the project first.
                "start_date": FEBRUARY["start"],
            },
            headers=org_headers,
        ).json()["id"]
        project_before = _get(client, org_headers, "projects/apollo").json()

    def fail_on_create(self, data, organization_id):
        raise RuntimeError("connection lost")

    monkeypatch.setattr(AssignmentRepository, "create", fail_on_create)
    with TestClient(
        app, base_url="https://testserver", raise_server_exceptions=False
    ) as client:
        response = client.post(f"/api/v1/teams/{team_id}/apply", headers=org_headers)

    assert response.status_code == 500
    with TestClient(app, base_url="https://testserver") as client:
        assert _get(client, org_headers, "projects/apollo").json() == project_before
        assert _get(client, org_headers, "assignments/").json() == [replaced]


@pytest.mark.commits
def test_concurrent_applies_that_together_over_allocate_give_one_201_and_one_400(
    org_headers, org_id, monkeypatch
):
    seed_person(org_id, "alice")
    team_ids = []
    with TestClient(app, base_url="https://testserver") as client:
        for project_id in ("apollo", "gemini"):
            seed_project(org_id, project_id, phases=one_phase(date_range=JANUARY))
            team_ids.append(_team(client, org_headers, project_id, [("alice", 0.6)]))

    # Both requests wait here, each inside its own open transaction and before
    # either has read the assignments, so only the lock can order them.
    barrier = threading.Barrier(2, timeout=10)
    lock = AssignmentRepository.lock

    def lock_together(self, organization_id):
        barrier.wait()
        lock(self, organization_id)

    monkeypatch.setattr(AssignmentRepository, "lock", lock_together)

    def apply(team_id: str):
        with TestClient(app, base_url="https://testserver") as client:
            return client.post(f"/api/v1/teams/{team_id}/apply", headers=org_headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(apply, team_ids))

    assert sorted(response.status_code for response in responses) == [201, 400]
    rejected = next(response for response in responses if response.status_code == 400)
    assert rejected.json() == {
        "detail": "Applying this team would exceed 1.0 FTE for: alice"
    }
    with TestClient(app, base_url="https://testserver") as client:
        assignments = _get(client, org_headers, "assignments/").json()
    assert [(a["person_id"], a["ratio"]) for a in assignments] == [("alice", 0.6)]
