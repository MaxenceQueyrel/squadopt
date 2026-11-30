import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from api.db.base import Base


def _organization_id() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        primary_key=True,
    )


class Skill(Base):
    __tablename__ = "skills"

    organization_id: Mapped[uuid.UUID] = _organization_id()
    id: Mapped[str] = mapped_column(primary_key=True)
    description: Mapped[str]


# Named job_roles because the auth schema already owns the `roles` table.
class JobRole(Base):
    __tablename__ = "job_roles"

    organization_id: Mapped[uuid.UUID] = _organization_id()
    id: Mapped[str] = mapped_column(primary_key=True)
    description: Mapped[str]


class Tag(Base):
    __tablename__ = "tags"

    organization_id: Mapped[uuid.UUID] = _organization_id()
    id: Mapped[str] = mapped_column(primary_key=True)
    description: Mapped[str]


class Person(Base):
    __tablename__ = "people"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "role_id"],
            ["job_roles.organization_id", "job_roles.id"],
            onupdate="CASCADE",
            ondelete="RESTRICT",
        ),
        # The column list keeps organization_id, which is part of the key, intact.
        ForeignKeyConstraint(
            ["organization_id", "manager_id"],
            ["people.organization_id", "people.id"],
            ondelete="SET NULL (manager_id)",
        ),
        Index("ix_people_role", "organization_id", "role_id"),
        Index("ix_people_manager", "organization_id", "manager_id"),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    role_id: Mapped[str]
    seniority: Mapped[str]
    working_days_per_week: Mapped[int]
    manager_id: Mapped[str | None]
    vacations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    availability_windows: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    preferences: Mapped[list[str]] = mapped_column(JSONB)
    growth_targets: Mapped[list[str]] = mapped_column(JSONB)


class PersonSkill(Base):
    __tablename__ = "person_skills"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "person_id"],
            ["people.organization_id", "people.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "skill_id"],
            ["skills.organization_id", "skills.id"],
            ondelete="RESTRICT",
        ),
        Index("ix_person_skills_skill", "organization_id", "skill_id"),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    person_id: Mapped[str] = mapped_column(primary_key=True)
    skill_id: Mapped[str] = mapped_column(primary_key=True)
    level: Mapped[float]


class PersonTag(Base):
    __tablename__ = "person_tags"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "person_id"],
            ["people.organization_id", "people.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "tag_id"],
            ["tags.organization_id", "tags.id"],
            ondelete="CASCADE",
        ),
        Index("ix_person_tags_tag", "organization_id", "tag_id"),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    person_id: Mapped[str] = mapped_column(primary_key=True)
    tag_id: Mapped[str] = mapped_column(primary_key=True)


class PersonAffinity(Base):
    __tablename__ = "person_affinities"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "person_id"],
            ["people.organization_id", "people.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "other_person_id"],
            ["people.organization_id", "people.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("score BETWEEN -5 AND 5", name="ck_person_affinities_score"),
        Index(
            "ix_person_affinities_other_person", "organization_id", "other_person_id"
        ),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    person_id: Mapped[str] = mapped_column(primary_key=True)
    other_person_id: Mapped[str] = mapped_column(primary_key=True)
    score: Mapped[float]


class Project(Base):
    __tablename__ = "projects"

    organization_id: Mapped[uuid.UUID] = _organization_id()
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    description: Mapped[str]
    priority: Mapped[str]
    completed_at: Mapped[date | None]
    start_window_start: Mapped[date | None]
    start_window_end: Mapped[date | None]


class ProjectPhase(Base):
    __tablename__ = "project_phases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    project_id: Mapped[str] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    position: Mapped[int]
    start: Mapped[date | None]
    end: Mapped[date | None]


class PhaseSkillRequirement(Base):
    __tablename__ = "phase_skill_requirements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id", "phase_id"],
            [
                "project_phases.organization_id",
                "project_phases.project_id",
                "project_phases.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "skill_id"],
            ["skills.organization_id", "skills.id"],
            ondelete="RESTRICT",
        ),
        Index("ix_phase_skill_requirements_skill", "organization_id", "skill_id"),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    project_id: Mapped[str] = mapped_column(primary_key=True)
    phase_id: Mapped[str] = mapped_column(primary_key=True)
    skill_id: Mapped[str] = mapped_column(primary_key=True)
    min_level: Mapped[float]
    fte: Mapped[float]
    max_people: Mapped[int]
    position: Mapped[int]


class ProjectExcludedTag(Base):
    __tablename__ = "project_excluded_tags"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "tag_id"],
            ["tags.organization_id", "tags.id"],
            ondelete="CASCADE",
        ),
        Index("ix_project_excluded_tags_tag", "organization_id", "tag_id"),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    project_id: Mapped[str] = mapped_column(primary_key=True)
    tag_id: Mapped[str] = mapped_column(primary_key=True)


# No CHECK (end >= start): rows stored before that rule can be reversed, and the
# JSON import reports them instead of rejecting them.
class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "person_id"],
            ["people.organization_id", "people.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "phase_id"],
            [
                "project_phases.organization_id",
                "project_phases.project_id",
                "project_phases.id",
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint("ratio > 0 AND ratio <= 1", name="ck_assignments_ratio"),
        Index("ix_assignments_person", "organization_id", "person_id"),
        Index("ix_assignments_phase", "organization_id", "project_id", "phase_id"),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    id: Mapped[str] = mapped_column(primary_key=True)
    person_id: Mapped[str]
    project_id: Mapped[str]
    phase_id: Mapped[str]
    ratio: Mapped[float]
    start: Mapped[date]
    end: Mapped[date]


class Team(Base):
    __tablename__ = "teams"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index("ix_teams_project", "organization_id", "project_id"),
    )

    organization_id: Mapped[uuid.UUID] = _organization_id()
    id: Mapped[str] = mapped_column(primary_key=True)
    project_id: Mapped[str]
    is_optimized: Mapped[bool]
    optimization_score: Mapped[float | None]
    optimization_max_score: Mapped[float | None]
    fully_covered: Mapped[bool | None]
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    start_date: Mapped[date | None]
    # Solver snapshots (AssignedMember, PhaseCoverage), always read and written whole.
    members: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    coverage: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
