import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from api.db import business
from api.db.rows import phase_rows, project_link_rows, project_row
from api.db.session import Transaction
from api.models.project import Project


class ProjectRepository:
    """Reads and writes an organization's projects, their phases and excluded tags.

    Keeps `FileRepository`'s interface, on the request's session. Writes flush
    and never commit: the `Transaction` dependency commits once the handler
    returns. Phases and their skill requirements keep their `position` order; a
    requirement's description comes from the skills catalog.
    """

    def __init__(self, db: Session):
        self._db = db

    def _to_models(
        self, rows: list[business.Project], organization_id: str
    ) -> list[Project]:
        org = uuid.UUID(organization_id)
        project_ids = [row.id for row in rows]
        descriptions = {
            skill_id: description
            for skill_id, description in self._db.execute(
                select(business.Skill.id, business.Skill.description).where(
                    business.Skill.organization_id == org
                )
            ).tuples()
        }
        requirements: dict[tuple[str, str], list[dict]] = {}
        for requirement in self._db.scalars(
            select(business.PhaseSkillRequirement)
            .where(
                business.PhaseSkillRequirement.organization_id == org,
                business.PhaseSkillRequirement.project_id.in_(project_ids),
            )
            .order_by(business.PhaseSkillRequirement.position)
        ):
            requirements.setdefault(
                (requirement.project_id, requirement.phase_id), []
            ).append(
                {
                    "id": requirement.skill_id,
                    "description": descriptions[requirement.skill_id],
                    "min_level": requirement.min_level,
                    "fte": requirement.fte,
                    "max_people": requirement.max_people,
                }
            )
        phases: dict[str, list[dict]] = {}
        for phase in self._db.scalars(
            select(business.ProjectPhase)
            .where(
                business.ProjectPhase.organization_id == org,
                business.ProjectPhase.project_id.in_(project_ids),
            )
            .order_by(business.ProjectPhase.position)
        ):
            phases.setdefault(phase.project_id, []).append(
                {
                    "id": phase.id,
                    "skill_requirements": requirements.get(
                        (phase.project_id, phase.id), []
                    ),
                    "date_range": {"start": phase.start, "end": phase.end}
                    if phase.start is not None and phase.end is not None
                    else None,
                }
            )
        excluded_tags: dict[str, list[str]] = {}
        for link in self._db.scalars(
            select(business.ProjectExcludedTag)
            .where(
                business.ProjectExcludedTag.organization_id == org,
                business.ProjectExcludedTag.project_id.in_(project_ids),
            )
            .order_by(business.ProjectExcludedTag.tag_id)
        ):
            excluded_tags.setdefault(link.project_id, []).append(link.tag_id)
        return [
            Project(
                id=row.id,
                organization_id=organization_id,
                name=row.name,
                description=row.description,
                phases=phases[row.id],
                priority=row.priority,
                completed_at=row.completed_at,
                start_window={
                    "start": row.start_window_start,
                    "end": row.start_window_end,
                }
                if row.start_window_start is not None
                and row.start_window_end is not None
                else None,
                excluded_tags=excluded_tags.get(row.id, []),
            )
            for row in rows
        ]

    def _row(self, id: str, organization_id: str) -> business.Project | None:
        return self._db.get(business.Project, (uuid.UUID(organization_id), id))

    def list(self, organization_id: str) -> list[Project]:
        rows = self._db.scalars(
            select(business.Project)
            .where(business.Project.organization_id == uuid.UUID(organization_id))
            .order_by(business.Project.name, business.Project.id)
        )
        return self._to_models(list(rows), organization_id)

    def get(self, id: str, organization_id: str) -> Project | None:
        row = self._row(id, organization_id)
        return self._to_models([row], organization_id)[0] if row else None

    def create(self, data: dict, organization_id: str) -> Project:
        project = Project.model_validate(
            {
                **data,
                "id": data.get("id") or str(uuid.uuid4()),
                "organization_id": organization_id,
            }
        )
        row = project_row(project)
        self._db.add(row)
        self._db.flush()
        self._db.add_all(phase_rows(project))
        self._db.flush()
        self._db.add_all(project_link_rows(project))
        self._db.flush()
        return self._to_models([row], organization_id)[0]

    def update(self, id: str, data: dict, organization_id: str) -> Project | None:
        """Replaces a project, its phases' requirements and its excluded tags.

        Phases are updated in place and only the removed ones are deleted: a
        phase's assignments are deleted with it, so replacing every phase row
        would drop the assignments of the phases that are kept.

        Args:
            id: The project to replace.
            data: The project's new fields.
            organization_id: The active organization.

        Returns:
            The updated project, or None if it does not exist.
        """
        row = self._row(id, organization_id)
        if row is None:
            return None
        project = Project.model_validate(
            {**data, "id": id, "organization_id": organization_id}
        )
        replacement = project_row(project)
        for column in (
            "name",
            "description",
            "priority",
            "completed_at",
            "start_window_start",
            "start_window_end",
        ):
            setattr(row, column, getattr(replacement, column))

        org = uuid.UUID(organization_id)
        for link in (business.PhaseSkillRequirement, business.ProjectExcludedTag):
            self._db.execute(
                delete(link).where(link.organization_id == org, link.project_id == id)
            )
        new_phases = {phase.id: phase for phase in phase_rows(project)}
        self._db.execute(
            delete(business.ProjectPhase).where(
                business.ProjectPhase.organization_id == org,
                business.ProjectPhase.project_id == id,
                business.ProjectPhase.id.not_in(new_phases),
            )
        )
        kept = {
            phase.id: phase
            for phase in self._db.scalars(
                select(business.ProjectPhase).where(
                    business.ProjectPhase.organization_id == org,
                    business.ProjectPhase.project_id == id,
                )
            )
        }
        for phase_id, new_phase in new_phases.items():
            phase = kept.get(phase_id)
            if phase is None:
                self._db.add(new_phase)
                continue
            phase.position = new_phase.position
            phase.start = new_phase.start
            phase.end = new_phase.end
        self._db.flush()
        self._db.add_all(project_link_rows(project))
        self._db.flush()
        return self._to_models([row], organization_id)[0]

    def delete(self, id: str, organization_id: str) -> bool:
        row = self._row(id, organization_id)
        if row is None:
            return False
        self._db.delete(row)
        self._db.flush()
        return True


def get_project_repo(db: Transaction) -> ProjectRepository:
    """Builds the projects repository on the request's transaction."""
    return ProjectRepository(db)
