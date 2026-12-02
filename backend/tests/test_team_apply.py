import pytest

from tests.conftest import (
    ONE_FTE_NEED,
    create_org,
    one_phase,
    register_and_login,
    seed_person,
    seed_project,
)


PHASES = [
    {
        "id": "design",
        "skill_requirements": [ONE_FTE_NEED],
        "date_range": {"start": "2026-01-01", "end": "2026-01-31"},
    },
    {
        "id": "build",
        "skill_requirements": [ONE_FTE_NEED],
        "date_range": {"start": "2026-02-01", "end": "2026-03-31"},
    },
]


@pytest.fixture(autouse=True)
def _seed(org_headers):
    organization_id = org_headers["X-Organization-Id"]
    for person_id in ("alice", "bob", "carol"):
        seed_person(organization_id, person_id)
    seed_project(
        organization_id,
        "other-project",
        phases=[*one_phase(), PHASES[0]],
    )


def _create_project(client, headers, **overrides) -> str:
    payload = {"name": "Apollo", "phases": PHASES, **overrides}
    response = client.post("/api/v1/projects/", json=payload, headers=headers)
    assert response.status_code == 201
    return response.json()["id"]


def _create_team(client, headers, project_id, members, start_date=None) -> str:
    payload = {
        "project_id": project_id,
        "members": members,
        "optimization_score": 1.0,
        "optimization_max_score": 1.0,
        "start_date": start_date,
    }
    response = client.post("/api/v1/teams/", json=payload, headers=headers)
    assert response.status_code == 201
    return response.json()["id"]


def _apply(client, headers, team_id):
    return client.post(f"/api/v1/teams/{team_id}/apply", headers=headers)


def _list_assignments(client, headers):
    return client.get("/api/v1/assignments/", headers=headers).json()


def test_phased_team_creates_one_assignment_per_member_with_phase_dates(
    client, org_headers
):
    project_id = _create_project(client, org_headers)
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [
            {"person_id": "alice", "fte_allocation": 0.6, "phase_id": "build"},
            {"person_id": "bob", "fte_allocation": 1.0, "phase_id": "build"},
        ],
    )

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 201
    created = sorted(response.json(), key=lambda a: a["person_id"])
    assert [(a["person_id"], a["ratio"]) for a in created] == [
        ("alice", 0.6),
        ("bob", 1.0),
    ]
    for assignment in created:
        assert assignment["project_id"] == project_id
        assert assignment["phase_id"] == "build"
        assert assignment["start"] == "2026-02-01"
        assert assignment["end"] == "2026-03-31"
    assert len(_list_assignments(client, org_headers)) == 2


def test_stored_phase_without_date_range_returns_400_and_writes_nothing(
    client, org_headers
):
    # The API no longer saves undated phases, but projects stored before can have them.
    project_id = "undated"
    seed_project(
        org_headers["X-Organization-Id"],
        project_id,
        phases=[PHASES[0], {**PHASES[1], "date_range": None}],
    )
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [
            {"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"},
            {"person_id": "bob", "fte_allocation": 1.0, "phase_id": "build"},
        ],
    )

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 400
    assert "build" in response.json()["detail"]
    assert _list_assignments(client, org_headers) == []


def test_member_already_fully_allocated_elsewhere_returns_400_and_writes_nothing(
    client, org_headers
):
    client.post(
        "/api/v1/assignments/",
        json={
            "person_id": "bob",
            "project_id": "other-project",
            "ratio": 1.0,
            "start": "2026-01-15",
            "end": "2026-02-15",
            "phase_id": "main",
        },
        headers=org_headers,
    )
    project_id = _create_project(client, org_headers)
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [
            {"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"},
            {"person_id": "bob", "fte_allocation": 0.4, "phase_id": "design"},
        ],
    )

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 400
    assert "bob" in response.json()["detail"]
    assert "alice" not in response.json()["detail"]
    assert [a["person_id"] for a in _list_assignments(client, org_headers)] == ["bob"]


def test_overlap_among_new_assignments_is_rejected(client, org_headers):
    project_id = _create_project(
        client,
        org_headers,
        phases=[
            {
                "id": "design",
                "skill_requirements": [ONE_FTE_NEED],
                "date_range": {"start": "2026-01-01", "end": "2026-01-31"},
            },
            {
                "id": "build",
                "skill_requirements": [ONE_FTE_NEED],
                "date_range": {"start": "2026-01-15", "end": "2026-02-15"},
            },
        ],
    )
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [
            {"person_id": "alice", "fte_allocation": 0.6, "phase_id": "design"},
            {"person_id": "alice", "fte_allocation": 0.6, "phase_id": "build"},
        ],
    )

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 400
    assert "alice" in response.json()["detail"]
    assert _list_assignments(client, org_headers) == []


