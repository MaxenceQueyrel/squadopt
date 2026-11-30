from datetime import date

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.core.deps import require_org_member
from api.core.people_csv import PersonCsvRowError, decode_people_csv, encode_people_csv
from api.models.person import Person, PersonCreate
from api.models.role import Role
from api.models.skill import Skill
from api.models.tag import Tag
from api.repositories.assignment_repository import (
    AssignmentRepository,
    get_assignment_repo,
)
from api.repositories.catalog_repository import (
    CatalogRepository,
    get_role_repo,
    get_skill_repo,
    get_tag_repo,
)
from api.repositories.person_repository import PersonRepository, get_person_repo
from api.repositories.team_repository import TeamRepository, get_team_repo
from api.v1.skills import require_known_skills
from api.v1.tags import require_known_tags
from optimizer.availability import daily_availability
from optimizer.models import AvailabilityWindow, DateRange

router = APIRouter()


class AvailabilitySegment(BaseModel):
    start: date = Field(description="Start of the segment, inclusive.")
    end: date = Field(description="End of the segment, inclusive.")
    ratio: float = Field(description="Fraction of FTE available during this segment.")


class PersonAvailability(BaseModel):
    person_id: str
    segments: list[AvailabilitySegment]


@router.get("/availability", response_model=list[PersonAvailability])
def list_people_availability(
    start: date,
    end: date,
    organization_id: str = Depends(require_org_member),
    repo: PersonRepository = Depends(get_person_repo),
    assignments: AssignmentRepository = Depends(get_assignment_repo),
):
    if end < start:
        raise HTTPException(status_code=400, detail="end must not be before start")

    date_range = DateRange(start=start, end=end)
    windows: dict[str, list[AvailabilityWindow]] = {}
    for a in assignments.list(organization_id):
        windows.setdefault(a.person_id, []).append(
            AvailabilityWindow(start=a.start, end=a.end, ratio=a.ratio)
        )
    return [
        PersonAvailability(
            person_id=person.id,
            segments=[
                AvailabilitySegment(start=seg_start, end=seg_end, ratio=ratio)
                for seg_start, seg_end, ratio in daily_availability(
                    person.to_person_input(),
                    date_range,
                    windows.get(person.id, []),
                )
            ],
        )
        for person in repo.list(organization_id)
    ]


@router.get("/", response_model=list[Person])
def list_people(
    organization_id: str = Depends(require_org_member),
    repo: PersonRepository = Depends(get_person_repo),
):
    return repo.list(organization_id)


def _require_known_role(
    roles: CatalogRepository[Role], role: str, organization_id: str
) -> None:
    if not roles.get(role, organization_id):
        raise HTTPException(status_code=400, detail=f"Unknown role: {role}")


def _require_known_people(data: PersonCreate, people_ids: set[str]) -> None:
    if data.manager_id is not None and data.manager_id not in people_ids:
        raise HTTPException(
            status_code=400, detail=f"Unknown manager: {data.manager_id}"
        )
    unknown = [
        person_id for person_id in data.affinities if person_id not in people_ids
    ]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown people in affinities: {', '.join(unknown)}",
        )


class ImportSummary(BaseModel):
    created: list[str]
    skipped: list[str]
    created_roles: list[str] = []
    created_skills: list[str] = []
    created_tags: list[str] = []


