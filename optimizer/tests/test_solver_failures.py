from datetime import date

import pulp
import pytest

from optimizer.adapters.pulp_solver import SOLVER_GAP_REL, SOLVER_TIME_LIMIT_SECONDS, PuLPTeamAssignmentSolver
from optimizer.domain.solver import InfeasibleAssignmentError, SolverError
from optimizer.models import (
    AssignmentWeights,
    DateRange,
    PersonInput,
    PortfolioProject,
    ProjectInput,
    ProjectPhase,
    Seniority,
    SkillLevel,
    SkillRequirement,
)

PERF_ONLY = AssignmentWeights(performance=1.0, chemistry=0.0, growth=0.0, cost=0.0)
WITH_PAIRS = AssignmentWeights(performance=1.0, chemistry=1.0, growth=0.0, cost=0.0, handover=1.0)
SPAN = DateRange(start=date(2026, 1, 5), end=date(2026, 1, 25))


@pytest.fixture
def solver():
    return PuLPTeamAssignmentSolver()


def _person(person_id, **affinities):
    return PersonInput(
        id=person_id,
        seniority=Seniority.SENIOR,
        skills=[SkillLevel(id="python", level=4)],
        affinities=affinities,
    )


def _project(fte=2.0, n_phases=1):
    phases = [
        ProjectPhase(id=f"phase-{k}", skill_requirements=[SkillRequirement(id="python", min_level=3, fte=fte)])
        for k in range(n_phases)
    ]
    return ProjectInput(id="proj-test", phases=phases)


@pytest.fixture
def pool():
    return [_person(f"p{i}") for i in range(4)]


def _no_solution(self, *args, **kwargs):
    self.status = pulp.LpStatusNotSolved
    self.sol_status = pulp.LpSolutionNoSolutionFound
    return self.status


def test_colliding_person_ids_solve(solver):
    # PuLP maps "-" to "_" in names, so names built from ids made these two one variable.
    result = solver.solve(_project(), [_person("p-a"), _person("p_a")], PERF_ONLY)

    assert sorted(m.person_id for m in result.members) == ["p-a", "p_a"]
    assert result.fully_covered


def test_colliding_person_ids_solve_with_pair_and_handover_variables(solver):
    people = [
        _person("p-a", **{"p_a": 3.0, "p-b": -2.0}),
        _person("p_a", **{"p_b": -2.0}),
        _person("p-b", **{"p_b": 3.0}),
        _person("p_b"),
    ]

    result = solver.solve(_project(n_phases=2), people, WITH_PAIRS)

    assert result.fully_covered


@pytest.mark.parametrize(
    ("solver", "time_limit"),
    [(PuLPTeamAssignmentSolver(), SOLVER_TIME_LIMIT_SECONDS), (PuLPTeamAssignmentSolver(time_limit_seconds=3), 3)],
)
def test_every_cbc_call_has_the_time_limit_and_gap(solver, time_limit, pool, monkeypatch):
    commands = []
    original = pulp.LpProblem.solve

    def recording(self, solver=None, **kwargs):
        commands.append(solver)
        return original(self, solver, **kwargs)

    monkeypatch.setattr(pulp.LpProblem, "solve", recording)
    solver.solve_pool(_project(n_phases=2), pool, WITH_PAIRS)
    solver.solve_portfolio(
        [PortfolioProject(id=f"proj-{i}", phases=_project().phases) for i in range(2)], pool, PERF_ONLY
    )

    assert commands
    assert all(c.timeLimit == time_limit for c in commands)
    assert all(c.optionsDict["gapRel"] == SOLVER_GAP_REL for c in commands)


def test_a_tiny_time_limit_raises_solver_error(pool, monkeypatch):
    # A real sub-millisecond CBC run sometimes reports the model infeasible instead of
    # unsolved, so the timeout is simulated once CBC receives the configured limit.
    commands = []

    def times_out(self, solver=None, **kwargs):
        commands.append(solver)
        return _no_solution(self)

    monkeypatch.setattr(pulp.LpProblem, "solve", times_out)

    with pytest.raises(SolverError, match=r"within 0\.001s"):
        PuLPTeamAssignmentSolver(time_limit_seconds=0.001).solve(_project(), pool, PERF_ONLY)
    assert [c.timeLimit for c in commands] == [0.001]


def test_cbc_crash_raises_solver_error(solver, pool, monkeypatch):
    def crash(self, *args, **kwargs):
        raise pulp.PulpSolverError("Pulp: Error while executing cbc")

    monkeypatch.setattr(pulp.LpProblem, "solve", crash)

    with pytest.raises(SolverError, match="Error while executing cbc"):
        solver.solve(_project(), pool, PERF_ONLY)


def test_timeout_without_solution_raises_solver_error_not_infeasibility(solver, pool, monkeypatch):
    monkeypatch.setattr(pulp.LpProblem, "solve", _no_solution)

    with pytest.raises(SolverError) as excinfo:
        solver.solve(_project(), pool, PERF_ONLY)
    assert not isinstance(excinfo.value, InfeasibleAssignmentError)


def test_portfolio_timeout_without_solution_raises_solver_error(solver, pool, monkeypatch):
    original = pulp.LpProblem.solve

    def portfolio_times_out(self, *args, **kwargs):
        if self.name == "portfolio_assignment":
            return _no_solution(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pulp.LpProblem, "solve", portfolio_times_out)

    with pytest.raises(SolverError):
        solver.solve_portfolio([PortfolioProject(id="proj-0", phases=_project().phases)], pool, PERF_ONLY)


def test_start_scan_propagates_solver_error(solver, pool, monkeypatch):
    project = ProjectInput(
        id="proj-test",
        phases=[
            ProjectPhase(
                id="main", skill_requirements=[SkillRequirement(id="python", min_level=3, fte=1.0)], date_range=SPAN
            )
        ],
    )
    monkeypatch.setattr(pulp.LpProblem, "solve", _no_solution)

    with pytest.raises(SolverError):
        solver.solve_pool_over_starts(project, pool, PERF_ONLY, start_window=SPAN)


def test_timeout_with_a_feasible_solution_uses_it(solver, pool, monkeypatch):
    original = pulp.LpProblem.solve

    def stopped_with_solution(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.sol_status = pulp.LpSolutionIntegerFeasible
        return self.status

    monkeypatch.setattr(pulp.LpProblem, "solve", stopped_with_solution)

    result = solver.solve(_project(), pool, PERF_ONLY)

    assert result.fully_covered


def test_alternative_timeout_keeps_the_optimum(solver, pool, monkeypatch):
    original = pulp.LpProblem.solve
    team_solves = []

    def alternatives_time_out(self, *args, **kwargs):
        if self.name == "team_assignment":
            team_solves.append(self)
            if len(team_solves) > 1:
                return _no_solution(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pulp.LpProblem, "solve", alternatives_time_out)

    results = solver.solve_pool(_project(), pool, PERF_ONLY, n_alternatives=2)

    assert len(results) == 1
    assert results[0].fully_covered
