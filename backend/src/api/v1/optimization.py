from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException

from api.core.config import get_configs
from api.core.deps import require_org_member, require_permission
from api.models.project import Project
from api.models.team import (
    BatchOptimizationRequest,
    BatchOptimizationResponse,
    InfeasibilityDetail,
    OptimizationRequest,
    OptimizationResponse,
    StartCandidateProposal,
    TeamProposal,
)
from api.repositories.assignment_repository import (
    AssignmentRepository,
    get_assignment_repo,
)
from api.repositories.person_repository import PersonRepository, get_person_repo
from api.repositories.project_repository import ProjectRepository, get_project_repo
from api.repositories.team_repository import TeamRepository, get_team_repo
from optimizer.adapters.pulp_solver import PuLPTeamAssignmentSolver
from optimizer.domain.solver import (
    AssignmentSolverPort,
    InfeasibleAssignmentError,
    SolverError,
)
from optimizer.models import (
    AssignmentResult,
    AvailabilityWindow,
    PortfolioProject,
    ProjectInput,
    StartCandidate,
)

router = APIRouter()
settings = get_configs()
solver: AssignmentSolverPort = PuLPTeamAssignmentSolver(
    time_limit_seconds=settings.solver_time_limit_seconds,
    start_scan_budget_seconds=settings.solver_start_scan_budget_seconds,
)


def _proposal(result: AssignmentResult) -> TeamProposal:
    return TeamProposal(
        members=result.members,
        optimization_score=result.score,
        optimization_max_score=result.max_score,
        coverage=result.coverage,
        fully_covered=result.fully_covered,
        start_date=result.start_date,
    )


