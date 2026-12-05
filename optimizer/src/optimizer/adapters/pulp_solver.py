import time
from datetime import timedelta

import pulp

from optimizer.models import (
    ProjectInput,
    PersonInput,
    AssignmentWeights,
    AssignedMember,
    AssignmentResult,
    InfeasibilityReason,
    PhaseConflict,
    DateRange,
    ProjectPhase,
    SkillAllocation,
    StartCandidate,
    StartDateScan,
    PortfolioProject,
    PortfolioResult,
    ProjectPriority,
)
from optimizer.objectives import compute_skill_scores
from optimizer.constraints import feasible_people
from optimizer.availability import flat_availability, lowest_availability, vacation_share
from optimizer.coverage import compute_coverage
from optimizer.domain.solver import AssignmentSolverPort, InfeasibleAssignmentError, SolverError
from optimizer.grid import ALLOCATION_STEP, STEPS_PER_FTE, floor_to_steps
from optimizer.schedule import schedule_anchor, shift_project

MAX_AFFINITY = 5.0  # matches the documented bound on PersonInput.affinities
# Every other objective term is headcount-neutral, so equal-quality teams tie; this
# cost per selected person and per (person, skill) share breaks the tie towards fewer,
# fuller allocations. Kept well below any meaningful score difference so it never
# overrides quality.
HEADCOUNT_PENALTY = 1e-3
START_STEP = timedelta(weeks=1)
# Default per CBC call. On a timeout CBC returns the best solution found so far, if any.
SOLVER_TIME_LIMIT_SECONDS = 10
# On objectives up to about 100 this leaves less than HEADCOUNT_PENALTY on the table,
# so stopping within the gap never trades away the headcount tie-break.
SOLVER_GAP_REL = 1e-5
# Default bound on the start scan as a whole: once spent, the starts left are skipped and
# the best start among those evaluated wins. The final pool at that start is not counted.
START_SCAN_BUDGET_SECONDS = 60

# days[person_id][skill_id]: allocation steps (days per week) a candidate gives to a
# required skill. Only skills the person qualifies for have an entry.
type DayVars = dict[str, dict[str, pulp.LpVariable]]
# (phase, candidates, x, days) for one phase; a project is a list of them, in phase order.
type Phase = tuple[ProjectPhase, list[PersonInput], dict[str, pulp.LpVariable], DayVars]
# (person_id, scope indices, cap): the person's day-steps over those scopes, all active
# during one period, must not exceed cap. Scope indices refer to a list of scopes'
# DayVars, which is how one coupling applies to the main and the capacity models alike.
type Coupling = tuple[str, list[int], int]


