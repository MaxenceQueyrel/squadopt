from tests.conftest import ONE_FTE_NEED, PHASE_DATES, one_phase, seed_project


UNDATED_PHASES = [
    {"id": "design", "skill_requirements": [ONE_FTE_NEED], "date_range": PHASE_DATES},
    {"id": "build", "skill_requirements": [ONE_FTE_NEED]},
]
BACKWARDS = {"start": "2026-01-30", "end": "2026-01-05"}


def _create(client, headers, phases):
    return client.post(
        "/api/v1/projects/",
        json={"name": "Apollo", "phases": phases},
        headers=headers,
    )


def _error_message(response) -> str:
    return response.json()["detail"][0]["msg"]


def test_create_with_an_undated_phase_is_rejected(client, org_headers):
    response = _create(client, org_headers, UNDATED_PHASES)

    assert response.status_code == 422
    assert "Phase 'build' needs a date range" in _error_message(response)


def test_update_with_an_undated_phase_is_rejected(client, org_headers):
    project = _create(client, org_headers, one_phase()).json()

    response = client.put(
        f"/api/v1/projects/{project['id']}",
        json={"name": "Apollo", "phases": UNDATED_PHASES},
        headers=org_headers,
    )

    assert response.status_code == 422
    assert "Phase 'build' needs a date range" in _error_message(response)
    stored = client.get(f"/api/v1/projects/{project['id']}", headers=org_headers)
    assert [p["date_range"] for p in stored.json()["phases"]] == [PHASE_DATES]


def test_create_with_a_range_ending_before_it_starts_is_rejected(client, org_headers):
    response = _create(client, org_headers, one_phase(date_range=BACKWARDS))

    assert response.status_code == 422
    assert "End date must not be before start date" in _error_message(response)


def test_update_with_a_range_ending_before_it_starts_is_rejected(client, org_headers):
    project = _create(client, org_headers, one_phase()).json()

    response = client.put(
        f"/api/v1/projects/{project['id']}",
        json={"name": "Apollo", "phases": one_phase(date_range=BACKWARDS)},
        headers=org_headers,
    )

    assert response.status_code == 422
    assert "End date must not be before start date" in _error_message(response)


def test_one_day_range_is_accepted(client, org_headers):
    one_day = {"start": "2026-01-05", "end": "2026-01-05"}

    response = _create(client, org_headers, one_phase(date_range=one_day))

    assert response.status_code == 201
    assert response.json()["phases"][0]["date_range"] == one_day


def test_stored_undated_project_still_loads(client, org_headers):
    seed_project(
        org_headers["X-Organization-Id"],
        "undated",
        phases=[{**one_phase()[0], "date_range": None}],
    )

    response = client.get("/api/v1/projects/undated", headers=org_headers)

    assert response.status_code == 200
    assert response.json()["phases"][0]["date_range"] is None
