from datetime import date

import pytest

from api.v1 import optimization as optimization_module
from optimizer.domain.solver import InfeasibleAssignmentError, SolverError
from optimizer.models import InfeasibilityReason, PhaseConflict, Seniority
from tests.conftest import ONE_FTE_NEED, one_phase


@pytest.fixture
def project_id(client, org_headers):
    """A project needing 2 FTE in an organization of 6 people.

    The solver's default min_difference of 2 makes every alternative disjoint
    from earlier teams at this size, so 6 people yield exactly 3 teams.
    """
    client.post("/api/v1/roles/", json={"id": "Backend Developer"}, headers=org_headers)
    for i in range(6):
        client.post(
            "/api/v1/people/",
            json={
                "name": f"Person {i}",
                "role": "Backend Developer",
                "seniority": Seniority.SENIOR,
                "working_days_per_week": 5,
            },
            headers=org_headers,
        )
    project = client.post(
        "/api/v1/projects/",
        json={"name": "Project X", "phases": one_phase([{**ONE_FTE_NEED, "fte": 2}])},
        headers=org_headers,
    ).json()
    return project["id"]


def _solve(client, headers, project_id, **overrides):
    return client.post(
        "/api/v1/optimization/solve",
        json={"project_id": project_id, **overrides},
        headers=headers,
    )


def test_solve_returns_best_team_and_requested_alternatives(
    client, org_headers, project_id
):
    response = _solve(client, org_headers, project_id, n_alternatives=2)

    assert response.status_code == 200
    body = response.json()
    assert body["best"]["id"]
    assert body["best"]["is_optimized"] is True
    assert body["best"]["created_at"] is not None
    assert len(body["alternatives"]) == 2
    for alternative in body["alternatives"]:
        assert "id" not in alternative
        assert len(alternative["members"]) == 2
        assert alternative["optimization_score"] <= body["best"]["optimization_score"]


def test_solve_defaults_to_two_alternatives(client, org_headers, project_id):
    response = _solve(client, org_headers, project_id)

    assert len(response.json()["alternatives"]) == 2


def test_solve_persists_only_the_best_team(client, org_headers, project_id):
    body = _solve(client, org_headers, project_id, n_alternatives=3).json()

    teams = client.get("/api/v1/teams/", headers=org_headers).json()
    assert [team["id"] for team in teams] == [body["best"]["id"]]


def test_solve_with_zero_alternatives_returns_empty_list(
    client, org_headers, project_id
):
    response = _solve(client, org_headers, project_id, n_alternatives=0)

    assert response.status_code == 200
    assert response.json()["alternatives"] == []


@pytest.mark.parametrize("n_alternatives", [-1, 6])
def test_solve_rejects_out_of_range_n_alternatives(
    client, org_headers, project_id, n_alternatives
):
    response = _solve(client, org_headers, project_id, n_alternatives=n_alternatives)

    assert response.status_code == 422


def test_solve_defaults_to_alternatives_dropping_two_people(
    client, org_headers, project_id
):
    body = _solve(client, org_headers, project_id, n_alternatives=5).json()

    assert len(body["alternatives"]) == 2


def test_solve_with_min_difference_one_returns_more_alternatives(
    client, org_headers, project_id
):
    body = _solve(
        client, org_headers, project_id, n_alternatives=5, min_difference=1
    ).json()

    teams = [body["best"], *body["alternatives"]]
    assert len(body["alternatives"]) == 5
    member_sets = [frozenset(m["person_id"] for m in t["members"]) for t in teams]
    assert len(set(member_sets)) == len(teams)


@pytest.mark.parametrize("min_difference", [0, 6])
def test_solve_rejects_out_of_range_min_difference(
    client, org_headers, project_id, min_difference
):
    response = _solve(client, org_headers, project_id, min_difference=min_difference)

    assert response.status_code == 422


