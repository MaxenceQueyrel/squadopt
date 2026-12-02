from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException

from api.core.deps import require_org_member
from api.models.assignment import Assignment, AssignmentBase, AssignmentCreate
from api.models.project import Project
from api.models.team import ApplyBatchRequest, Team, TeamCreate
from api.repositories.assignment_repository import (
    AssignmentRepository,
    get_assignment_repo,
)
from api.repositories.person_repository import PersonRepository, get_person_repo
from api.repositories.project_repository import ProjectRepository, get_project_repo
from api.repositories.team_repository import TeamRepository, get_team_repo
from optimizer.grid import GRID_TOLERANCE
from optimizer.models import ProjectInput
from optimizer.schedule import schedule_anchor, shift_project

router = APIRouter()


@router.get("/", response_model=list[Team])
def list_teams(
    organization_id: str = Depends(require_org_member),
    repo: TeamRepository = Depends(get_team_repo),
):
    return repo.list(organization_id)


@router.get("/{team_id}", response_model=Team)
def get_team(
    team_id: str,
    organization_id: str = Depends(require_org_member),
    repo: TeamRepository = Depends(get_team_repo),
):
    team = repo.get(team_id, organization_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    return team


@router.post("/", response_model=Team, status_code=201)
def create_team(
    data: TeamCreate,
    organization_id: str = Depends(require_org_member),
    repo: TeamRepository = Depends(get_team_repo),
    projects: ProjectRepository = Depends(get_project_repo),
    people: PersonRepository = Depends(get_person_repo),
):
    if not projects.get(data.project_id, organization_id):
        raise HTTPException(
            status_code=400, detail=f"Unknown project: {data.project_id}"
        )
    people_ids = people.ids(organization_id)
    unknown = [
        person_id
        for person_id in dict.fromkeys(member.person_id for member in data.members)
        if person_id not in people_ids
    ]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown people in members: {', '.join(unknown)}",
        )
    return repo.create(
        {**data.model_dump(), "is_optimized": True, "created_at": datetime.now(UTC)},
        organization_id,
    )


def _schedule(project: Project) -> ProjectInput:
    return ProjectInput(id=project.id, phases=project.phases)


def _start_offset(project: Project, start: date) -> timedelta:
    anchor = schedule_anchor(_schedule(project))
    # A project without dates has nothing to shift; resolving its assignments
    # rejects the team afterwards.
    if anchor is None:
        return timedelta(0)
    return start - anchor


def _shift_schedule(project: Project, offset: timedelta) -> Project:
    shifted = shift_project(_schedule(project), offset)
    return project.model_copy(update={"phases": shifted.phases})


def _resolve_assignments(team: Team, project: Project) -> list[AssignmentCreate]:
    phases_by_id = {phase.id: phase for phase in project.phases}
    resolved: list[AssignmentCreate] = []
    for member in team.members:
        phase = phases_by_id.get(member.phase_id)
        if phase is None or phase.date_range is None:
            raise HTTPException(
                status_code=400,
                detail=f"Phase '{member.phase_id}' has no date range",
            )
        resolved.append(
            AssignmentCreate(
                person_id=member.person_id,
                project_id=project.id,
                ratio=member.fte_allocation,
                start=phase.date_range.start,
                end=phase.date_range.end,
                phase_id=phase.id,
            )
        )
    return resolved


def _reject_unknown_or_excluded_members(
    people: PersonRepository, team: Team, project: Project, organization_id: str
) -> None:
    people_by_id = {person.id: person for person in people.list(organization_id)}
    # Deleting a person deletes the saved teams that include them, but teams
    # imported from the JSON files can still name people deleted before.
    unknown = [
        person_id
        for person_id in dict.fromkeys(member.person_id for member in team.members)
        if person_id not in people_by_id
    ]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown people in members: {', '.join(unknown)}",
        )
    excluded: list[str] = []
    for person_id in dict.fromkeys(member.person_id for member in team.members):
        person = people_by_id[person_id]
        matching = project.excluding_tags(person.tags)
        if matching:
            excluded.append(f"{person.name} ({', '.join(matching)})")
    if excluded:
        raise HTTPException(
            status_code=400,
            detail=f"Excluded from '{project.name}' by tag: " + ", ".join(excluded),
        )


