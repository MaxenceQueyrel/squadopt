"""One-off copy of the legacy JSON business data files into Postgres.

Records stored before phases became the only staffing scope are converted to
the current shape first, then read through the current API models.
"""

import json
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from optimizer.models import SkillLevel
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import InstrumentedAttribute, Session

from api.core.projects_csv import LEGACY_PHASE_ID, legacy_phases
from api.db import business
from api.db.models import Organization
from api.db.rows import (
    assignment_row,
    person_link_rows,
    person_row,
    phase_rows,
    project_link_rows,
    project_row,
    role_row,
    skill_row,
    tag_row,
    team_row,
)
from api.models.assignment import Assignment
from api.models.person import Person
from api.models.project import Project
from api.models.role import Role
from api.models.skill import Skill
from api.models.tag import Tag
from api.models.team import Team

# Foreign-key order: each group only references the groups before it.
ENTITY_GROUPS = (
    "skills",
    "roles",
    "tags",
    "people",
    "projects",
    "assignments",
    "teams",
)


@dataclass
class Note:
    """One record the report lists, with why.

    Attributes:
        entity: The entity group of the record, e.g. `people`.
        organization_id: The record's organization id, as stored in the JSON.
        id: The record's id.
        reason: Why the record is listed.
    """

    entity: str
    organization_id: str
    id: str
    reason: str


@dataclass
class ImportReport:
    """What an import run did, per entity group.

    Attributes:
        imported: Rows inserted, per entity group.
        skipped: Records whose row already existed, per entity group.
        dropped: Records not imported: orphaned organization, invalid record or
            missing reference.
        dropped_references: References removed from a record that was imported.
        created_skills: Skills added to the catalog because a phase requires them.
        reversed_assignments: Assignments imported with `end` before `start`.
    """

    imported: Counter[str] = field(default_factory=Counter)
    skipped: Counter[str] = field(default_factory=Counter)
    dropped: list[Note] = field(default_factory=list)
    dropped_references: list[Note] = field(default_factory=list)
    created_skills: list[Note] = field(default_factory=list)
    reversed_assignments: list[Note] = field(default_factory=list)

    def format(self, entities: list[str]) -> str:
        dropped = Counter(note.entity for note in self.dropped)
        lines = [f"{'entity':<12} {'imported':>8} {'skipped':>8} {'dropped':>8}"]
        lines += [
            f"{entity:<12} {self.imported[entity]:>8} {self.skipped[entity]:>8} "
            f"{dropped[entity]:>8}"
            for entity in entities
        ]
        sections = [
            ("Dropped records", self.dropped),
            ("Dropped references (record kept)", self.dropped_references),
            ("Skills added to the catalog for phase requirements", self.created_skills),
            ("Assignments imported with end before start", self.reversed_assignments),
        ]
        for title, notes in sections:
            if not notes:
                continue
            lines += ["", f"{title} ({len(notes)}):"]
            lines += [
                f"  {note.entity} {note.organization_id} {note.id}: {note.reason}"
                for note in notes
            ]
        return "\n".join(lines)


def import_json_data(db: Session, json_dir: Path, entities: list[str]) -> ImportReport:
    """Inserts the JSON records of the given entity groups into the business tables.

    Rows that already exist (same organization and id) are skipped, so a second
    run imports nothing. References are checked against the rows already in the
    database plus the ones this run inserts, so groups imported in an earlier run
    count. The caller owns the transaction: it commits, or rolls back for a dry
    run.

    Args:
        db: The session to insert into; it is flushed but never committed.
        json_dir: The directory holding `<entity>.json` files; a missing file
            counts as an empty one.
        entities: The entity groups to import, among `ENTITY_GROUPS`.

    Returns:
        The report of imported, skipped and dropped records.
    """
    report = ImportReport()
    organization_ids = set(db.scalars(select(Organization.id)))
    importers = {
        "skills": _import_skills,
        "roles": _import_roles,
        "tags": _import_tags,
        "people": _import_people,
        "projects": _import_projects,
        "assignments": _import_assignments,
        "teams": _import_teams,
    }
    for entity in ENTITY_GROUPS:
        if entity in entities:
            records = _load(json_dir, entity, organization_ids, report)
            importers[entity](db, records, report)
            db.flush()
    return report


