import pytest

from tests.conftest import PHASE_DATES, one_phase


PYTHON = {"id": "python", "min_level": 3, "fte": 1.6}
REACT = {"id": "react", "min_level": 2, "fte": 0.4}


def _create(client, headers, **fields):
    return client.post(
        "/api/v1/projects/", json={"name": "Apollo", **fields}, headers=headers
    )


def _error_message(response) -> str:
    return response.json()["detail"][0]["msg"]


def test_skill_needs_round_trip_with_default_max_people(client, org_headers):
    response = _create(
        client, org_headers, phases=one_phase([PYTHON, {**REACT, "max_people": 2}])
    )

    assert response.status_code == 201
    project = response.json()
    assert "n_slots" not in project
    assert [
        (r["id"], r["fte"], r["max_people"])
        for r in project["phases"][0]["skill_requirements"]
    ] == [("python", 1.6, 2), ("react", 0.4, 2)]


def test_n_slots_is_ignored(client, org_headers):
    response = _create(client, org_headers, n_slots=3, phases=one_phase())

    assert response.status_code == 201
    assert "n_slots" not in response.json()


def test_top_level_skill_requirements_and_date_ranges_are_ignored(client, org_headers):
    response = _create(
        client,
        org_headers,
        skill_requirements=[PYTHON],
        date_ranges=[{"start": "2026-01-05", "end": "2026-01-30"}],
        phases=one_phase(),
    )

    assert response.status_code == 201
    project = response.json()
    assert "skill_requirements" not in project
    assert "date_ranges" not in project
    assert [phase["id"] for phase in project["phases"]] == ["main"]


@pytest.mark.parametrize(
    "fields",
    [{}, {"phases": []}, {"skill_requirements": [PYTHON]}],
    ids=["no-phases", "empty-phases", "top-level-skills-only"],
)
def test_project_without_phase_is_rejected(client, org_headers, fields):
    response = _create(client, org_headers, **fields)

    assert response.status_code == 422


def test_empty_phase_list_is_rejected_with_a_clear_message(client, org_headers):
    response = _create(client, org_headers, phases=[])

    assert response.status_code == 422
    assert "A project needs at least one phase" in _error_message(response)


def test_duplicate_phase_id_is_rejected(client, org_headers):
    response = _create(
        client,
        org_headers,
        phases=[
            {"id": "build", "skill_requirements": [PYTHON]},
            {"id": "build", "skill_requirements": [REACT]},
        ],
    )

    assert response.status_code == 422
    assert "Phase id 'build' is used more than once" in _error_message(response)


def test_phase_without_skill_requirement_is_rejected(client, org_headers):
    response = _create(
        client,
        org_headers,
        phases=[
            {"id": "design", "skill_requirements": [REACT]},
            {"id": "build", "skill_requirements": []},
        ],
    )

    assert response.status_code == 422
    assert "Phase 'build' needs at least one skill requirement" in _error_message(
        response
    )


def test_duplicate_skill_in_phase_is_rejected(client, org_headers):
    response = _create(
        client,
        org_headers,
        phases=[{"id": "build", "skill_requirements": [REACT, REACT]}],
    )

    assert response.status_code == 422
    assert "Phase 'build' requires skill 'react' more than once" in _error_message(
        response
    )


def test_same_skill_in_different_phases_is_allowed(client, org_headers):
    response = _create(
        client,
        org_headers,
        phases=[
            {"id": "design", "skill_requirements": [REACT], "date_range": PHASE_DATES},
            {"id": "build", "skill_requirements": [REACT], "date_range": PHASE_DATES},
        ],
    )

    assert response.status_code == 201


@pytest.mark.parametrize(
    ("requirement", "message"),
    [
        ({**PYTHON, "fte": 0.5}, "fte must be a multiple of 0.2"),
        ({**PYTHON, "fte": 0}, "greater than or equal to 0.2"),
        ({**PYTHON, "max_people": 1}, "max_people must be between 2 and 8"),
        ({**PYTHON, "max_people": 9}, "max_people must be between 2 and 8"),
        ({"id": "python", "min_level": 3}, "Field required"),
    ],
    ids=["off-grid", "zero", "too-few-people", "too-many-people", "missing-fte"],
)
def test_invalid_skill_need_is_rejected(client, org_headers, requirement, message):
    response = _create(client, org_headers, phases=one_phase([requirement]))

    assert response.status_code == 422
    assert message in _error_message(response)


def test_update_without_skill_requirement_is_rejected(client, org_headers):
    project = _create(client, org_headers, phases=one_phase([PYTHON])).json()

    response = client.put(
        f"/api/v1/projects/{project['id']}",
        json={"name": "Apollo", "phases": [{"id": "main", "skill_requirements": []}]},
        headers=org_headers,
    )

    assert response.status_code == 422
    stored = client.get(f"/api/v1/projects/{project['id']}", headers=org_headers)
    assert stored.json()["phases"][0]["skill_requirements"][0]["id"] == "python"