def test_assignments_overlapping_at_different_times_are_not_summed(client, org_headers):
    # Alice's two kept assignments both overlap the new one but not each other, so
    # no day exceeds 1.0 FTE although 0.4 + 0.4 + 0.6 does.
    for start, end in (("2026-01-05", "2026-01-14"), ("2026-01-15", "2026-01-25")):
        client.post(
            "/api/v1/assignments/",
            json={
                "person_id": "alice",
                "project_id": "other-project",
                "ratio": 0.4,
                "start": start,
                "end": end,
                "phase_id": "main",
            },
            headers=org_headers,
        )
    project_id = _create_project(
        client,
        org_headers,
        phases=one_phase(date_range={"start": "2026-01-05", "end": "2026-01-25"}),
    )
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "alice", "fte_allocation": 0.6, "phase_id": "main"}],
    )

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 201
    assert len(_list_assignments(client, org_headers)) == 3


def test_reapplying_replaces_assignments_for_that_phase_only(client, org_headers):
    project_id = _create_project(client, org_headers)
    design_team = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"}],
    )
    build_team = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "alice", "fte_allocation": 1.0, "phase_id": "build"}],
    )
    assert _apply(client, org_headers, design_team).status_code == 201
    assert _apply(client, org_headers, build_team).status_code == 201

    # Alice is at 1.0 FTE on "design"; re-applying must not count her old
    # assignment against the new one or the FTE check would reject this.
    new_design_team = _create_team(
        client,
        org_headers,
        project_id,
        [
            {"person_id": "alice", "fte_allocation": 0.4, "phase_id": "design"},
            {"person_id": "bob", "fte_allocation": 1.0, "phase_id": "design"},
        ],
    )
    response = _apply(client, org_headers, new_design_team)

    assert response.status_code == 201
    remaining = {
        (a["person_id"], a["phase_id"], a["ratio"])
        for a in _list_assignments(client, org_headers)
    }
    assert remaining == {
        ("alice", "design", 0.4),
        ("bob", "design", 1.0),
        ("alice", "build", 1.0),
    }


def test_reapplying_keeps_assignments_of_other_projects(client, org_headers):
    other = client.post(
        "/api/v1/assignments/",
        json={
            "person_id": "carol",
            "project_id": "other-project",
            "ratio": 0.4,
            "start": "2026-01-01",
            "end": "2026-01-31",
            "phase_id": "design",
        },
        headers=org_headers,
    ).json()
    project_id = _create_project(client, org_headers)
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"}],
    )

    assert _apply(client, org_headers, team_id).status_code == 201

    ids = {a["id"] for a in _list_assignments(client, org_headers)}
    assert other["id"] in ids


@pytest.mark.parametrize("fte_allocation", [0.5, 0.12, 0.0])
def test_team_with_off_grid_allocation_is_rejected(client, org_headers, fte_allocation):
    project_id = _create_project(client, org_headers)

    response = client.post(
        "/api/v1/teams/",
        json={
            "project_id": project_id,
            "members": [
                {
                    "person_id": "alice",
                    "fte_allocation": fte_allocation,
                    "phase_id": "design",
                }
            ],
            "optimization_score": 1.0,
            "optimization_max_score": 1.0,
        },
        headers=org_headers,
    )

    assert response.status_code == 422
    assert "multiple of 20%" in response.json()["detail"][0]["msg"]
    assert client.get("/api/v1/teams/", headers=org_headers).json() == []


def test_apply_missing_team_returns_404(client, org_headers):
    response = _apply(client, org_headers, "does-not-exist")
    assert response.status_code == 404


def test_apply_team_whose_project_is_gone_returns_404(client, org_headers):
    project_id = _create_project(client, org_headers)
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"}],
    )
    client.delete(f"/api/v1/projects/{project_id}", headers=org_headers)

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 404


def test_apply_team_from_another_organization_returns_404(client, org_headers):
    project_id = _create_project(client, org_headers)
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"}],
    )
    other_headers = register_and_login(client, "other-owner@example.com")
    other_org = {
        **other_headers,
        "X-Organization-Id": create_org(client, other_headers, name="Other"),
    }

    response = _apply(client, other_org, team_id)

    assert response.status_code == 404
    assert _list_assignments(client, org_headers) == []


WINDOW = {"start": "2026-01-01", "end": "2026-03-01"}
SHIFTED_TEAM = [
    {"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"},
    {"person_id": "bob", "fte_allocation": 0.6, "phase_id": "build"},
]