@router.post(
    "/solve",
    response_model=OptimizationResponse,
    dependencies=[Depends(require_permission("optimization:run"))],
)
def solve_assignment(
    request: OptimizationRequest,
    organization_id: str = Depends(require_org_member),
    projects_repo: ProjectRepository = Depends(get_project_repo),
    people_repo: PersonRepository = Depends(get_person_repo),
    teams_repo: TeamRepository = Depends(get_team_repo),
    assignments_repo: AssignmentRepository = Depends(get_assignment_repo),
):
    project = projects_repo.get(request.project_id, organization_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.completed_at is not None:
        raise HTTPException(
            status_code=422,
            detail=f"Project '{project.name}' is completed and cannot be optimized",
        )

    people = people_repo.list(organization_id)

    # The solved project's own assignments are left out so re-optimizing a staffed
    # project doesn't treat its current members as busy and never re-propose them.
    committed: dict[str, list[AvailabilityWindow]] = {}
    for a in assignments_repo.list(organization_id):
        if a.project_id == project.id:
            continue
        committed.setdefault(a.person_id, []).append(
            AvailabilityWindow(start=a.start, end=a.end, ratio=a.ratio)
        )

    project_input = ProjectInput(
        id=project.id,
        phases=project.phases,
        excluded_person_ids=[p.id for p in people if project.excluding_tags(p.tags)],
    )

    people_inputs = [p.to_person_input(committed.get(p.id, [])) for p in people]

    start_candidates: list[StartCandidate] = []
    try:
        if project.start_window is None:
            pool = solver.solve_pool(
                project_input,
                people_inputs,
                request.weights,
                n_alternatives=request.n_alternatives,
                min_difference=request.min_difference,
            )
        else:
            scan = solver.solve_pool_over_starts(
                project_input,
                people_inputs,
                request.weights,
                project.start_window,
                n_alternatives=request.n_alternatives,
                min_difference=request.min_difference,
            )
            pool = scan.pool
            start_candidates = scan.candidates
    except InfeasibleAssignmentError as exc:
        raise HTTPException(
            status_code=409,
            detail=InfeasibilityDetail(
                message=str(exc), project_id=exc.project_id, conflicts=exc.conflicts
            ).model_dump(mode="json"),
        ) from exc
    except SolverError as exc:
        raise HTTPException(
            status_code=503, detail=f"The optimizer could not produce a team: {exc}"
        ) from exc
    best, alternatives = pool[0], pool[1:]

    saved = teams_repo.create(
        {
            "project_id": best.project_id,
            "members": [m.model_dump() for m in best.members],
            "is_optimized": True,
            "optimization_score": best.score,
            "optimization_max_score": best.max_score,
            "coverage": [c.model_dump() for c in best.coverage],
            "fully_covered": best.fully_covered,
            "created_at": datetime.now(UTC),
            "start_date": best.start_date,
        },
        organization_id,
    )
    return OptimizationResponse(
        best=saved,
        alternatives=[_proposal(alternative) for alternative in alternatives],
        start_candidates=[
            StartCandidateProposal(
                start=candidate.start,
                feasible=candidate.feasible,
                score=candidate.score,
                max_score=candidate.max_score,
                fully_covered=candidate.fully_covered,
                team=_proposal(candidate.team) if candidate.team else None,
            )
            for candidate in start_candidates
        ],
    )


@router.post(
    "/solve-batch",
    response_model=BatchOptimizationResponse,
    dependencies=[Depends(require_permission("optimization:run"))],
)
def solve_batch(
    request: BatchOptimizationRequest,
    organization_id: str = Depends(require_org_member),
    projects_repo: ProjectRepository = Depends(get_project_repo),
    people_repo: PersonRepository = Depends(get_person_repo),
    teams_repo: TeamRepository = Depends(get_team_repo),
    assignments_repo: AssignmentRepository = Depends(get_assignment_repo),
):
    """Finds the best teams for several projects jointly and saves one per project.

    The selected projects' own assignments are freed and re-optimized; every
    other project's assignments count as committed load. Projects with a
    `start_window` are solved at their planned dates and reported in
    `ignored_start_window_project_ids`.

    Args:
        request: The projects to staff and the weights.
        organization_id: The active organization.
        projects_repo: The projects.
        people_repo: The people.
        teams_repo: The saved teams.
        assignments_repo: The assignments.

    Returns:
        The saved teams, one per project in request order, and the projects
        whose start window was ignored.

    Raises:
        HTTPException: 404 if a project is not found; 422 if a project is
            completed; 503 if the solver fails or finds no solution in time.
    """
    projects: list[Project] = []
    for project_id in request.project_ids:
        project = projects_repo.get(project_id, organization_id)
        if not project:
            raise HTTPException(
                status_code=404, detail=f"Project '{project_id}' not found"
            )
        if project.completed_at is not None:
            raise HTTPException(
                status_code=422,
                detail=f"Project '{project.name}' is completed and cannot be optimized",
            )
        projects.append(project)

    selected_ids = set(request.project_ids)
    committed: dict[str, list[AvailabilityWindow]] = {}
    for a in assignments_repo.list(organization_id):
        if a.project_id in selected_ids:
            continue
        committed.setdefault(a.person_id, []).append(
            AvailabilityWindow(start=a.start, end=a.end, ratio=a.ratio)
        )

    people = people_repo.list(organization_id)
    portfolio = [
        PortfolioProject(
            id=project.id,
            phases=project.phases,
            priority=project.priority,
            excluded_person_ids=[
                p.id for p in people if project.excluding_tags(p.tags)
            ],
        )
        for project in projects
    ]
    people_inputs = [p.to_person_input(committed.get(p.id, [])) for p in people]

    try:
        result = solver.solve_portfolio(portfolio, people_inputs, request.weights)
    except SolverError as exc:
        raise HTTPException(
            status_code=503, detail=f"The optimizer could not produce a team: {exc}"
        ) from exc

    created_at = datetime.now(UTC)
    teams = [
        teams_repo.create(
            {
                "project_id": team.project_id,
                "members": [m.model_dump() for m in team.members],
                "is_optimized": True,
                "optimization_score": team.score,
                "optimization_max_score": team.max_score,
                "coverage": [c.model_dump() for c in team.coverage],
                "fully_covered": team.fully_covered,
                "created_at": created_at,
                "start_date": None,
            },
            organization_id,
        )
        for team in result.results
    ]
    return BatchOptimizationResponse(
        teams=teams,
        ignored_start_window_project_ids=[
            project.id for project in projects if project.start_window is not None
        ],
    )