def _load(
    json_dir: Path,
    entity: str,
    organization_ids: set[uuid.UUID],
    report: ImportReport,
) -> list[dict[str, Any]]:
    path = json_dir / f"{entity}.json"
    if not path.exists():
        return []
    records = []
    for raw in json.loads(path.read_text()):
        organization_id = raw.get("organization_id")
        if _organization_uuid(organization_id) not in organization_ids:
            report.dropped.append(
                Note(
                    entity,
                    str(organization_id),
                    str(raw.get("id")),
                    "organization does not exist",
                )
            )
            continue
        records.append(raw)
    return records


# The API models no longer accept the shapes stored before phases became the only
# staffing scope, so the import converts them, once.
def _phased_project(raw: dict[str, Any]) -> dict[str, Any]:
    if raw.get("phases") or "skill_requirements" not in raw:
        return raw
    return {
        **raw,
        "phases": legacy_phases(
            raw["skill_requirements"], raw.get("date_ranges") or []
        ),
    }


def _phased_assignment(raw: dict[str, Any]) -> dict[str, Any]:
    if raw.get("phase_id") is not None:
        return raw
    return {**raw, "phase_id": LEGACY_PHASE_ID}


def _phased_team(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        **raw,
        "members": [
            {**member, "phase_id": member.get("phase_id") or LEGACY_PHASE_ID}
            for member in raw.get("members", [])
        ],
        "coverage": [
            {**phase, "phase_id": phase.get("phase_id") or LEGACY_PHASE_ID}
            for phase in raw.get("coverage", [])
        ],
    }


