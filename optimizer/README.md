# Optimizer

Framework-agnostic Operations Research engine for team assignment. Contains zero HTTP, database, or I/O code — it is a pure computation library consumed by the backend.

Managed with **uv** as a workspace member.

> For the mathematical model (objective, constraints, phased/handover formulation), see [the root README's "Optimization model" section](../README.md#optimization-model). This document covers the code structure only.

---

## Prerequisites

| Tool | Minimum version |
|------|----------------|
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | 0.5 |
| Python | 3.12 |

---

## Install

Install from the **repo root** (the workspace wires everything together):

```bash
uv sync
```

---

## Project structure

```
optimizer/
├── src/optimizer/
│   ├── models/             Input/output Pydantic models
│   │   ├── project.py        ProjectInput, ProjectPhase
│   │   ├── person.py         PersonInput
│   │   ├── skill.py          Skill, SkillLevel, SkillRequirement (min_level, fte, max_people)
│   │   ├── date_range.py     DateRange, AvailabilityWindow
│   │   ├── seniority.py      Seniority
│   │   ├── assignment.py     AssignmentWeights, AssignedMember, SkillAllocation, AssignmentResult
│   │   ├── coverage.py       PhaseCoverage, SkillCoverage
│   │   ├── infeasibility.py  InfeasibilityReason, PhaseConflict
│   │   └── start_scan.py     StartCandidate, StartDateScan (flexible start window)
│   ├── grid.py            0.2-FTE allocation grid: STEPS_PER_FTE, ALLOCATION_STEP, floor_to_grid, is_on_grid
│   ├── objectives.py       Per-(person, skill) scoring (level, growth, cost, preference)
│   ├── constraints.py     Feasibility filter (flat availability of at least one step)
│   ├── coverage.py        FTE and per-skill coverage of a selected team
│   ├── availability.py    Daily FTE availability, its lowest day, vacation share, and the flat cap over a date range
│   ├── schedule.py        Schedule anchor and rigid shift of a project's dates
│   ├── domain/
│   │   └── solver.py        AssignmentSolverPort — abstract interface callers depend on
│   └── adapters/
│       └── pulp_solver.py    PuLPTeamAssignmentSolver — MILP implementation (PuLP / CBC)
├── example/                Jupyter notebooks demonstrating usage
└── tests/
```

`domain/` defines the port; `adapters/` provides a concrete implementation. The backend depends only on `AssignmentSolverPort`, so the solving library (PuLP today) could be swapped for another MILP backend without touching callers.

---

## How the solver works

`PuLPTeamAssignmentSolver.solve()` takes a project, a list of candidates, and weights, and returns the optimal assignment as an `AssignmentResult`.

1. **Feasibility filter** (`constraints.feasible_people`) — drops anyone whose flat availability over the phase (`availability.flat_availability`), floored to the grid, is below one step (0.2 FTE). Allocations are flat over a phase, so the cap is the person's tightest day, not their average. Each day's ratio is the covering window's ratio (or the working-pattern ratio) minus the load committed on other projects, floored at 0, and the lowest of these over the phase is kept (`lowest_availability`). Vacations are averaged instead: the ratio they remove is spread evenly over the phase (`vacation_share`) and subtracted. Someone booked full time for one week of a phase is out of it, while one week off in a three-month phase only trims their share.
2. **Per-share scores** (`objectives.compute_skill_scores`) — for each (person, required skill): the person's level in that skill over 5, whether the skill is a growth target or a preference, and the seniority-based cost term (junior 1, mid 2/3, senior 1/3, lead 0).
3. **Need** — each skill's `fte`, capped by what its qualified people can supply (availability, `max_people`), computed jointly by a small MILP because one person's availability may be claimed by several skills. A short supply becomes partial coverage, not an error.
4. **MILP build** — per (person, skill) integer day counts `d ∈ {0..5}` (share = 0.2·d), created only for people at or above the skill's `min_level`, with a binary "fills this skill" flag counted against `max_people`. Each person's days stay within their floored flat availability, a binary selection variable links to the skills they fill, and each phase's days stay within its need. Wherever a person's candidate phases overlap, the phases cut the timeline into periods at every boundary. In each period where two or more of them are active, the person's summed days must fit that period's lowest daily ratio, minus the largest vacation share among those phases (`_couplings`). The portfolio solve uses the same builder across projects. The days of all phases sum to the project's need: the sum of the phases' needs, or, when phases compete for a person, the most they can staff together under those period constraints (`_joint_staffable_steps`). Chemistry (shared FTE capped by each person's total) is added on top; a pair's affinity is the mean of both people's one-way entries, a missing entry counting as 0, so candidate order never changes the result.
5. **Solve** — `pulp.PULP_CBC_CMD` maximises the objective, minus a tiny per-person and per-share headcount penalty that prefers fewer, fuller allocations. Every CBC call goes through one helper, `_solve`, with a time limit (the `time_limit_seconds` constructor argument, `SOLVER_TIME_LIMIT_SECONDS` = 10 s per call by default) and a small relative gap (`SOLVER_GAP_REL`, 1e-5, small enough to keep the headcount tie-break). A call that times out with a feasible solution uses the best one found. A CBC failure, or a timeout with no solution, raises `SolverError`, which is distinct from `InfeasibleAssignmentError`.
6. **Phased projects** — if the project defines `phases`, they are solved jointly in a single MILP. Overlapping phases share each person's availability through the period constraints of step 4, so a person is never booked above their capacity across them. A phase without dates overlaps every other phase. With a `handover` weight > 0, the FTE a person keeps across consecutive phases is rewarded.

### Allocation grid and skill needs

- Every allocation is a multiple of `grid.ALLOCATION_STEP` (0.2 FTE, one day per week). Availability, per phase and per period, is floored to it (0.87 → 0.8).
- A scope's FTE is the sum of its `SkillRequirement.fte` (0.2 to 5.0, on the grid). `max_people` caps how many people the skill may be split across: it defaults to `ceil(fte)` and ranges from `ceil(fte)` to `fte / 0.2`. The grid wins over an even split: 1 FTE over two people is 0.8 + 0.2 or 0.6 + 0.4, never 0.5 + 0.5.
- `min_level` is a hard rule: only people at or above it fill that skill. One person may fill several skills; their shares add up within their availability.
- `AssignedMember.fte_allocation` is the person's total; `skill_allocations` breaks it down per skill. `SkillCoverage.met` compares `covered_fte` with the skill's `required_fte`.

See the root README for the full formulation of each term.

### Flexible start window

`solve_pool_over_starts()` picks the start date as well as the team, inside an explicit `start_window: DateRange` (passed as an argument, not stored on `ProjectInput`).

- **Rigid shift** (`schedule.shift_project`): every top-level `date_range` and every phase `date_range` moves by the same offset, so durations and gaps are kept. The **anchor** (`schedule.schedule_anchor`) is the earliest date across all of these ranges; the backend uses the same function to shift a project's dates when a team is applied.
- **Candidates**: weekly starts `start_window.start + 7k` while `≤ start_window.end`. The window bounds the start only; the project may end after it. No cap is enforced here (the API caps it at 52).
- **Per candidate**: the project is shifted so its anchor lands on the candidate and solved for the optimum only. Since dates act only through availability, this reuses the MILP unchanged.
- **Ranking**: fully covered first, then highest score, then earliest start.
- **Result**: a `StartDateScan` with `best_start`, the full `solve_pool` at that start (each `AssignmentResult.start_date` set to it; it stays `None` from plain `solve_pool`), and one `StartCandidate` per start carrying the optimum found there as `team` (its `start_date` set to that start), so any start can be inspected without another solve. Infeasible starts are kept with `feasible=False` and `team=None`; if every start is infeasible, the earliest one's `InfeasibleAssignmentError` is raised. A `SolverError` at any start aborts the scan.
- **Time budget**: `time_limit_seconds` (10 s by default) applies per CBC call. Each start takes one capacity call per staffed phase, one joint capacity call when phases overlap, and the optimum itself; the final pool adds the same capacity calls plus `1 + n_alternatives` solves. A 52-start scan could thus run for up to 52 × (number of phases + 2) calls, so the scan as a whole stops once `start_scan_budget_seconds` (60 s by default) is spent: the start in progress finishes, later starts are skipped and left out of `candidates`, and `best_start` is the best of the starts evaluated. At least one start is always evaluated, and the final pool is built after the budget, outside it. If every start evaluated within the budget is infeasible, the earliest one's `InfeasibleAssignmentError` is raised, even though a skipped later start might have been feasible.

---

## Usage (as a library)

```python
from optimizer.adapters.pulp_solver import PuLPTeamAssignmentSolver
from optimizer.models import (
    AssignmentWeights,
    PersonInput,
    ProjectInput,
    ProjectPhase,
    Seniority,
    SkillLevel,
    SkillRequirement,
)

project = ProjectInput(
    id="proj",
    phases=[
        ProjectPhase(id="main", skill_requirements=[SkillRequirement(id="python", min_level=3, fte=1.4, max_people=2)])
    ],
)
people = [
    PersonInput(id="alice", seniority=Seniority.SENIOR, skills=[SkillLevel(id="python", level=5)]),
    PersonInput(id="bob", seniority=Seniority.JUNIOR, skills=[SkillLevel(id="python", level=3)], working_days_per_week=3),
]

solver = PuLPTeamAssignmentSolver()
result = solver.solve(
    project=project,
    people=people,
    weights=AssignmentWeights(performance=0.5, chemistry=0.2, growth=0.2, cost=0.1),
)
print(result.members)   # list[AssignedMember], each with skill_allocations
print(result.score)     # float
```

See [example/](example/) for runnable notebooks, including phased allocation with and without the handover weight.

---

## Tests

```bash
# From repo root
mise run test-optimizer

# Or manually
cd optimizer
uv run pytest tests/ -v
```

---

## Linting

```bash
# From repo root
mise run lint-backend        # covers both optimizer/src and backend/src

# Or manually
uv run ruff check optimizer/src
```