def _get_project(client, headers, project_id):
    return client.get(f"/api/v1/projects/{project_id}", headers=headers).json()


def test_shifted_team_moves_project_dates_and_writes_shifted_assignments(
    client, org_headers
):
    project_id = _create_project(client, org_headers, start_window=WINDOW)
    team_id = _create_team(
        client, org_headers, project_id, SHIFTED_TEAM, start_date="2026-01-15"
    )

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 201
    assert {(a["person_id"], a["start"], a["end"]) for a in response.json()} == {
        ("alice", "2026-01-15", "2026-02-14"),
        ("bob", "2026-02-15", "2026-04-14"),
    }
    project = _get_project(client, org_headers, project_id)
    stored_need = {**ONE_FTE_NEED, "description": "", "max_people": 1}
    assert project["phases"] == [
        {
            "id": "design",
            "skill_requirements": [stored_need],
            "date_range": {"start": "2026-01-15", "end": "2026-02-14"},
        },
        {
            "id": "build",
            "skill_requirements": [stored_need],
            "date_range": {"start": "2026-02-15", "end": "2026-04-14"},
        },
    ]
    assert project["start_window"] == WINDOW


def test_shifted_team_that_over_allocates_writes_nothing(client, org_headers):
    # Bob is free during the planned design phase but booked once it is shifted.
    client.post(
        "/api/v1/assignments/",
        json={
            "person_id": "bob",
            "project_id": "other-project",
            "ratio": 1.0,
            "start": "2026-02-05",
            "end": "2026-02-10",
            "phase_id": "main",
        },
        headers=org_headers,
    )
    project_id = _create_project(client, org_headers, start_window=WINDOW)
    before = _get_project(client, org_headers, project_id)
    team_id = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "bob", "fte_allocation": 0.6, "phase_id": "design"}],
        start_date="2026-01-15",
    )

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 400
    assert "bob" in response.json()["detail"]
    assert _get_project(client, org_headers, project_id) == before
    assert [a["project_id"] for a in _list_assignments(client, org_headers)] == [
        "other-project"
    ]


def test_team_at_the_current_start_leaves_project_dates_alone(client, org_headers):
    project_id = _create_project(client, org_headers, start_window=WINDOW)
    before = _get_project(client, org_headers, project_id)
    team_id = _create_team(
        client, org_headers, project_id, SHIFTED_TEAM, start_date="2026-01-01"
    )

    response = _apply(client, org_headers, team_id)

    assert response.status_code == 201
    assert {(a["person_id"], a["start"]) for a in response.json()} == {
        ("alice", "2026-01-01"),
        ("bob", "2026-02-01"),
    }
    assert _get_project(client, org_headers, project_id) == before


def test_team_without_start_date_leaves_project_dates_alone(client, org_headers):
    project_id = _create_project(client, org_headers, start_window=WINDOW)
    before = _get_project(client, org_headers, project_id)
    team_id = _create_team(client, org_headers, project_id, SHIFTED_TEAM)

    assert _apply(client, org_headers, team_id).status_code == 201
    assert _get_project(client, org_headers, project_id) == before


def test_shifted_team_moves_the_project_assignments_of_uncovered_phases(
    client, org_headers
):
    project_id = _create_project(client, org_headers, start_window=WINDOW)
    build_team = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "bob", "fte_allocation": 1.0, "phase_id": "build"}],
    )
    assert _apply(client, org_headers, build_team).status_code == 201
    design_team = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"}],
        start_date="2026-01-15",
    )

    assert _apply(client, org_headers, design_team).status_code == 201

    assert {
        (a["person_id"], a["phase_id"], a["start"], a["end"])
        for a in _list_assignments(client, org_headers)
    } == {
        ("alice", "design", "2026-01-15", "2026-02-14"),
        ("bob", "build", "2026-02-15", "2026-04-14"),
    }


def test_shift_that_over_allocates_a_moved_assignment_writes_nothing(
    client, org_headers
):
    project_id = _create_project(client, org_headers, start_window=WINDOW)
    build_team = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "bob", "fte_allocation": 1.0, "phase_id": "build"}],
    )
    assert _apply(client, org_headers, build_team).status_code == 201
    # Bob is free after the planned build phase but booked once it is shifted.
    client.post(
        "/api/v1/assignments/",
        json={
            "person_id": "bob",
            "project_id": "other-project",
            "ratio": 1.0,
            "start": "2026-04-05",
            "end": "2026-04-10",
            "phase_id": "main",
        },
        headers=org_headers,
    )
    before_project = _get_project(client, org_headers, project_id)
    before_assignments = _list_assignments(client, org_headers)
    design_team = _create_team(
        client,
        org_headers,
        project_id,
        [{"person_id": "alice", "fte_allocation": 1.0, "phase_id": "design"}],
        start_date="2026-01-15",
    )

    response = _apply(client, org_headers, design_team)

    assert response.status_code == 400
    assert "bob" in response.json()["detail"]
    assert _get_project(client, org_headers, project_id) == before_project
    assert _list_assignments(client, org_headers) == before_assignments