def _organization_uuid(organization_id: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(organization_id)
    except (TypeError, ValueError):
        return None


def _validate[M: BaseModel](
    model: type[M], entity: str, records: list[dict[str, Any]], report: ImportReport
) -> list[M]:
    valid = []
    for raw in records:
        try:
            valid.append(model.model_validate(raw))
        except ValidationError as exc:
            errors = "; ".join(
                f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
                for error in exc.errors()
            )
            report.dropped.append(
                Note(
                    entity,
                    raw["organization_id"],
                    str(raw.get("id")),
                    f"invalid record: {errors}",
                )
            )
    return valid


def _keys(db: Session, *columns: InstrumentedAttribute[Any]) -> set[tuple[Any, ...]]:
    return {tuple(row) for row in db.execute(select(*columns))}


def _import_skills(
    db: Session, records: list[dict[str, Any]], report: ImportReport
) -> None:
    existing = _keys(db, business.Skill.organization_id, business.Skill.id)
    for skill in _validate(Skill, "skills", records, report):
        key = (uuid.UUID(skill.organization_id), skill.id)
        if key in existing:
            report.skipped["skills"] += 1
            continue
        existing.add(key)
        db.add(skill_row(skill))
        report.imported["skills"] += 1


def _import_roles(
    db: Session, records: list[dict[str, Any]], report: ImportReport
) -> None:
    existing = _keys(db, business.JobRole.organization_id, business.JobRole.id)
    for role in _validate(Role, "roles", records, report):
        key = (uuid.UUID(role.organization_id), role.id)
        if key in existing:
            report.skipped["roles"] += 1
            continue
        existing.add(key)
        db.add(role_row(role))
        report.imported["roles"] += 1


def _import_tags(
    db: Session, records: list[dict[str, Any]], report: ImportReport
) -> None:
    existing = _keys(db, business.Tag.organization_id, business.Tag.id)
    for tag in _validate(Tag, "tags", records, report):
        key = (uuid.UUID(tag.organization_id), tag.id)
        if key in existing:
            report.skipped["tags"] += 1
            continue
        existing.add(key)
        db.add(tag_row(tag))
        report.imported["tags"] += 1


def _import_people(
    db: Session, records: list[dict[str, Any]], report: ImportReport
) -> None:
    roles = _keys(db, business.JobRole.organization_id, business.JobRole.id)
    skills = _keys(db, business.Skill.organization_id, business.Skill.id)
    tags = _keys(db, business.Tag.organization_id, business.Tag.id)
    people_ids = _keys(db, business.Person.organization_id, business.Person.id)

    accepted: list[Person] = []
    for person in _validate(Person, "people", records, report):
        organization_id = uuid.UUID(person.organization_id)
        if (organization_id, person.id) in people_ids:
            report.skipped["people"] += 1
            continue
        note = Note("people", person.organization_id, person.id, "")
        if (organization_id, person.role) not in roles:
            note.reason = f"role '{person.role}' is not in the roles catalog"
            report.dropped.append(note)
            continue
        missing_skills = [
            skill.id
            for skill in person.skills
            if (organization_id, skill.id) not in skills
        ]
        if missing_skills:
            note.reason = (
                f"skills {', '.join(map(repr, missing_skills))} "
                "are not in the skills catalog"
            )
            report.dropped.append(note)
            continue
        people_ids.add((organization_id, person.id))
        accepted.append(person)

    # Manager and affinity references are checked once every accepted person is
    # known, since they may point at a person later in the file.
    kept: list[Person] = []
    for person in accepted:
        organization_id = uuid.UUID(person.organization_id)
        manager_id = person.manager_id
        if manager_id is not None and (organization_id, manager_id) not in people_ids:
            report.dropped_references.append(
                Note(
                    "people",
                    person.organization_id,
                    person.id,
                    f"manager '{manager_id}' does not exist",
                )
            )
            manager_id = None
        affinities = {}
        for other_person_id, score in person.affinities.items():
            if (organization_id, other_person_id) in people_ids:
                affinities[other_person_id] = score
            else:
                report.dropped_references.append(
                    Note(
                        "people",
                        person.organization_id,
                        person.id,
                        f"affinity with '{other_person_id}' who does not exist",
                    )
                )
        person_skills: dict[str, SkillLevel] = {}
        for skill in person.skills:
            if skill.id in person_skills:
                report.dropped_references.append(
                    Note(
                        "people",
                        person.organization_id,
                        person.id,
                        f"skill '{skill.id}' is listed more than once",
                    )
                )
            else:
                person_skills[skill.id] = skill
        person_tags = []
        for tag_id in person.tags:
            if tag_id in person_tags:
                report.dropped_references.append(
                    Note(
                        "people",
                        person.organization_id,
                        person.id,
                        f"tag '{tag_id}' is listed more than once",
                    )
                )
            elif (organization_id, tag_id) in tags:
                person_tags.append(tag_id)
            else:
                report.dropped_references.append(
                    Note(
                        "people",
                        person.organization_id,
                        person.id,
                        f"tag '{tag_id}' is not in the tags catalog",
                    )
                )
        kept.append(
            person.model_copy(
                update={
                    "manager_id": manager_id,
                    "skills": list(person_skills.values()),
                    "affinities": affinities,
                    "tags": person_tags,
                }
            )
        )

    # Managers are set once every person row exists: the rows are inserted in
    # file order and a manager may come after their report.
    rows = [person_row(person) for person in kept]
    managers = [row.manager_id for row in rows]
    for row in rows:
        row.manager_id = None
    db.add_all(rows)
    db.flush()
    for row, manager_id in zip(rows, managers, strict=True):
        row.manager_id = manager_id
    for person in kept:
        db.add_all(person_link_rows(person))
    report.imported["people"] += len(kept)


def _import_projects(
    db: Session, records: list[dict[str, Any]], report: ImportReport
) -> None:
    skills = _keys(db, business.Skill.organization_id, business.Skill.id)
    tags = _keys(db, business.Tag.organization_id, business.Tag.id)
    existing = _keys(db, business.Project.organization_id, business.Project.id)

    kept: list[Project] = []
    phased = [_phased_project(raw) for raw in records]
    for project in _validate(Project, "projects", phased, report):
        organization_id = uuid.UUID(project.organization_id)
        if (organization_id, project.id) in existing:
            report.skipped["projects"] += 1
            continue
        existing.add((organization_id, project.id))
        excluded_tags = []
        for tag_id in project.excluded_tags:
            if tag_id in excluded_tags:
                report.dropped_references.append(
                    Note(
                        "projects",
                        project.organization_id,
                        project.id,
                        f"excluded tag '{tag_id}' is listed more than once",
                    )
                )
            elif (organization_id, tag_id) in tags:
                excluded_tags.append(tag_id)
            else:
                report.dropped_references.append(
                    Note(
                        "projects",
                        project.organization_id,
                        project.id,
                        f"excluded tag '{tag_id}' is not in the tags catalog",
                    )
                )
        # The API never required phase skills to be in the catalog; adding them
        # keeps every requirement instead of dropping it, or the whole project.
        for phase in project.phases:
            for requirement in phase.skill_requirements:
                if (organization_id, requirement.id) in skills:
                    continue
                skills.add((organization_id, requirement.id))
                db.add(
                    business.Skill(
                        organization_id=organization_id,
                        id=requirement.id,
                        description=requirement.description,
                    )
                )
                report.created_skills.append(
                    Note(
                        "skills",
                        project.organization_id,
                        requirement.id,
                        f"required by project '{project.id}' phase '{phase.id}'",
                    )
                )
        kept.append(project.model_copy(update={"excluded_tags": excluded_tags}))

    db.add_all([project_row(project) for project in kept])
    db.flush()
    for project in kept:
        db.add_all(phase_rows(project))
    db.flush()
    for project in kept:
        db.add_all(project_link_rows(project))
    report.imported["projects"] += len(kept)


def _import_assignments(
    db: Session, records: list[dict[str, Any]], report: ImportReport
) -> None:
    people_ids = _keys(db, business.Person.organization_id, business.Person.id)
    project_ids = _keys(db, business.Project.organization_id, business.Project.id)
    phase_ids = _keys(
        db,
        business.ProjectPhase.organization_id,
        business.ProjectPhase.project_id,
        business.ProjectPhase.id,
    )
    existing = _keys(db, business.Assignment.organization_id, business.Assignment.id)

    phased = [_phased_assignment(raw) for raw in records]
    for assignment in _validate(Assignment, "assignments", phased, report):
        organization_id = uuid.UUID(assignment.organization_id)
        if (organization_id, assignment.id) in existing:
            report.skipped["assignments"] += 1
            continue
        note = Note("assignments", assignment.organization_id, assignment.id, "")
        if (organization_id, assignment.person_id) not in people_ids:
            note.reason = f"person '{assignment.person_id}' does not exist"
        elif (organization_id, assignment.project_id) not in project_ids:
            note.reason = f"project '{assignment.project_id}' does not exist"
        elif (
            organization_id,
            assignment.project_id,
            assignment.phase_id,
        ) not in phase_ids:
            note.reason = (
                f"phase '{assignment.phase_id}' of project "
                f"'{assignment.project_id}' does not exist"
            )
        if note.reason:
            report.dropped.append(note)
            continue
        if assignment.end < assignment.start:
            note.reason = f"end {assignment.end} is before start {assignment.start}"
            report.reversed_assignments.append(note)
        existing.add((organization_id, assignment.id))
        db.add(assignment_row(assignment))
        report.imported["assignments"] += 1


def _import_teams(
    db: Session, records: list[dict[str, Any]], report: ImportReport
) -> None:
    project_ids = _keys(db, business.Project.organization_id, business.Project.id)
    existing = _keys(db, business.Team.organization_id, business.Team.id)

    phased = [_phased_team(raw) for raw in records]
    for team in _validate(Team, "teams", phased, report):
        organization_id = uuid.UUID(team.organization_id)
        if (organization_id, team.id) in existing:
            report.skipped["teams"] += 1
            continue
        if (organization_id, team.project_id) not in project_ids:
            report.dropped.append(
                Note(
                    "teams",
                    team.organization_id,
                    team.id,
                    f"project '{team.project_id}' does not exist",
                )
            )
            continue
        existing.add((organization_id, team.id))
        db.add(team_row(team))
        report.imported["teams"] += 1
