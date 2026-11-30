from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.core.deps import require_org_member
from api.core.projects_csv import (
    ProjectCsvRowError,
    decode_projects_csv,
    encode_projects_csv,
)
from api.models.project import Project, ProjectBase, ProjectCreate
from api.models.skill import Skill
from api.models.tag import Tag
from api.repositories.catalog_repository import (
    CatalogRepository,
    get_skill_repo,
    get_tag_repo,
)
from api.repositories.project_repository import ProjectRepository, get_project_repo
from api.v1.tags import require_known_tags

router = APIRouter()


def _add_required_skills(
    skills: CatalogRepository[Skill], project: ProjectBase, organization_id: str
) -> None:
    # Phase requirements were never limited to the skills catalog, and the phase
    # rows reference it, so a newly required skill joins the catalog.
    known = {skill.id for skill in skills.list(organization_id)}
    for phase in project.phases:
        for requirement in phase.skill_requirements:
            if requirement.id in known:
                continue
            skills.create(
                {"id": requirement.id, "description": requirement.description},
                organization_id,
            )
            known.add(requirement.id)


@router.get("/", response_model=list[Project])
def list_projects(
    organization_id: str = Depends(require_org_member),
    repo: ProjectRepository = Depends(get_project_repo),
):
    return repo.list(organization_id)


class ImportSummary(BaseModel):
    created: list[str]
    skipped: list[str]
    created_tags: list[str] = []


@router.post("/import", response_model=ImportSummary)
def import_projects(
    file: UploadFile,
    organization_id: str = Depends(require_org_member),
    repo: ProjectRepository = Depends(get_project_repo),
    skills: CatalogRepository[Skill] = Depends(get_skill_repo),
    tags: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    content = file.file.read().decode("utf-8")
    try:
        rows = decode_projects_csv(content)
    except ProjectCsvRowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Excluded tags missing from the catalog are created, as the people import
    # does, so an export from another organization imports as-is.
    existing_tag_ids = {tag.id for tag in tags.list(organization_id)}
    created_tags: list[str] = []
    created: list[str] = []
    skipped: list[str] = []
    for project_id, data in rows:
        for tag_id in data.excluded_tags:
            if tag_id and tag_id not in existing_tag_ids:
                tags.create({"id": tag_id, "description": ""}, organization_id)
                existing_tag_ids.add(tag_id)
                created_tags.append(tag_id)

        if project_id in created or repo.get(project_id, organization_id):
            skipped.append(project_id)
            continue
        require_known_tags(tags, data.excluded_tags, organization_id)
        _add_required_skills(skills, data, organization_id)
        created.append(
            repo.create({**data.model_dump(), "id": project_id}, organization_id).id
        )

    return ImportSummary(created=created, skipped=skipped, created_tags=created_tags)


@router.get("/export")
def export_projects(
    organization_id: str = Depends(require_org_member),
    repo: ProjectRepository = Depends(get_project_repo),
):
    csv_text = encode_projects_csv(repo.list(organization_id))
    return StreamingResponse(
        iter([csv_text]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=projects.csv"},
    )


@router.get("/{project_id}", response_model=Project)
def get_project(
    project_id: str,
    organization_id: str = Depends(require_org_member),
    repo: ProjectRepository = Depends(get_project_repo),
):
    project = repo.get(project_id, organization_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.post("/", response_model=Project, status_code=201)
def create_project(
    data: ProjectCreate,
    organization_id: str = Depends(require_org_member),
    repo: ProjectRepository = Depends(get_project_repo),
    skills: CatalogRepository[Skill] = Depends(get_skill_repo),
    tags: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    require_known_tags(tags, data.excluded_tags, organization_id)
    _add_required_skills(skills, data, organization_id)
    return repo.create(data.model_dump(), organization_id)


@router.put("/{project_id}", response_model=Project)
def update_project(
    project_id: str,
    data: ProjectCreate,
    organization_id: str = Depends(require_org_member),
    repo: ProjectRepository = Depends(get_project_repo),
    skills: CatalogRepository[Skill] = Depends(get_skill_repo),
    tags: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    """Replaces a project, its phases and its excluded tags.

    The assignments of a phase that is kept stay; those of a removed phase are
    deleted with it.

    Raises:
        HTTPException: 404 if the project is not found; 400 for an unknown
            excluded tag.
    """
    require_known_tags(tags, data.excluded_tags, organization_id)
    if not repo.get(project_id, organization_id):
        raise HTTPException(status_code=404, detail="Project not found")
    _add_required_skills(skills, data, organization_id)
    return repo.update(project_id, data.model_dump(), organization_id)


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: str,
    organization_id: str = Depends(require_org_member),
    repo: ProjectRepository = Depends(get_project_repo),
):
    """Deletes a project, with its phases, assignments and saved teams.

    They go with the project row through the foreign keys' ON DELETE CASCADE.

    Raises:
        HTTPException: 404 if the project is not found.
    """
    if not repo.delete(project_id, organization_id):
        raise HTTPException(status_code=404, detail="Project not found")