def test_promoting_a_proposal_creates_a_team(client, org_headers, project_id):
    proposal = _solve(client, org_headers, project_id).json()["alternatives"][0]

    response = client.post(
        "/api/v1/teams/",
        json={"project_id": project_id, **proposal},
        headers=org_headers,
    )

    assert response.status_code == 201
    team = response.json()
    assert team["project_id"] == project_id
    assert team["members"] == proposal["members"]
    assert team["optimization_score"] == proposal["optimization_score"]
    assert team["coverage"] == proposal["coverage"]
    assert team["fully_covered"] == proposal["fully_covered"]
    assert team["is_optimized"] is True
    assert (
        client.get(f"/api/v1/teams/{team['id']}", headers=org_headers).status_code
        == 200
    )


def test_create_team_requires_organization_membership(client, org_headers, project_id):
    headers = {"Authorization": org_headers["Authorization"]}

    response = client.post(
        "/api/v1/teams/",
        json={
            "project_id": project_id,
            "members": [],
            "optimization_score": 1.0,
            "optimization_max_score": 2.0,
        },
        headers=headers,
    )

    assert response.status_code == 422


NOVEMBER = [{"start": "2026-11-01", "end": "2026-11-30"}]


def _busy_person_setup(client, headers):
    """Creates a person fully assigned to project A, and project B overlapping it.

    The person is the only one in the organization, so they are proposed whenever
    they are a feasible candidate and left out only when the solver sees them as
    booked.
    """
    client.post("/api/v1/roles/", json={"id": "Backend Developer"}, headers=headers)
    bob_id = client.post(
        "/api/v1/people/",
        json={
            "name": "Bob",
            "role": "Backend Developer",
            "seniority": Seniority.SENIOR,
        },
        headers=headers,
    ).json()["id"]
    project_ids = [
        client.post(
            "/api/v1/projects/",
            json={
                "name": name,
                "phases": one_phase(date_range=NOVEMBER[0]),
            },
            headers=headers,
        ).json()["id"]
        for name in ("Project A", "Project B")
    ]
    client.post(
        "/api/v1/assignments/",
        json={
            "person_id": bob_id,
            "project_id": project_ids[0],
            "ratio": 1.0,
            "phase_id": "main",
            **NOVEMBER[0],
        },
        headers=headers,
    )
    return bob_id, project_ids[0], project_ids[1]


def _best_member_ids(response):
    return [m["person_id"] for m in response.json()["best"]["members"]]


def test_solve_skips_person_fully_assigned_to_another_project(client, org_headers):
    bob_id, _, project_b = _busy_person_setup(client, org_headers)

    response = _solve(client, org_headers, project_b, n_alternatives=0)

    assert response.status_code == 200
    assert bob_id not in _best_member_ids(response)


def test_solve_ignores_assignments_on_the_project_being_solved(client, org_headers):
    bob_id, project_a, _ = _busy_person_setup(client, org_headers)

    response = _solve(client, org_headers, project_a, n_alternatives=0)

    assert response.status_code == 200
    assert _best_member_ids(response) == [bob_id]


def test_solve_reports_coverage_for_best_and_alternatives(
    client, org_headers, project_id
):
    body = _solve(client, org_headers, project_id, n_alternatives=2).json()

    for proposal in [body["best"], *body["alternatives"]]:
        assert proposal["fully_covered"] is True
        assert proposal["coverage"] == [
            {
                "phase_id": "main",
                "required_fte": 2.0,
                "staffed_fte": 2.0,
                "available_fte": 6.0,
                "fte_met": True,
                "skills": [
                    {
                        "skill_id": "general",
                        "required_level": 0.0,
                        "required_fte": 2.0,
                        "best_level": 0.0,
                        "covered_fte": 2.0,
                        "met": True,
                    }
                ],
            }
        ]