def _over_allocated_person_ids(
    candidates: list[AssignmentBase], kept: list[Assignment]
) -> list[str]:
    over_allocated: list[str] = []
    for person_id in dict.fromkeys(candidate.person_id for candidate in candidates):
        own_candidates = [c for c in candidates if c.person_id == person_id]
        own = [*own_candidates, *(k for k in kept if k.person_id == person_id)]
        # The load is checked per period, as the optimizer does: the set of active
        # assignments only changes on a boundary, so checking each boundary day
        # covers every day. Two assignments that both overlap a third one but not
        # each other are never summed together.
        boundaries = {a.start for a in own} | {a.end + timedelta(days=1) for a in own}
        for day in sorted(boundaries):
            if not any(c.start <= day <= c.end for c in own_candidates):
                continue
            load = sum(a.ratio for a in own if a.start <= day <= a.end)
            if load > 1.0 + GRID_TOLERANCE:
                over_allocated.append(person_id)
                break
    return over_allocated


@router.post("/{team_id}/apply", response_model=list[Assignment], status_code=201)
def apply_team(
    team_id: str,
    organization_id: str = Depends(require_org_member),
    repo: TeamRepository = Depends(get_team_repo),
    projects: ProjectRepository = Depends(get_project_repo),
    people: PersonRepository = Depends(get_person_repo),
    assignments: AssignmentRepository = Depends(get_assignment_repo),
):
    """Commits a team proposal as the project's assignments for the phases it covers.

    A team covers the phases its members are on and every phase listed in its
    `coverage`, and the project's existing assignments for those phases are
    replaced. A solved team lists every phase of the project in its coverage, so
    applying it replaces all of the project's assignments, including those of a
    phase it leaves empty; a hand-made team without coverage replaces only the
    phases its members are on. A team found at a shifted start
    (`team.start_date`) first moves the project's whole schedule so it starts on
    that date, and the project's other assignments move with it;
    `start_window` is kept. Nothing is written, neither
    assignments nor project dates, if any date cannot be resolved or any
    person would exceed 1.0 FTE, or if a member carries a tag the project
    excludes. The project and every assignment change are written in the
    request's transaction, under the organization's assignment lock.

    Args:
        team_id: The team to apply.
        organization_id: The active organization.
        repo: The saved teams.
        projects: The projects.
        people: The people.
        assignments: The assignments.

    Returns:
        The created assignments.

    Raises:
        HTTPException: 404 if the team or its project is not found; 400 if a
            member no longer exists or is excluded from the project, a phase
            lacks dates, or a person would be over-allocated.
    """
    # Taken before anything is read: the session would keep serving rows it read
    # before a concurrent apply committed.
    assignments.lock(organization_id)
    team = repo.get(team_id, organization_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    project = projects.get(team.project_id, organization_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    _reject_unknown_or_excluded_members(people, team, project, organization_id)

    offset = timedelta(0)
    if team.start_date is not None:
        offset = _start_offset(project, team.start_date)
    scheduled = _shift_schedule(project, offset) if offset else project

    new_assignments = _resolve_assignments(team, scheduled)

    # /solve treated all of the project's assignments as free, so keeping those of a
    # phase the team leaves empty could over-allocate a person the solve moved.
    covered_phase_ids = {member.phase_id for member in team.members} | {
        coverage.phase_id for coverage in team.coverage
    }
    replaced: list[Assignment] = []
    moved: list[Assignment] = []
    kept: list[Assignment] = []
    for existing in assignments.list(organization_id):
        if existing.project_id != project.id:
            kept.append(existing)
        elif existing.phase_id in covered_phase_ids:
            replaced.append(existing)
        elif offset:
            moved.append(
                existing.model_copy(
                    update={
                        "start": existing.start + offset,
                        "end": existing.end + offset,
                    }
                )
            )
        else:
            kept.append(existing)

    over_allocated = _over_allocated_person_ids([*new_assignments, *moved], kept)
    if over_allocated:
        raise HTTPException(
            status_code=400,
            detail=(
                "Applying this team would exceed 1.0 FTE for: "
                + ", ".join(over_allocated)
            ),
        )

    if offset:
        projects.update(
            project.id,
            scheduled.model_dump(exclude={"id", "organization_id"}),
            organization_id,
        )
    for assignment in moved:
        assignments.update(
            assignment.id,
            assignment.model_dump(exclude={"id", "organization_id"}),
            organization_id,
        )
    for existing in replaced:
        assignments.delete(existing.id, organization_id)
    return [
        assignments.create(assignment.model_dump(), organization_id)
        for assignment in new_assignments
    ]


@router.post("/apply-batch", response_model=list[Assignment], status_code=201)
def apply_teams(
    request: ApplyBatchRequest,
    organization_id: str = Depends(require_org_member),
    repo: TeamRepository = Depends(get_team_repo),
    projects: ProjectRepository = Depends(get_project_repo),
    people: PersonRepository = Depends(get_person_repo),
    assignments: AssignmentRepository = Depends(get_assignment_repo),
):
    """Commits several teams, each of a different project, all at once or not at all.

    Each team replaces all of its project's assignments, not only the phases it
    covers as `apply_team` does: solve-batch freed every assignment of the
    selected projects, so keeping any of them could over-allocate a person the
    solve moved elsewhere. The FTE check runs over every new assignment
    together, against the assignments that are kept, under the organization's
    assignment lock. Every write is in the request's transaction, so nothing is
    written if any team fails.

    Args:
        request: The teams to apply.
        organization_id: The active organization.
        repo: The saved teams.
        projects: The projects.
        people: The people.
        assignments: The assignments.

    Returns:
        The created assignments, team by team in request order.

    Raises:
        HTTPException: 404 if a team or its project is not found; 400 if two
            teams belong to the same project, a team has a shifted start, a
            member no longer exists or is excluded from their team's project, a phase lacks
            dates, or a person would be over-allocated.
    """
    assignments.lock(organization_id)
    teams_and_projects: list[tuple[Team, Project]] = []
    for team_id in request.team_ids:
        team = repo.get(team_id, organization_id)
        if not team:
            raise HTTPException(status_code=404, detail=f"Team '{team_id}' not found")
        project = projects.get(team.project_id, organization_id)
        if not project:
            raise HTTPException(
                status_code=404, detail=f"Project of team '{team_id}' not found"
            )
        teams_and_projects.append((team, project))

    project_ids = [project.id for _, project in teams_and_projects]
    if len(set(project_ids)) != len(project_ids):
        raise HTTPException(
            status_code=400, detail="Each team must belong to a different project"
        )
    for team, _ in teams_and_projects:
        if team.start_date is not None:
            raise HTTPException(
                status_code=400,
                detail=f"Team '{team.id}' has a shifted start; apply it on its own",
            )

    for team, project in teams_and_projects:
        _reject_unknown_or_excluded_members(people, team, project, organization_id)

    new_assignments: list[AssignmentBase] = []
    for team, project in teams_and_projects:
        new_assignments.extend(_resolve_assignments(team, project))

    covered = set(project_ids)
    replaced: list[Assignment] = []
    kept: list[Assignment] = []
    for existing in assignments.list(organization_id):
        if existing.project_id in covered:
            replaced.append(existing)
        else:
            kept.append(existing)

    over_allocated = _over_allocated_person_ids(new_assignments, kept)
    if over_allocated:
        raise HTTPException(
            status_code=400,
            detail=(
                "Applying these teams would exceed 1.0 FTE for: "
                + ", ".join(over_allocated)
            ),
        )

    for existing in replaced:
        assignments.delete(existing.id, organization_id)
    return [
        assignments.create(assignment.model_dump(), organization_id)
        for assignment in new_assignments
    ]


@router.delete("/{team_id}", status_code=204)
def delete_team(
    team_id: str,
    organization_id: str = Depends(require_org_member),
    repo: TeamRepository = Depends(get_team_repo),
):
    if not repo.delete(team_id, organization_id):
        raise HTTPException(status_code=404, detail="Team not found")
