"""Maps the API's Pydantic models to the business-data ORM rows.

Rows that reference each other must be flushed parent first, since the ORM
models declare no relationship() for the unit of work to order them by: people
before their links, projects before their phases, phases before their
requirements.
"""

import uuid

from api.db import business
from api.models.assignment import Assignment
from api.models.person import Person
from api.models.project import Project
from api.models.role import Role
from api.models.skill import Skill
from api.models.tag import Tag
from api.models.team import Team


def skill_row(skill: Skill) -> business.Skill:
    """Maps a catalog skill to its `skills` row."""
    return business.Skill(
        organization_id=uuid.UUID(skill.organization_id),
        id=skill.id,
        description=skill.description,
    )


def role_row(role: Role) -> business.JobRole:
    """Maps a catalog role to its `job_roles` row."""
    return business.JobRole(
        organization_id=uuid.UUID(role.organization_id),
        id=role.id,
        description=role.description,
    )


def tag_row(tag: Tag) -> business.Tag:
    """Maps a catalog tag to its `tags` row."""
    return business.Tag(
        organization_id=uuid.UUID(tag.organization_id),
        id=tag.id,
        description=tag.description,
    )


def person_row(person: Person) -> business.Person:
    """Maps a person to their `people` row, without skills, tags or affinities."""
    return business.Person(
        organization_id=uuid.UUID(person.organization_id),
        id=person.id,
        name=person.name,
        role_id=person.role,
        seniority=person.seniority.value,
        working_days_per_week=person.working_days_per_week,
        manager_id=person.manager_id,
        vacations=[vacation.model_dump(mode="json") for vacation in person.vacations],
        availability_windows=[
            window.model_dump(mode="json") for window in person.availability_windows
        ],
        preferences=person.preferences,
        growth_targets=person.growth_targets,
    )


def person_link_rows(
    person: Person,
) -> list[business.PersonSkill | business.PersonTag | business.PersonAffinity]:
    """Maps a person's skills, tags and affinities to their link rows.

    Args:
        person: The person, whose `people` row must be flushed first.

    Returns:
        One `person_skills` row per skill, one `person_tags` row per tag and one
        `person_affinities` row per affinity.
    """
    organization_id = uuid.UUID(person.organization_id)
    skills = [
        business.PersonSkill(
            organization_id=organization_id,
            person_id=person.id,
            skill_id=skill.id,
            level=skill.level,
        )
        for skill in person.skills
    ]
    tags = [
        business.PersonTag(
            organization_id=organization_id, person_id=person.id, tag_id=tag_id
        )
        for tag_id in person.tags
    ]
    affinities = [
        business.PersonAffinity(
            organization_id=organization_id,
            person_id=person.id,
            other_person_id=other_person_id,
            score=score,
        )
        for other_person_id, score in person.affinities.items()
    ]
    return [*skills, *tags, *affinities]


def project_row(project: Project) -> business.Project:
    """Maps a project to its `projects` row, without phases or excluded tags."""
    window = project.start_window
    return business.Project(
        organization_id=uuid.UUID(project.organization_id),
        id=project.id,
        name=project.name,
        description=project.description,
        priority=project.priority.value,
        completed_at=project.completed_at,
        start_window_start=window.start if window else None,
        start_window_end=window.end if window else None,
    )


def phase_rows(project: Project) -> list[business.ProjectPhase]:
    """Maps a project's phases to `project_phases` rows, positioned in phase order."""
    organization_id = uuid.UUID(project.organization_id)
    return [
        business.ProjectPhase(
            organization_id=organization_id,
            project_id=project.id,
            id=phase.id,
            position=position,
            start=phase.date_range.start if phase.date_range else None,
            end=phase.date_range.end if phase.date_range else None,
        )
        for position, phase in enumerate(project.phases)
    ]


def project_link_rows(
    project: Project,
) -> list[business.PhaseSkillRequirement | business.ProjectExcludedTag]:
    """Maps a project's phase skill requirements and excluded tags to their rows.

    Args:
        project: The project, whose `project_phases` rows must be flushed first.

    Returns:
        One `phase_skill_requirements` row per requirement, positioned in
        requirement order within its phase, and one `project_excluded_tags` row
        per excluded tag.
    """
    organization_id = uuid.UUID(project.organization_id)
    requirements = [
        business.PhaseSkillRequirement(
            organization_id=organization_id,
            project_id=project.id,
            phase_id=phase.id,
            skill_id=requirement.id,
            min_level=requirement.min_level,
            fte=requirement.fte,
            max_people=requirement.max_people,
            position=position,
        )
        for phase in project.phases
        for position, requirement in enumerate(phase.skill_requirements)
    ]
    excluded_tags = [
        business.ProjectExcludedTag(
            organization_id=organization_id, project_id=project.id, tag_id=tag_id
        )
        for tag_id in project.excluded_tags
    ]
    return [*requirements, *excluded_tags]


def assignment_row(assignment: Assignment) -> business.Assignment:
    """Maps an assignment to its `assignments` row."""
    return business.Assignment(
        organization_id=uuid.UUID(assignment.organization_id),
        id=assignment.id,
        person_id=assignment.person_id,
        project_id=assignment.project_id,
        phase_id=assignment.phase_id,
        ratio=assignment.ratio,
        start=assignment.start,
        end=assignment.end,
    )


def team_row(team: Team) -> business.Team:
    """Maps a saved team to its `teams` row, members and coverage as JSON snapshots."""
    return business.Team(
        organization_id=uuid.UUID(team.organization_id),
        id=team.id,
        project_id=team.project_id,
        is_optimized=team.is_optimized,
        optimization_score=team.optimization_score,
        optimization_max_score=team.optimization_max_score,
        fully_covered=team.fully_covered,
        created_at=team.created_at,
        start_date=team.start_date,
        members=[member.model_dump(mode="json") for member in team.members],
        coverage=[phase.model_dump(mode="json") for phase in team.coverage],
    )