def test_solve_reports_unmet_skill_and_persists_coverage(client, org_headers):
    client.post("/api/v1/roles/", json={"id": "Backend Developer"}, headers=org_headers)
    client.post("/api/v1/skills/", json={"id": "python"}, headers=org_headers)
    for name, level in (("Ada", 3), ("Bea", 1)):
        client.post(
            "/api/v1/people/",
            json={
                "name": name,
                "role": "Backend Developer",
                "seniority": Seniority.SENIOR,
                "skills": [{"id": "python", "level": level}],
            },
            headers=org_headers,
        )
    project_id = client.post(
        "/api/v1/projects/",
        json={
            "name": "Project Y",
            "phases": one_phase([{"id": "python", "min_level": 2, "fte": 2}]),
        },
        headers=org_headers,
    ).json()["id"]

    best = _solve(client, org_headers, project_id, n_alternatives=0).json()["best"]

    # Bea is below min_level, so only Ada's single FTE can staff the 2 FTE need.
    assert [m["skill_allocations"] for m in best["members"]] == [
        [{"skill_id": "python", "fte": 1.0}]
    ]
    assert best["fully_covered"] is False
    assert best["coverage"][0]["required_fte"] == 2.0
    assert best["coverage"][0]["fte_met"] is False
    assert best["coverage"][0]["skills"] == [
        {
            "skill_id": "python",
            "required_level": 2.0,
            "required_fte": 2.0,
            "best_level": 3.0,
            "covered_fte": 1.0,
            "met": False,
        }
    ]
    saved = client.get(f"/api/v1/teams/{best['id']}", headers=org_headers).json()
    assert saved["coverage"] == best["coverage"]
    assert saved["members"] == best["members"]
    assert saved["fully_covered"] is False


def test_solve_splits_a_need_on_the_allocation_grid(client, org_headers):
    client.post("/api/v1/roles/", json={"id": "Backend Developer"}, headers=org_headers)
    for name, ratio in (("Ada", 0.5), ("Bea", 0.7)):
        client.post(
            "/api/v1/people/",
            json={
                "name": name,
                "role": "Backend Developer",
                "seniority": Seniority.SENIOR,
                "availability_windows": [
                    {"start": "2026-11-01", "end": "2026-11-30", "ratio": ratio}
                ],
            },
            headers=org_headers,
        )
    project_id = client.post(
        "/api/v1/projects/",
        json={
            "name": "Project S",
            "phases": one_phase([{**ONE_FTE_NEED, "max_people": 2}], NOVEMBER[0]),
        },
        headers=org_headers,
    ).json()["id"]

    best = _solve(client, org_headers, project_id, n_alternatives=0).json()["best"]

    # Availabilities floor to 0.4 and 0.6, never an even 0.5 + 0.5 split.
    assert sorted(m["fte_allocation"] for m in best["members"]) == [0.4, 0.6]
    assert best["fully_covered"] is True
    applied = client.post(f"/api/v1/teams/{best['id']}/apply", headers=org_headers)
    assert applied.status_code == 201
    assert sorted(a["ratio"] for a in applied.json()) == [0.4, 0.6]


# The need is sized to what the pool can staff, so no real project is infeasible;
# the 409 path is exercised by making the solver raise.
CONFLICT = PhaseConflict(
    phase_id="main",
    reason=InfeasibilityReason.FTE_NOT_REACHABLE,
    required_fte=1.0,
    need_fte=1.0,
)


def _raise_infeasible(project, *args, **kwargs):
    raise InfeasibleAssignmentError(project.id, [CONFLICT])


def test_solve_returns_409_with_conflicts_when_no_team_is_feasible(
    client, org_headers, project_id, monkeypatch
):
    monkeypatch.setattr(optimization_module.solver, "solve_pool", _raise_infeasible)

    response = _solve(client, org_headers, project_id)

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["project_id"] == project_id
    assert detail["message"]
    assert [
        (c["phase_id"], c["reason"], c["required_fte"], c["need_fte"])
        for c in detail["conflicts"]
    ] == [("main", "fte_not_reachable", 1.0, 1.0)]
    assert client.get("/api/v1/teams/", headers=org_headers).json() == []


