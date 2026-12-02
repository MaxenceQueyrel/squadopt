import random
from datetime import date, timedelta

import pytest
from optimizer.adapters.pulp_solver import PuLPTeamAssignmentSolver
from optimizer.constraints import feasible_people
from optimizer.grid import GRID_TOLERANCE
from optimizer.models import (
    AssignmentWeights,
    AvailabilityWindow,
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
FOUR_WEEKS = DateRange(start=date(2026, 1, 5), end=date(2026, 2, 1))
FIRST_TWO_WEEKS = DateRange(start=date(2026, 1, 5), end=date(2026, 1, 18))


@pytest.fixture
def solver():
    return PuLPTeamAssignmentSolver()


def _person(person_id, assignments=(), vacations=(), windows=(), **skills):
    return PersonInput(
        id=person_id,
        seniority=Seniority.SENIOR,
        skills=[SkillLevel(id=skill, level=level) for skill, level in skills.items()],
        assignments=list(assignments),
        vacations=list(vacations),
        availability_windows=list(windows),
    )


def _busy(date_range, ratio):
    return AvailabilityWindow(start=date_range.start, end=date_range.end, ratio=ratio)


def _phase(phase_id, date_range, skill_id="python", fte=1.0, max_people=None):
    return ProjectPhase(
        id=phase_id,
        skill_requirements=[SkillRequirement(id=skill_id, min_level=3, fte=fte, max_people=max_people)],
        date_range=date_range,
    )


def _allocations(result):
    return {(m.phase_id, m.person_id): m.fte_allocation for m in result.members}


def _over_allocated(projects, results, people):
    # Mirrors backend apply_team's _over_allocated_person_ids: each member becomes an
    # assignment at its fte over its phase's dates, the person's commitments elsewhere
    # are kept, and the summed load is checked on every boundary day a member covers.
    phase_ranges = {(project.id, phase.id): phase.date_range for project in projects for phase in project.phases}
    over = []
    for person in people:
        candidates = [
            (phase_ranges[result.project_id, m.phase_id], m.fte_allocation)
            for result in results
            for m in result.members
            if m.person_id == person.id
        ]
        own = candidates + [(DateRange(start=a.start, end=a.end), a.ratio) for a in person.assignments]
        boundaries = {r.start for r, _ in own} | {r.end + timedelta(days=1) for r, _ in own}
        for day in sorted(boundaries):
            if not any(r.start <= day <= r.end for r, _ in candidates):
                continue
            if sum(ratio for r, ratio in own if r.start <= day <= r.end) > 1.0 + GRID_TOLERANCE:
                over.append(person.id)
                break
    return over


# --- Commitments are capped per period --------------------------------------------------


def test_person_fully_busy_for_part_of_a_phase_is_not_proposed(solver):
    # Averaged over the phase this person has 0.5 FTE, but any flat share would put them
    # above 1.0 FTE during their busy weeks, which apply rejects.
    busy = _person("busy", assignments=[_busy(FIRST_TWO_WEEKS, 1.0)], python=5)
    project = ProjectInput(id="proj", phases=[_phase("main", FOUR_WEEKS)])

    result = solver.solve(project, [busy, _person("free", python=3)], PERF_ONLY)

    assert _allocations(result) == {("main", "free"): 1.0}
    assert result.coverage[0].available_fte == 1.0
    assert feasible_people(project.phases[0], [busy]) == []


def test_partly_busy_person_is_capped_by_their_busiest_period(solver):
    # 0.6 FTE committed for half the phase: the day-weighted average is 0.7, which would
    # give 0.6 and a load of 1.2 FTE in the first two weeks.
    partly = _person("partly", assignments=[_busy(FIRST_TWO_WEEKS, 0.6)], python=5)
    project = ProjectInput(id="proj", phases=[_phase("main", FOUR_WEEKS)])

    result = solver.solve(project, [partly], PERF_ONLY)

    assert _allocations(result) == {("main", "partly"): 0.4}
    assert result.coverage[0].available_fte == 0.4
    assert _over_allocated([project], [result], [partly]) == []


def test_availability_window_is_capped_per_period(solver):
    part_time = _person("part", windows=[_busy(FIRST_TWO_WEEKS, 0.4)], python=5)
    project = ProjectInput(id="proj", phases=[_phase("main", FOUR_WEEKS)])

    result = solver.solve(project, [part_time], PERF_ONLY)

    assert _allocations(result) == {("main", "part"): 0.4}


# --- Vacations stay averaged ---------------------------------------------------------------


def test_short_vacation_in_a_long_phase_only_trims_the_share(solver):
    # One week off in a 13-week phase takes 7/91 of the person's time: 0.92 FTE, floored to 0.8.
    quarter = DateRange(start=date(2026, 1, 5), end=date(2026, 4, 5))
    week_off = DateRange(start=date(2026, 2, 2), end=date(2026, 2, 8))
    person = _person("away", vacations=[week_off], python=5)
    project = ProjectInput(id="proj", phases=[_phase("main", quarter)])

    result = solver.solve(project, [person], PERF_ONLY)

    assert _allocations(result) == {("main", "away"): 0.8}
    assert result.coverage[0].available_fte == 0.8


def test_vacation_share_adds_to_the_busiest_period(solver):
    # Busy at 0.4 for two weeks, then a week off: 0.6 is free in the busy weeks, and the
    # vacation takes 7/28 = 0.25 of the phase, leaving 0.35, floored to 0.2.
    week_off = DateRange(start=date(2026, 1, 26), end=date(2026, 2, 1))
    person = _person("both", assignments=[_busy(FIRST_TWO_WEEKS, 0.4)], vacations=[week_off], python=5)
    project = ProjectInput(id="proj", phases=[_phase("main", FOUR_WEEKS)])

    result = solver.solve(project, [person], PERF_ONLY)

    assert _allocations(result) == {("main", "both"): 0.2}


def test_vacation_is_shared_by_overlapping_phases(solver):
    # Half the span off: the two phases together get at most 0.5 FTE, floored to 0.4.
    person = _person("away", vacations=[FIRST_TWO_WEEKS], python=5, react=5)
    project = ProjectInput(id="proj", phases=[_phase("api", FOUR_WEEKS), _phase("ui", FOUR_WEEKS, skill_id="react")])

    result = solver.solve(project, [person], PERF_ONLY)

    assert sum(_allocations(result).values()) == pytest.approx(0.4)


# --- Overlapping phases share a person's availability -------------------------------------


def test_overlapping_phases_do_not_double_book_a_person(solver):
    # The person is a better designer than developer, so the phase they can't both staff
    # goes unstaffed instead of putting them at 2.0 FTE.
    person = _person("solo", ux=5, python=3)
    project = ProjectInput(id="proj", phases=[_phase("design", FOUR_WEEKS, skill_id="ux"), _phase("build", FOUR_WEEKS)])

    result = solver.solve(project, [person], PERF_ONLY)

    assert _allocations(result) == {("design", "solo"): 1.0}
    assert [c.staffed_fte for c in result.coverage] == [1.0, 0.0]
    assert not result.fully_covered


def test_overlapping_phases_match_the_portfolio_solve(solver):
    weights = AssignmentWeights(performance=0.6, chemistry=0.2, growth=0.1, cost=0.1, handover=0.3)
    project = ProjectInput(
        id="proj",
        phases=[
            _phase("design", DateRange(start=date(2026, 1, 5), end=date(2026, 1, 25)), skill_id="ux"),
            _phase("build", DateRange(start=date(2026, 1, 19), end=date(2026, 2, 15)), fte=1.6, max_people=2),
        ],
    )
    people = [
        _person("a", ux=5, python=4).model_copy(update={"affinities": {"b": 2.0}}),
        _person("b", ux=3, python=5, assignments=[_busy(DateRange(start=date(2026, 2, 2), end=date(2026, 2, 8)), 0.4)]),
        _person("c", python=3),
    ]

    single = solver.solve(project, people, weights)
    (batch,) = solver.solve_portfolio([PortfolioProject(**project.model_dump())], people, weights).results

    assert single == batch
    assert _over_allocated([project], [single], people) == []


def test_partially_overlapping_phases_cap_only_their_overlap(solver):
    # The phases share one week: the person may be full time on each outside it, but
    # allocations are flat, so the overlap caps their sum.
    early = DateRange(start=date(2026, 1, 5), end=date(2026, 1, 25))
    late = DateRange(start=date(2026, 1, 19), end=date(2026, 2, 8))
    person = _person("solo", python=5)
    project = ProjectInput(id="proj", phases=[_phase("early", early), _phase("late", late)])

    result = solver.solve(project, [person], PERF_ONLY)

    assert sum(_allocations(result).values()) == pytest.approx(1.0)
    assert _over_allocated([project], [result], [person]) == []


def test_contested_person_is_split_by_need_not_reported_infeasible(solver):
    # Each phase alone could take the person full time; together they staff 1.0 FTE
    # instead of raising InfeasibleAssignmentError.
    person = _person("solo", python=5)
    project = ProjectInput(id="proj", phases=[_phase("a", FOUR_WEEKS), _phase("b", FOUR_WEEKS)])

    pool = solver.solve_pool(project, [person], PERF_ONLY, n_alternatives=2, min_difference=1)

    assert [sum(m.fte_allocation for m in result.members) for result in pool] == [1.0, 1.0]
    assert all(_over_allocated([project], [result], [person]) == [] for result in pool)


# --- Every proposed team passes apply's over-allocation check -------------------------------


def _random_range(rng, start, max_days):
    first = start + timedelta(days=rng.randrange(0, max_days))
    return DateRange(start=first, end=first + timedelta(days=rng.randrange(0, max_days)))


def _random_instance(rng):
    origin = date(2026, 1, 5)
    people = []
    for i in range(5):
        people.append(
            _person(
                f"p{i}",
                assignments=[
                    _busy(_random_range(rng, origin, 40), rng.choice([0.2, 0.4, 0.6, 1.0]))
                    for _ in range(rng.randrange(0, 4))
                ],
                vacations=[_random_range(rng, origin, 10) for _ in range(rng.randrange(0, 2))],
                windows=[
                    _busy(_random_range(rng, origin, 30), rng.choice([0.4, 0.6, 0.8]))
                    for _ in range(rng.randrange(0, 2))
                ],
                python=rng.choice([3, 4, 5]),
                react=rng.choice([0, 3, 5]),
            )
        )
    phases = [
        _phase(
            f"ph{k}",
            _random_range(rng, origin, 30),
            skill_id=rng.choice(["python", "react"]),
            fte=rng.choice([0.6, 1.0, 2.0]),
        )
        for k in range(rng.randrange(1, 4))
    ]
    return ProjectInput(id="proj", phases=phases), people


@pytest.mark.parametrize("seed", range(25))
def test_proposed_teams_pass_the_apply_over_allocation_check(solver, seed):
    project, people = _random_instance(random.Random(seed))

    pool = solver.solve_pool(project, people, AssignmentWeights(handover=0.2), n_alternatives=2, min_difference=1)

    for result in pool:
        assert _over_allocated([project], [result], people) == []


@pytest.mark.parametrize("seed", range(10))
def test_portfolio_teams_pass_the_apply_over_allocation_check(solver, seed):
    rng = random.Random(1000 + seed)
    first, people = _random_instance(rng)
    second, _ = _random_instance(rng)
    projects = [
        PortfolioProject(**{**project.model_dump(), "id": f"proj{i}"}) for i, project in enumerate([first, second])
    ]

    result = solver.solve_portfolio(projects, people, PERF_ONLY)

    assert _over_allocated(projects, result.results, people) == []