def _book(client, headers, person_id, ratio, start, end):
    response = client.post(
        "/api/v1/assignments/",
        json={
            "person_id": person_id,
            "project_id": "other-project",
            "ratio": ratio,
            "start": start,
            "end": end,
            "phase_id": "main",
        },
        headers=headers,
    )
    assert response.status_code == 201


def _solve_best(client, headers, project_id):
    response = client.post(
        "/api/v1/optimization/solve",
        json={"project_id": project_id, "n_alternatives": 0},
        headers=headers,
    )
    assert response.status_code == 200
    return response.json()["best"]


def test_solved_team_of_people_busy_part_of_the_phase_applies(client, org_headers):
    # Busy at 0.6 FTE for the first half of the phase, each person averages 0.7 FTE
    # over it, but a flat share above 0.4 would exceed 1.0 FTE in that half.
    for person_id in ("alice", "bob", "carol"):
        _book(client, org_headers, person_id, 0.6, "2026-01-05", "2026-01-18")
    project_id = _create_project(
        client,
        org_headers,
        phases=[
            {
                "id": "main",
                "skill_requirements": [{**ONE_FTE_NEED, "max_people": 3}],
                "date_range": {"start": "2026-01-05", "end": "2026-02-01"},
            }
        ],
    )

    best = _solve_best(client, org_headers, project_id)

    assert sorted(m["fte_allocation"] for m in best["members"]) == [0.2, 0.4, 0.4]
    assert _apply(client, org_headers, best["id"]).status_code == 201


def test_solved_team_for_overlapping_phases_applies(client, org_headers):
    # Only alice is free, and both phases run at once: she can staff one of them.
    for person_id in ("bob", "carol"):
        _book(client, org_headers, person_id, 1.0, "2026-01-05", "2026-02-01")
    span = {"start": "2026-01-05", "end": "2026-02-01"}
    project_id = _create_project(
        client,
        org_headers,
        phases=[
            {"id": "design", "skill_requirements": [ONE_FTE_NEED], "date_range": span},
            {"id": "build", "skill_requirements": [ONE_FTE_NEED], "date_range": span},
        ],
    )

    best = _solve_best(client, org_headers, project_id)

    assert [(m["person_id"], m["fte_allocation"]) for m in best["members"]] == [
        ("alice", 1.0)
    ]
    assert _apply(client, org_headers, best["id"]).status_code == 201


def test_solved_team_replaces_the_assignments_of_a_phase_it_leaves_empty(
    client, org_headers
):
    # Alice already holds both overlapping phases at 0.6 + 0.4. The re-solve frees
    # her and gives one phase her full time, so the other phase's old assignment
    # must go, or she would be at 1.4 FTE.
    for person_id in ("bob", "carol"):
        _book(client, org_headers, person_id, 1.0, "2026-01-05", "2026-02-01")
    span = {"start": "2026-01-05", "end": "2026-02-01"}
    project_id = _create_project(
        client,
        org_headers,
        phases=[
            {"id": "design", "skill_requirements": [ONE_FTE_NEED], "date_range": span},
            {"id": "build", "skill_requirements": [ONE_FTE_NEED], "date_range": span},
        ],
    )
    current_team = _create_team(
        client,
        org_headers,
        project_id,
        [
            {"person_id": "alice", "fte_allocation": 0.6, "phase_id": "design"},
            {"person_id": "alice", "fte_allocation": 0.4, "phase_id": "build"},
        ],
    )
    assert _apply(client, org_headers, current_team).status_code == 201

    best = _solve_best(client, org_headers, project_id)

    # Which phase gets her is up to the solver's tie-break.
    phase = best["members"][0]["phase_id"]
    assert phase in {"design", "build"}
    assert [(m["person_id"], m["fte_allocation"]) for m in best["members"]] == [
        ("alice", 1.0)
    ]
    assert {c["phase_id"] for c in best["coverage"]} == {"design", "build"}
    response = _apply(client, org_headers, best["id"])
    assert response.status_code == 201
    assert {
        (a["person_id"], a["phase_id"], a["ratio"])
        for a in _list_assignments(client, org_headers)
        if a["project_id"] == project_id
    } == {("alice", phase, 1.0)}