def test_solve_returns_503_when_the_solver_fails(
    client, org_headers, project_id, monkeypatch
):
    def raise_solver_error(*args, **kwargs):
        raise SolverError("CBC found no solution within 10s.")

    monkeypatch.setattr(optimization_module.solver, "solve_pool", raise_solver_error)

    response = _solve(client, org_headers, project_id)

    assert response.status_code == 503
    assert "CBC found no solution" in response.json()["detail"]
    assert client.get("/api/v1/teams/", headers=org_headers).json() == []


def test_solve_rejects_a_completed_project(client, org_headers):
    project = client.post(
        "/api/v1/projects/",
        json={"name": "Done", "phases": one_phase(), "completed_at": "2026-10-01"},
        headers=org_headers,
    ).json()

    response = _solve(client, org_headers, project["id"])

    assert response.status_code == 422
    assert "completed" in response.json()["detail"]
    assert client.get("/api/v1/teams/", headers=org_headers).json() == []


WEEK_1 = {"start": "2026-01-05", "end": "2026-01-11"}
WEEK_2 = {"start": "2026-01-12", "end": "2026-01-18"}
WEEK_3 = {"start": "2026-01-19", "end": "2026-01-25"}
WINDOW = {"start": WEEK_1["start"], "end": WEEK_3["start"]}


def _create_person(client, headers, name, vacations=()):
    return client.post(
        "/api/v1/people/",
        json={
            "name": name,
            "role": "Backend Developer",
            "seniority": Seniority.SENIOR,
            "vacations": list(vacations),
        },
        headers=headers,
    ).json()["id"]


def test_solve_without_window_reports_no_start(client, org_headers, project_id):
    body = _solve(client, org_headers, project_id).json()

    assert body["start_candidates"] == []
    assert body["best"]["start_date"] is None
    assert all(a["start_date"] is None for a in body["alternatives"])


def test_solve_with_window_scans_weekly_starts(client, org_headers, project_id):
    project = client.get(f"/api/v1/projects/{project_id}", headers=org_headers).json()
    client.put(
        f"/api/v1/projects/{project_id}",
        json={
            **project,
            "phases": [{**project["phases"][0], "date_range": WEEK_1}],
            "start_window": WINDOW,
        },
        headers=org_headers,
    )

    response = _solve(client, org_headers, project_id, n_alternatives=2)

    assert response.status_code == 200
    body = response.json()
    candidates = body["start_candidates"]
    assert [c["start"] for c in candidates] == [
        WEEK_1["start"],
        WEEK_2["start"],
        WEEK_3["start"],
    ]
    assert all(c["feasible"] and c["fully_covered"] for c in candidates)
    # Nobody's availability changes across the window, so the earliest start wins.
    assert body["best"]["start_date"] == WEEK_1["start"]
    assert len(body["alternatives"]) == 2
    assert all(a["start_date"] == WEEK_1["start"] for a in body["alternatives"])
    saved = client.get(f"/api/v1/teams/{body['best']['id']}", headers=org_headers)
    assert saved.json()["start_date"] == WEEK_1["start"]


def test_solve_with_window_passes_min_difference(client, org_headers, project_id):
    project = client.get(f"/api/v1/projects/{project_id}", headers=org_headers).json()
    client.put(
        f"/api/v1/projects/{project_id}",
        json={
            **project,
            "phases": [{**project["phases"][0], "date_range": WEEK_1}],
            "start_window": WINDOW,
        },
        headers=org_headers,
    )

    body = _solve(
        client, org_headers, project_id, n_alternatives=5, min_difference=1
    ).json()

    assert len(body["alternatives"]) == 5


