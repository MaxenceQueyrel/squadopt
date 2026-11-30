from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError

from api.core.deps import require_org_member
from api.models.skill import Skill, SkillCreate
from api.repositories.catalog_repository import CatalogRepository, get_skill_repo
from api.repositories.person_repository import PersonRepository, get_person_repo
from api.repositories.project_repository import ProjectRepository, get_project_repo

router = APIRouter()


def require_known_skills(
    repo: CatalogRepository[Skill], skills: list[str], organization_id: str
) -> None:
    """Rejects skill references that are not in the organization's skills catalog.

    Args:
        repo: The skills catalog repository of the request.
        skills: The referenced skill ids.
        organization_id: The active organization.

    Raises:
        HTTPException: 400 naming every unknown skill.
    """
    known = {skill.id for skill in repo.list(organization_id)}
    unknown = [skill for skill in skills if skill not in known]
    if unknown:
        raise HTTPException(
            status_code=400, detail=f"Unknown skills: {', '.join(unknown)}"
        )


@router.get("/", response_model=list[Skill])
def list_skills(
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Skill] = Depends(get_skill_repo),
):
    return repo.list(organization_id)


@router.get("/{skill_id}", response_model=Skill)
def get_skill(
    skill_id: str,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Skill] = Depends(get_skill_repo),
):
    skill = repo.get(skill_id, organization_id)
    if not skill:
        raise HTTPException(status_code=404, detail="Skill not found")
    return skill


@router.post("/", response_model=Skill, status_code=201)
def create_skill(
    data: SkillCreate,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Skill] = Depends(get_skill_repo),
):
    if not data.id.strip():
        raise HTTPException(status_code=400, detail="Skill id is required")
    try:
        return repo.create(data.model_dump(), organization_id)
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Skill already exists") from None


@router.put("/{skill_id}", response_model=Skill)
def update_skill(
    skill_id: str,
    data: SkillCreate,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Skill] = Depends(get_skill_repo),
):
    skill = repo.update(skill_id, data.model_dump(), organization_id)
    if not skill:
        raise HTTPException(status_code=404, detail="Skill not found")
    return skill


@router.delete("/{skill_id}", status_code=204)
def delete_skill(
    skill_id: str,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Skill] = Depends(get_skill_repo),
    people: PersonRepository = Depends(get_person_repo),
    projects: ProjectRepository = Depends(get_project_repo),
):
    """Deletes a skill that no person has and no project phase requires.

    Raises:
        HTTPException: 404 if the skill is not found; 409 naming the people and
            project phases that use it.
    """
    if not repo.get(skill_id, organization_id):
        raise HTTPException(status_code=404, detail="Skill not found")
    holders = [
        person.name
        for person in people.list(organization_id)
        if any(skill.id == skill_id for skill in person.skills)
    ]
    phases = [
        f"{project.name} / {phase.id}"
        for project in projects.list(organization_id)
        for phase in project.phases
        if any(requirement.id == skill_id for requirement in phase.skill_requirements)
    ]
    if holders or phases:
        uses = []
        if holders:
            uses.append(f"people: {', '.join(holders)}")
        if phases:
            uses.append(f"project phases: {', '.join(phases)}")
        raise HTTPException(
            status_code=409,
            detail=f"Skill '{skill_id}' is in use by {'; '.join(uses)}",
        )
    # A person or phase may have taken the skill since the check above.
    try:
        repo.delete(skill_id, organization_id)
    except IntegrityError:
        raise HTTPException(
            status_code=409, detail=f"Skill '{skill_id}' is in use"
        ) from None