@router.post("/import", response_model=ImportSummary)
def import_people(
    file: UploadFile,
    organization_id: str = Depends(require_org_member),
    repo: PersonRepository = Depends(get_person_repo),
    roles: CatalogRepository[Role] = Depends(get_role_repo),
    skills: CatalogRepository[Skill] = Depends(get_skill_repo),
    tags: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    content = file.file.read().decode("utf-8")
    try:
        rows = decode_people_csv(content)
    except PersonCsvRowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Roles, skills and tags referenced by the CSV that aren't in the catalog yet
    # are created on the fly, rather than failing the import — a CSV is often the
    # first time a roster (and its roles/skills/tags) is entered into the system.
    existing_role_ids = {role.id for role in roles.list(organization_id)}
    existing_skill_ids = {skill.id for skill in skills.list(organization_id)}
    existing_tag_ids = {tag.id for tag in tags.list(organization_id)}
    existing_people_ids = repo.ids(organization_id)
    created_roles: list[str] = []
    created_skills: list[str] = []
    created_tags: list[str] = []

    def _ensure_skill(skill_id: str, description: str = "") -> None:
        if not skill_id or skill_id in existing_skill_ids:
            return
        skills.create({"id": skill_id, "description": description}, organization_id)
        existing_skill_ids.add(skill_id)
        created_skills.append(skill_id)

    new_people: dict[str, PersonCreate] = {}
    skipped: list[str] = []
    for person_id, data in rows:
        if not data.role:
            raise HTTPException(
                status_code=400, detail=f"Person '{person_id}' has no role"
            )
        if data.role not in existing_role_ids:
            roles.create({"id": data.role, "description": ""}, organization_id)
            existing_role_ids.add(data.role)
            created_roles.append(data.role)

        for skill in data.skills:
            _ensure_skill(skill.id, skill.description)
        for skill_id in (*data.preferences, *data.growth_targets):
            _ensure_skill(skill_id)

        for tag_id in data.tags:
            if tag_id and tag_id not in existing_tag_ids:
                tags.create({"id": tag_id, "description": ""}, organization_id)
                existing_tag_ids.add(tag_id)
                created_tags.append(tag_id)

        if person_id in existing_people_ids or person_id in new_people:
            skipped.append(person_id)
            continue
        new_people[person_id] = data

    # A manager or affinity may point at a person later in the file.
    known_people_ids = existing_people_ids | set(new_people)
    for data in new_people.values():
        require_known_skills(skills, [s.id for s in data.skills], organization_id)
        require_known_tags(tags, data.tags, organization_id)
        _require_known_people(data, known_people_ids)
    created = repo.create_many(
        [
            {**data.model_dump(), "id": person_id}
            for person_id, data in new_people.items()
        ],
        organization_id,
    )

    return ImportSummary(
        created=[person.id for person in created],
        skipped=skipped,
        created_roles=created_roles,
        created_skills=created_skills,
        created_tags=created_tags,
    )


@router.get("/export")
def export_people(
    organization_id: str = Depends(require_org_member),
    repo: PersonRepository = Depends(get_person_repo),
):
    csv_text = encode_people_csv(repo.list(organization_id))
    return StreamingResponse(
        iter([csv_text]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=people.csv"},
    )


@router.get("/{person_id}", response_model=Person)
def get_person(
    person_id: str,
    organization_id: str = Depends(require_org_member),
    repo: PersonRepository = Depends(get_person_repo),
):
    person = repo.get(person_id, organization_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    return person


@router.post("/", response_model=Person, status_code=201)
def create_person(
    data: PersonCreate,
    organization_id: str = Depends(require_org_member),
    repo: PersonRepository = Depends(get_person_repo),
    roles: CatalogRepository[Role] = Depends(get_role_repo),
    skills: CatalogRepository[Skill] = Depends(get_skill_repo),
    tags: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    _require_known_role(roles, data.role, organization_id)
    require_known_skills(skills, [s.id for s in data.skills], organization_id)
    require_known_tags(tags, data.tags, organization_id)
    _require_known_people(data, repo.ids(organization_id))
    return repo.create(data.model_dump(), organization_id)


@router.put("/{person_id}", response_model=Person)
def update_person(
    person_id: str,
    data: PersonCreate,
    organization_id: str = Depends(require_org_member),
    repo: PersonRepository = Depends(get_person_repo),
    roles: CatalogRepository[Role] = Depends(get_role_repo),
    skills: CatalogRepository[Skill] = Depends(get_skill_repo),
    tags: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    _require_known_role(roles, data.role, organization_id)
    require_known_skills(skills, [s.id for s in data.skills], organization_id)
    require_known_tags(tags, data.tags, organization_id)
    _require_known_people(data, repo.ids(organization_id))
    person = repo.update(person_id, data.model_dump(), organization_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    return person


@router.delete("/{person_id}", status_code=204)
def delete_person(
    person_id: str,
    organization_id: str = Depends(require_org_member),
    repo: PersonRepository = Depends(get_person_repo),
    teams: TeamRepository = Depends(get_team_repo),
):
    """Deletes a person, with their assignments, links and the saved teams they are in.

    Their skills, tags, affinities (both directions) and assignments go with the
    row through the foreign keys, and the people they managed lose their
    manager. Saved teams that include them are deleted, since they could no
    longer be applied.

    Raises:
        HTTPException: 404 if the person is not found.
    """
    if not repo.delete(person_id, organization_id):
        raise HTTPException(status_code=404, detail="Person not found")
    teams.delete_with_member(person_id, organization_id)