class PuLPTeamAssignmentSolver(AssignmentSolverPort):
    """Solves the team assignment problem as a MILP (PuLP / CBC).

    Args:
        time_limit_seconds: Time limit for each CBC call.
        start_scan_budget_seconds: Time budget for the start-date scan of
            ``solve_pool_over_starts`` as a whole, excluding the final pool.
    """

    def __init__(
        self,
        time_limit_seconds: float = SOLVER_TIME_LIMIT_SECONDS,
        start_scan_budget_seconds: float = START_SCAN_BUDGET_SECONDS,
    ) -> None:
        self.time_limit_seconds = time_limit_seconds
        self.start_scan_budget_seconds = start_scan_budget_seconds

    def solve(
        self,
        project: ProjectInput,
        people: list[PersonInput],
        weights: AssignmentWeights,
    ) -> AssignmentResult:
        return self.solve_pool(project, people, weights, n_alternatives=0)[0]

    def solve_pool(
        self,
        project: ProjectInput,
        people: list[PersonInput],
        weights: AssignmentWeights,
        n_alternatives: int = 2,
        min_difference: int = 2,
    ) -> list[AssignmentResult]:
        # Phases are always modelled jointly: with handover == 0 and no overlapping
        # phases the objective is separable, so the optimum matches solving each phase
        # alone, and the no-good cut can then span every phase so alternatives are ranked
        # by total project score.
        model = pulp.LpProblem("team_assignment", pulp.LpMaximize)
        phases, need_per_phase, objective_terms, headcount = self._build_project(model, "", project, people, weights)
        if not headcount:
            return [self._result(project.id, phases, [], score=0.0, max_score=0.0)]

        # Overlapping phases share each person's availability, so together they may staff
        # less than the sum of their own needs. The project then staffs the most they can
        # together, and the objective decides which phase gets a contested person.
        couplings = self._couplings(phases)
        self._add_couplings(model, [days for _, _, _, days in phases], couplings)
        need = self._joint_staffable_steps(phases, couplings) if couplings else sum(need_per_phase)
        model += (
            pulp.lpSum(d for _, _, _, days in phases for person_days in days.values() for d in person_days.values())
            == need
        )

        quality = pulp.lpSum(objective_terms)
        model += quality - HEADCOUNT_PENALTY * pulp.lpSum(headcount)

        max_score = self._max_project_score(need_per_phase, weights)

        pool = []
        while True:
            try:
                solved = self._solve(model)
            except SolverError:
                if not pool:
                    raise
                break  # an alternative the solver can't find in time is dropped, not the optimum
            if not solved:
                if not pool:
                    raise InfeasibleAssignmentError(project.id, self._diagnose(phases, need_per_phase, weights))
                break  # the cuts exclude every remaining team

            selected = [
                (phase.id, p.id, x[p.id], days[p.id])
                for phase, candidates, x, days in phases
                for p in candidates
                if x[p.id].value() > 0.5
            ]
            members = [
                self._member(phase_id, person_id, person_days) for phase_id, person_id, _, person_days in selected
            ]
            pool.append(
                self._result(project.id, phases, members, score=round(pulp.value(quality), 6), max_score=max_score)
            )
            # An empty team (no candidate qualifies for any skill) makes the cut 0 <= 0,
            # so every further solve would return the same empty team.
            if len(pool) > n_alternatives or not selected:
                break

            # No-good cut: at least min_difference of this team's (phase, person)
            # picks must be dropped. Clamped so tiny teams don't make it trivially infeasible.
            # It acts on x, so alternatives differ in people, not merely in allocations.
            selected_vars = [x_var for _, _, x_var, _ in selected]
            model += pulp.lpSum(selected_vars) <= len(selected_vars) - min(min_difference, len(selected_vars))

        return pool

    def solve_pool_over_starts(
        self,
        project: ProjectInput,
        people: list[PersonInput],
        weights: AssignmentWeights,
        start_window: DateRange,
        n_alternatives: int = 2,
        min_difference: int = 2,
    ) -> StartDateScan:
        anchor = schedule_anchor(project)
        if anchor is None:
            raise ValueError(f"Project '{project.id}' has no date range to shift within a start window.")

        candidates = []
        optima = []
        errors = []
        scan_began = time.monotonic()
        start = start_window.start
        while start <= start_window.end:
            # Only the optimum is needed to rank a start; the pool is built once, at the winner.
            try:
                optimum = self.solve(shift_project(project, start - anchor), people, weights)
            except InfeasibleAssignmentError as exc:
                errors.append(exc)
                candidates.append(StartCandidate(start=start, feasible=False))
            else:
                optima.append((start, optimum))
                candidates.append(
                    StartCandidate(
                        start=start,
                        feasible=True,
                        score=optimum.score,
                        max_score=optimum.max_score,
                        fully_covered=optimum.fully_covered,
                        team=optimum.model_copy(update={"start_date": start}),
                    )
                )
            start += START_STEP
            if time.monotonic() - scan_began >= self.start_scan_budget_seconds:
                break

        if not optima:
            raise errors[0]
        best_start, _ = min(optima, key=lambda pair: (not pair[1].fully_covered, -pair[1].score, pair[0]))

        pool = self.solve_pool(
            shift_project(project, best_start - anchor),
            people,
            weights,
            n_alternatives=n_alternatives,
            min_difference=min_difference,
        )
        return StartDateScan(
            best_start=best_start,
            pool=[result.model_copy(update={"start_date": best_start}) for result in pool],
            candidates=candidates,
        )

    def solve_portfolio(
        self,
        projects: list[PortfolioProject],
        people: list[PersonInput],
        weights: AssignmentWeights,
    ) -> PortfolioResult:
        # Phases may be staffed below their need here, so projects competing for the
        # same people trade staffing instead of making the whole model infeasible.
        model = pulp.LpProblem("portfolio_assignment", pulp.LpMaximize)
        built = [self._build_project(model, f"{i}_", project, people, weights) for i, project in enumerate(projects)]
        if not any(headcount for _, _, _, headcount in built):
            return PortfolioResult(
                results=[
                    self._result(project.id, phases, [], score=0.0, max_score=0.0)
                    for project, (phases, _, _, _) in zip(projects, built)
                ]
            )

        # Flat (project index, need, phase) over every project's phases.
        scopes = [
            (i, need, phase)
            for i, (phases, need_per_phase, _, _) in enumerate(built)
            for phase, need in zip(phases, need_per_phase)
        ]
        self._add_couplings(
            model, [days for _, _, (_, _, _, days) in scopes], self._couplings([phase for _, _, phase in scopes])
        )

        steps_by_tier = {tier: [] for tier in ProjectPriority}
        for i, _, (_, _, _, days) in scopes:
            steps_by_tier[projects[i].priority] += [d for person_days in days.values() for d in person_days.values()]
        tier_steps = [pulp.lpSum(steps) for tier, steps in reversed(steps_by_tier.items()) if steps]
        quality = [pulp.lpSum(terms) for _, _, terms, _ in built]
        all_headcount = [pick for _, _, _, headcount in built for pick in headcount]
        stages = [*tier_steps, pulp.lpSum(quality) - HEADCOUNT_PENALTY * pulp.lpSum(all_headcount)]

        # Lexicographic: each tier's staffed steps, critical first, are maximised and then
        # held as a floor, so no later stage can trade them away. Staffing nothing meets
        # every constraint of the first stage, and each floor is met by the previous
        # optimum, so every stage is feasible.
        for stage, objective in enumerate(stages):
            model.setObjective(objective)
            if not self._solve(model):
                raise SolverError(f"CBC reported stage {stage} of the always-feasible portfolio model as infeasible.")
            if stage < len(tier_steps):
                model += objective >= round(pulp.value(objective))

        results = []
        for project, (phases, need_per_phase, _, _), project_quality in zip(projects, built, quality):
            members = [
                self._member(phase.id, p.id, days[p.id])
                for phase, candidates, x, days in phases
                for p in candidates
                if x[p.id].value() > 0.5
            ]
            results.append(
                self._result(
                    project.id,
                    phases,
                    members,
                    score=round(pulp.value(project_quality), 6),
                    max_score=self._max_project_score(need_per_phase, weights),
                )
            )
        return PortfolioResult(results=results)

    def _solve(self, model: pulp.LpProblem) -> bool:
        # True when a solution is available, False when CBC proved the model infeasible.
        try:
            model.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=self.time_limit_seconds, gapRel=SOLVER_GAP_REL))
        except pulp.PulpSolverError as exc:
            raise SolverError(f"CBC failed on model '{model.name}': {exc}") from exc
        if model.status == pulp.LpStatusInfeasible:
            return False
        if model.sol_status not in (pulp.LpSolutionOptimal, pulp.LpSolutionIntegerFeasible):
            raise SolverError(
                f"CBC found no solution for model '{model.name}' within {self.time_limit_seconds}s "
                f"(status: {pulp.LpStatus[model.status]})."
            )
        return True

    def _build_project(
        self,
        model: pulp.LpProblem,
        prefix: str,
        project: ProjectInput,
        people: list[PersonInput],
        weights: AssignmentWeights,
    ) -> tuple[list[Phase], list[int], list, list]:
        # Returns the project's phases, their needs in allocation steps, its objective
        # terms (handover included) and its headcount tie-break variables. Each phase
        # staffs at most its need; callers add what links the phases.
        objective_terms = []
        headcount = []
        phases: list[Phase] = []
        need_per_phase = []
        excluded = set(project.excluded_person_ids)
        eligible = [p for p in people if p.id not in excluded]
        for k, phase in enumerate(project.phases):
            candidates = feasible_people(phase, eligible)
            if not candidates:
                phases.append((phase, [], {}, {}))
                need_per_phase.append(0)
                continue
            need = self._staffable_steps(phase, candidates)
            x, days, terms, picks = self._build_phase(model, f"{prefix}{k}", phase, candidates, weights, need)
            objective_terms += terms
            headcount += picks
            phases.append((phase, candidates, x, days))
            need_per_phase.append(need)

        # Reward the FTE retained between consecutive phases, min(a_curr, a_next) per
        # person. Counting retained people instead would reward splitting the need
        # across more of them; retained FTE is bounded by the smaller phase's need.
        if weights.handover > 0:
            for k in range(len(phases) - 1):
                days_curr = phases[k][3]
                days_next = phases[k + 1][3]
                for n, person in enumerate(people):
                    if person.id not in days_curr or person.id not in days_next:
                        continue
                    retained = pulp.LpVariable(f"h_{prefix}{k}_{n}", lowBound=0)
                    model += retained <= ALLOCATION_STEP * pulp.lpSum(days_curr[person.id].values())
                    model += retained <= ALLOCATION_STEP * pulp.lpSum(days_next[person.id].values())
                    objective_terms.append(weights.handover * retained)

        return phases, need_per_phase, objective_terms, headcount

    def _couplings(self, phases: list[Phase]) -> list[Coupling]:
        # Allocations are flat over a scope, so a person's load on a day is the sum of
        # their steps on every scope covering it. Each person's own scopes split the
        # timeline into periods at every boundary; a scope without dates is active in all
        # of them. The active scopes are fixed within a period, so their summed steps must
        # fit the period's lowest daily ratio, from commitments and windows day by day,
        # minus the largest vacation share among them: vacations are averaged over each
        # scope, never over the period. A period with a single active scope needs no
        # coupling, since that scope's own cap (its flat availability) is the lowest of
        # its periods' caps.
        scopes_by_person: dict[str, tuple[PersonInput, list[int]]] = {}
        for s, (_, candidates, _, days) in enumerate(phases):
            for person in candidates:
                if days[person.id]:
                    scopes_by_person.setdefault(person.id, (person, []))[1].append(s)

        couplings = []
        for person, own in scopes_by_person.values():
            if len(own) < 2:
                continue
            dated: dict[int, DateRange] = {}
            undated = []
            for s in own:
                date_range = phases[s][0].date_range
                if date_range is None:
                    undated.append(s)
                else:
                    dated[s] = date_range
            shares = {s: vacation_share(person, phases[s][0].date_range, person.assignments) for s in own}
            boundaries = sorted({day for r in dated.values() for day in (r.start, r.end + timedelta(days=1))})
            periods: list[DateRange | None] = [
                DateRange(start=start, end=end - timedelta(days=1)) for start, end in zip(boundaries, boundaries[1:])
            ]
            # The undated-only period stands for any time outside every dated scope.
            for period in [*periods, None]:
                active = sorted(
                    undated
                    + [
                        s
                        for s, r in dated.items()
                        if period is not None and r.start <= period.end and period.start <= r.end
                    ]
                )
                if len(active) < 2:
                    continue
                capacity = lowest_availability(person, period, person.assignments) - max(shares[s] for s in active)
                couplings.append((person.id, active, floor_to_steps(max(capacity, 0.0))))
        return couplings

    def _add_couplings(self, model: pulp.LpProblem, days_per_scope: list[DayVars], couplings: list[Coupling]) -> None:
        for person_id, active, cap in couplings:
            model += pulp.lpSum(d for s in active for d in days_per_scope[s][person_id].values()) <= cap

    def _member(self, phase_id: str, person_id: str, days: dict[str, pulp.LpVariable]) -> AssignedMember:
        steps = {skill_id: round(d.value()) for skill_id, d in days.items()}
        return AssignedMember(
            person_id=person_id,
            fte_allocation=sum(steps.values()) / STEPS_PER_FTE,
            skill_allocations=[
                SkillAllocation(skill_id=skill_id, fte=n / STEPS_PER_FTE) for skill_id, n in steps.items() if n > 0
            ],
            phase_id=phase_id,
        )

    def _result(
        self, project_id: str, phases: list[Phase], members: list[AssignedMember], score: float, max_score: float
    ) -> AssignmentResult:
        coverage = [
            compute_coverage(phase, candidates, [m for m in members if m.phase_id == phase.id])
            for phase, candidates, _, _ in phases
        ]
        return AssignmentResult(
            project_id=project_id,
            members=members,
            score=score,
            max_score=max_score,
            coverage=coverage,
            fully_covered=all(c.fte_met and all(s.met for s in c.skills) for c in coverage),
        )

    def _diagnose(
        self, phases: list[Phase], need_per_phase: list[int], weights: AssignmentWeights
    ) -> list[PhaseConflict]:
        # A safety net: the need is what the phase's own allocation constraints can staff,
        # so no phase is expected to be infeasible. Without couplings the phases share no
        # hard constraint (handover is only rewarded), so the joint model is infeasible
        # exactly when some phase is infeasible on its own. With couplings the project's
        # total is the optimum of a capacity model under the same constraints, so it is
        # reachable by construction and this is not reached.
        return [
            PhaseConflict(
                phase_id=phase.id,
                reason=InfeasibilityReason.FTE_NOT_REACHABLE,
                required_fte=round(sum(req.fte for req in phase.skill_requirements), 6),
                need_fte=need / STEPS_PER_FTE,
            )
            for (phase, candidates, _, _), need in zip(phases, need_per_phase)
            if candidates and not self._is_feasible(phase, candidates, weights, need)
        ]

    def _is_feasible(
        self, phase: ProjectPhase, candidates: list[PersonInput], weights: AssignmentWeights, need: int
    ) -> bool:
        model = pulp.LpProblem("feasibility", pulp.LpMaximize)
        _, days, terms, _ = self._build_phase(model, "0", phase, candidates, weights, need)
        model += pulp.lpSum(d for person_days in days.values() for d in person_days.values()) == need
        model += pulp.lpSum(terms)
        return self._solve(model)

    def _max_project_score(self, need_per_phase: list[int], weights: AssignmentWeights) -> float:
        need_fte = [need / STEPS_PER_FTE for need in need_per_phase]
        return round(
            sum(self._max_phase_score(need, weights) for need in need_fte)
            + weights.handover * sum(min(a, b) for a, b in zip(need_fte, need_fte[1:])),
            6,
        )

    def _max_phase_score(self, need: float, weights: AssignmentWeights) -> float:
        """Upper bound on a phase's objective: every per-share factor maxed at 1.0 over
        the whole need, plus all shared FTE (at most need / 2) at the maximum affinity.
        """
        per_share_max = weights.performance + weights.growth + weights.cost + weights.preference
        chemistry_max = weights.chemistry * MAX_AFFINITY * need / 2 if need > 1 else 0.0
        return need * per_share_max + chemistry_max

    def _add_allocations(
        self, model: pulp.LpProblem, prefix: str, phase: ProjectPhase, candidates: list[PersonInput]
    ) -> tuple[DayVars, DayVars]:
        # Returns the integer day counts and, under the same keys, the binaries telling
        # whether the person fills that skill at all, which max_people counts.
        levels = {p.id: {s.id: s.level for s in p.skills} for p in candidates}
        availability = {p.id: floor_to_steps(flat_availability(p, phase.date_range, p.assignments)) for p in candidates}
        days: DayVars = {p.id: {} for p in candidates}
        fills: DayVars = {p.id: {} for p in candidates}
        for j, req in enumerate(phase.skill_requirements):
            fte_steps = round(req.fte * STEPS_PER_FTE)
            skill_days = []
            skill_fills = []
            for i, person in enumerate(candidates):
                if levels[person.id].get(req.id, 0.0) < req.min_level:
                    continue
                cap = min(availability[person.id], fte_steps)
                d = pulp.LpVariable(f"d_{prefix}_{i}_{j}", lowBound=0, upBound=cap, cat="Integer")
                y = pulp.LpVariable(f"y_{prefix}_{i}_{j}", cat="Binary")
                model += d >= y
                model += d <= cap * y
                days[person.id][req.id] = d
                fills[person.id][req.id] = y
                skill_days.append(d)
                skill_fills.append(y)
            model += pulp.lpSum(skill_days) <= fte_steps
            model += pulp.lpSum(skill_fills) <= req.max_people
        for person_id, person_days in days.items():
            model += pulp.lpSum(person_days.values()) <= availability[person_id]
        return days, fills

    def _staffable_steps(self, phase: ProjectPhase, candidates: list[PersonInput]) -> int:
        # The need: each skill's FTE capped by what its qualified people can supply, solved
        # jointly since one person's availability may be claimed by several skills.
        model = pulp.LpProblem("capacity", pulp.LpMaximize)
        days, _ = self._add_allocations(model, "0", phase, candidates)
        all_days = [d for person_days in days.values() for d in person_days.values()]
        if not all_days:
            return 0
        model += pulp.lpSum(all_days)
        if not self._solve(model):
            raise SolverError("CBC reported the always-feasible capacity model as infeasible.")
        return round(sum(d.value() for d in all_days))

    def _joint_staffable_steps(self, phases: list[Phase], couplings: list[Coupling]) -> int:
        # The project's total need when its phases share people: the most steps they can
        # staff together under their own allocation constraints and the couplings.
        model = pulp.LpProblem("joint_capacity", pulp.LpMaximize)
        days_per_scope = [
            self._add_allocations(model, str(k), phase, candidates)[0] if candidates else {}
            for k, (phase, candidates, _, _) in enumerate(phases)
        ]
        self._add_couplings(model, days_per_scope, couplings)
        all_days = [d for days in days_per_scope for person_days in days.values() for d in person_days.values()]
        model += pulp.lpSum(all_days)
        if not self._solve(model):
            raise SolverError("CBC reported the always-feasible joint capacity model as infeasible.")
        return round(sum(d.value() for d in all_days))

    def _build_phase(
        self,
        model: pulp.LpProblem,
        prefix: str,
        phase: ProjectPhase,
        candidates: list[PersonInput],
        weights: AssignmentWeights,
        need: int,
    ) -> tuple[dict[str, pulp.LpVariable], DayVars, list, list]:
        """Adds one phase's selection variables, constraints, and per-phase objective terms to ``model``.

        Args:
            model: The MILP being assembled.
            prefix: Unique tag disambiguating this phase's variable names.
            phase: The phase whose requirements drive scores and skill needs.
            candidates: Feasible people for this phase.
            weights: Per-objective weights.
            need: Most allocation steps the phase may staff in total.

        Returns:
            The per-person selection variables, the per-(person, skill) day counts, the
            objective terms contributed by this phase, and the selection and skill-share
            binaries the headcount tie-break counts.
        """
        scores = compute_skill_scores(phase, candidates, weights)
        days, fills = self._add_allocations(model, prefix, phase, candidates)
        x = {p.id: pulp.LpVariable(f"x_{prefix}_{i}", cat="Binary") for i, p in enumerate(candidates)}
        # A person is selected exactly when they fill at least one skill.
        for person_id, person_fills in fills.items():
            model += x[person_id] <= pulp.lpSum(person_fills.values())
            for y in person_fills.values():
                model += y <= x[person_id]
        model += pulp.lpSum(d for person_days in days.values() for d in person_days.values()) <= need

        # Weighted by FTE so the score reflects the capacity delivered, not headcount.
        objective_terms = [
            scores[person_id, skill_id] * ALLOCATION_STEP * d
            for person_id, person_days in days.items()
            for skill_id, d in person_days.items()
        ]

        # Chemistry is pairwise, so it can't be folded into the per-share score.
        # Positive affinity rewards shared FTE w_ij, where each person's shared FTE
        # across all their pairs is capped by their own allocation: total chemistry is
        # then bounded by need / 2 and saturates at the smallest team, so adding people
        # never creates extra pairs to reward. A need of at most one FTE is ideally one
        # person with no pairs at all, so it earns no bonus; otherwise friends would be
        # rewarded for splitting it. Negative affinity is friction that doesn't shrink
        # with a part-time share, so it is penalised whenever both are selected.
        # Affinities can be one-way, so a pair uses the mean of both directions, a
        # missing entry counting as 0, which keeps the result independent of candidate
        # order and within MAX_AFFINITY.
        if weights.chemistry > 0:
            shared_fte = {p.id: [] for p in candidates}
            for i, p_i in enumerate(candidates):
                for j, p_j in enumerate(candidates[i + 1 :], start=i + 1):
                    affinity = (p_i.affinities.get(p_j.id, 0.0) + p_j.affinities.get(p_i.id, 0.0)) / 2
                    if affinity > 0 and need > STEPS_PER_FTE:
                        w = pulp.LpVariable(f"w_{prefix}_{i}_{j}", lowBound=0)
                        shared_fte[p_i.id].append(w)
                        shared_fte[p_j.id].append(w)
                        objective_terms.append(weights.chemistry * affinity * w)
                    elif affinity < 0:
                        z = pulp.LpVariable(f"z_{prefix}_{i}_{j}", lowBound=0)
                        model += z >= x[p_i.id] + x[p_j.id] - 1
                        objective_terms.append(weights.chemistry * affinity * z)
            for person_id, pair_vars in shared_fte.items():
                if pair_vars:
                    model += pulp.lpSum(pair_vars) <= ALLOCATION_STEP * pulp.lpSum(days[person_id].values())

        headcount = list(x.values()) + [y for person_fills in fills.values() for y in person_fills.values()]
        return x, days, objective_terms, headcount