def test_solve_with_window_skips_infeasible_starts(client, org_headers, monkeypatch):
    client.post("/api/v1/roles/", json={"id": "Backend Developer"}, headers=org_headers)
    _create_person(client, org_headers, "Leaving", [WEEK_2, WEEK_3])
    staying_id = _create_person(client, org_headers, "Staying")
    real_solve = optimization_module.solver.solve

    def solve_unless_first_week(project, *args, **kwargs):
        if project.phases[0].date_range.start == date.fromisoformat(WEEK_1["start"]):
            _raise_infeasible(project)
        return real_solve(project, *args, **kwargs)

    monkeypatch.setattr(optimization_module.solver, "solve", solve_unless_first_week)
    project_id = client.post(
        "/api/v1/projects/",
        json={
            "name": "Project W",
            "phases": one_phase(date_range=WEEK_1),
            "start_window": WINDOW,
        },
        headers=org_headers,
    ).json()["id"]

    response = _solve(client, org_headers, project_id, n_alternatives=0)

    assert response.status_code == 200
    body = response.json()
    first, second, third = body["start_candidates"]
    assert first == {
        "start": WEEK_1["start"],
        "feasible": False,
        "score": None,
        "max_score": None,
        "fully_covered": None,
        "team": None,
    }
    assert second["feasible"] and third["feasible"]
    assert body["best"]["start_date"] == WEEK_2["start"]
    assert [m["person_id"] for m in body["best"]["members"]] == [staying_id]
    assert second["team"]["members"] == body["best"]["members"]
    assert second["team"]["start_date"] == WEEK_2["start"]
    assert third["team"]["start_date"] == WEEK_3["start"]
    assert [m["person_id"] for m in third["team"]["members"]] == [staying_id]


def test_start_candidates_carry_their_team_and_can_be_applied(client, org_headers):
    client.post("/api/v1/roles/", json={"id": "Backend Developer"}, headers=org_headers)
    late_id = _create_person(client, org_headers, "Late", vacations=[WEEK_1, WEEK_2])
    early_id = _create_person(client, org_headers, "Early", vacations=[WEEK_3])
    project_id = client.post(
        "/api/v1/projects/",
        json={
            "name": "Project V",
            "phases": one_phase(date_range=WEEK_1),
            "start_window": WINDOW,
        },
        headers=org_headers,
    ).json()["id"]

    body = _solve(client, org_headers, project_id).json()
    candidates = body["start_candidates"]

    assert [c["team"]["start_date"] for c in candidates] == [
        c["start"] for c in candidates
    ]
    assert all(c["team"]["optimization_score"] == c["score"] for c in candidates)
    assert body["best"]["start_date"] == WEEK_1["start"]
    assert [m["person_id"] for m in body["best"]["members"]] == [early_id]
    later = candidates[2]["team"]
    assert [m["person_id"] for m in later["members"]] == [late_id]
    assert [
        t["id"] for t in client.get("/api/v1/teams/", headers=org_headers).json()
    ] == [body["best"]["id"]]

    team_id = client.post(
        "/api/v1/teams/",
        json={"project_id": project_id, **later},
        headers=org_headers,
    ).json()["id"]
    response = client.post(f"/api/v1/teams/{team_id}/apply", headers=org_headers)

    assert response.status_code == 201
    assert [(a["person_id"], a["start"]) for a in response.json()] == [
        (late_id, WEEK_3["start"])
    ]
    project = client.get(f"/api/v1/projects/{project_id}", headers=org_headers).json()
    assert project["phases"][0]["date_range"] == WEEK_3


def test_solve_with_window_returns_409_when_every_start_is_infeasible(
    client, org_headers, monkeypatch
):
    client.post("/api/v1/roles/", json={"id": "Backend Developer"}, headers=org_headers)
    _create_person(client, org_headers, "Solo")
    monkeypatch.setattr(optimization_module.solver, "solve", _raise_infeasible)
    project_id = client.post(
        "/api/v1/projects/",
        json={
            "name": "Project Z",
            "phases": one_phase(date_range=WEEK_1),
            "start_window": WINDOW,
        },
        headers=org_headers,
    ).json()["id"]

    response = _solve(client, org_headers, project_id)

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["project_id"] == project_id
    assert [c["reason"] for c in detail["conflicts"]] == ["fte_not_reachable"]
    assert client.get("/api/v1/teams/", headers=org_headers).json() == []
