from fastapi import APIRouter, Depends, HTTPException

from api.core.deps import require_org_member
from api.models.assignment import Assignment, AssignmentCreate
from api.repositories.assignment_repository import (
    AssignmentRepository,
    get_assignment_repo,
)
from api.repositories.person_repository import PersonRepository, get_person_repo
from api.repositories.project_repository import ProjectRepository, get_project_repo
from optimizer.grid import GRID_TOLERANCE

router = APIRouter()


def _overlaps(start_a, end_a, start_b, end_b) -> bool:
    return start_a <= end_b and start_b <= end_a


def _validate_fte(
    repo: AssignmentRepository,
    data: AssignmentCreate,
    organization_id: str,
    exclude_id: str | None = None,
):
    overlapping_ratio = sum(
        existing.ratio
        for existing in repo.list(organization_id)
        if existing.person_id == data.person_id
        and existing.id != exclude_id
        and _overlaps(existing.start, existing.end, data.start, data.end)
    )
    if overlapping_ratio + data.ratio > 1.0 + GRID_TOLERANCE:
        raise HTTPException(
            status_code=400,
            detail="Overlapping assignments for this person would exceed 1.0 FTE",
        )


def _validate_references(
    people: PersonRepository,
    projects: ProjectRepository,
    data: AssignmentCreate,
    organization_id: str,
) -> None:
    person = people.get(data.person_id, organization_id)
    if person is None:
        raise HTTPException(status_code=400, detail=f"Unknown person: {data.person_id}")
    project = projects.get(data.project_id, organization_id)
    if project is None:
        raise HTTPException(
            status_code=400, detail=f"Unknown project: {data.project_id}"
        )
    if all(phase.id != data.phase_id for phase in project.phases):
        raise HTTPException(
            status_code=400,
            detail=f"Project '{project.name}' has no phase '{data.phase_id}'",
        )
    matching = project.excluding_tags(person.tags)
    if matching:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{person.name} is excluded from '{project.name}' "
                f"by tag: {', '.join(matching)}"
            ),
        )


@router.get("/", response_model=list[Assignment])
def list_assignments(
    person_id: str | None = None,
    project_id: str | None = None,
    organization_id: str = Depends(require_org_member),
    repo: AssignmentRepository = Depends(get_assignment_repo),
):
    assignments = repo.list(organization_id)
    if person_id is not None:
        assignments = [a for a in assignments if a.person_id == person_id]
    if project_id is not None:
        assignments = [a for a in assignments if a.project_id == project_id]
    return assignments


@router.get("/{assignment_id}", response_model=Assignment)
def get_assignment(
    assignment_id: str,
    organization_id: str = Depends(require_org_member),
    repo: AssignmentRepository = Depends(get_assignment_repo),
):
    assignment = repo.get(assignment_id, organization_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")
    return assignment


@router.post("/", response_model=Assignment, status_code=201)
def create_assignment(
    data: AssignmentCreate,
    organization_id: str = Depends(require_org_member),
    repo: AssignmentRepository = Depends(get_assignment_repo),
    people: PersonRepository = Depends(get_person_repo),
    projects: ProjectRepository = Depends(get_project_repo),
):
    repo.lock(organization_id)
    _validate_references(people, projects, data, organization_id)
    _validate_fte(repo, data, organization_id)
    return repo.create(data.model_dump(), organization_id)


@router.put("/{assignment_id}", response_model=Assignment)
def update_assignment(
    assignment_id: str,
    data: AssignmentCreate,
    organization_id: str = Depends(require_org_member),
    repo: AssignmentRepository = Depends(get_assignment_repo),
    people: PersonRepository = Depends(get_person_repo),
    projects: ProjectRepository = Depends(get_project_repo),
):
    repo.lock(organization_id)
    _validate_references(people, projects, data, organization_id)
    _validate_fte(repo, data, organization_id, exclude_id=assignment_id)
    assignment = repo.update(assignment_id, data.model_dump(), organization_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")
    return assignment


@router.delete("/{assignment_id}", status_code=204)
def delete_assignment(
    assignment_id: str,
    organization_id: str = Depends(require_org_member),
    repo: AssignmentRepository = Depends(get_assignment_repo),
):
    if not repo.delete(assignment_id, organization_id):
        raise HTTPException(status_code=404, detail="Assignment not found")
