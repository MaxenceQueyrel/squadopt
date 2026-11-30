import uuid
from datetime import date

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from api.db.business import (
    Assignment,
    JobRole,
    Person,
    PersonAffinity,
    PersonSkill,
    PersonTag,
    PhaseSkillRequirement,
    Project,
    ProjectExcludedTag,
    ProjectPhase,
    Skill,
    Tag,
    Team,
)
from api.db.models import Organization
from api.db.session import SessionLocal

BUSINESS_MODELS = [
    Skill,
    JobRole,
    Tag,
    Person,
    PersonSkill,
    PersonTag,
    PersonAffinity,
    Project,
    ProjectPhase,
    PhaseSkillRequirement,
    ProjectExcludedTag,
    Assignment,
    Team,
]


def _person(org_id: uuid.UUID, person_id: str, manager_id: str | None = None):
    return Person(
        organization_id=org_id,
        id=person_id,
        name=person_id,
        role_id="dev",
        seniority="mid",
        working_days_per_week=5,
        manager_id=manager_id,
        vacations=[],
        availability_windows=[],
        preferences=[],
        growth_targets=[],
    )


@pytest.fixture
def org_id() -> uuid.UUID:
    """An organization with one row in every business table.

    Alice manages Bob; Alice has skill `python` and tag `remote`, and an affinity
    for Bob; project `apollo` has phase `main` requiring `python`, excludes
    `remote`, and has one assignment for Alice and one saved team.
    """
    org_id = uuid.uuid4()
    with SessionLocal() as db:
        db.add(Organization(id=org_id, name="Acme"))
        db.flush()
        db.add_all(
            [
                Skill(organization_id=org_id, id="python", description=""),
                JobRole(organization_id=org_id, id="dev", description=""),
                Tag(organization_id=org_id, id="remote", description=""),
                Project(
                    organization_id=org_id,
                    id="apollo",
                    name="Apollo",
                    description="",
                    priority="medium",
                ),
            ]
        )
        db.flush()
        db.add(_person(org_id, "alice"))
        db.flush()
        db.add(_person(org_id, "bob", manager_id="alice"))
        db.add(
            ProjectPhase(
                organization_id=org_id,
                project_id="apollo",
                id="main",
                position=0,
                start=date(2026, 1, 5),
                end=date(2026, 1, 30),
            )
        )
        db.flush()
        db.add_all(
            [
                PersonSkill(
                    organization_id=org_id,
                    person_id="alice",
                    skill_id="python",
                    level=3,
                ),
                PersonTag(organization_id=org_id, person_id="alice", tag_id="remote"),
                PersonAffinity(
                    organization_id=org_id,
                    person_id="alice",
                    other_person_id="bob",
                    score=2,
                ),
                PhaseSkillRequirement(
                    organization_id=org_id,
                    project_id="apollo",
                    phase_id="main",
                    skill_id="python",
                    min_level=2,
                    fte=1,
                    max_people=1,
                    position=0,
                ),
                ProjectExcludedTag(
                    organization_id=org_id, project_id="apollo", tag_id="remote"
                ),
                Assignment(
                    organization_id=org_id,
                    id="a1",
                    person_id="alice",
                    project_id="apollo",
                    phase_id="main",
                    ratio=0.4,
                    start=date(2026, 1, 5),
                    end=date(2026, 1, 30),
                ),
                Team(
                    organization_id=org_id,
                    id="t1",
                    project_id="apollo",
                    is_optimized=True,
                    members=[{"person_id": "alice", "phase_id": "main"}],
                    coverage=[],
                ),
            ]
        )
        db.commit()
    return org_id


def _count(db, model, org_id: uuid.UUID) -> int:
    return db.scalar(
        select(func.count()).select_from(model).where(model.organization_id == org_id)
    )


def test_deleting_organization_cascades_to_every_business_table(org_id):
    with SessionLocal() as db:
        db.execute(delete(Organization).where(Organization.id == org_id))
        db.commit()

        assert {
            model.__tablename__: _count(db, model, org_id) for model in BUSINESS_MODELS
        } == {model.__tablename__: 0 for model in BUSINESS_MODELS}


def test_deleting_person_cascades_and_unsets_their_reports_manager(org_id):
    with SessionLocal() as db:
        db.execute(
            delete(Person).where(Person.organization_id == org_id, Person.id == "alice")
        )
        db.commit()

        assert _count(db, PersonSkill, org_id) == 0
        assert _count(db, PersonTag, org_id) == 0
        assert _count(db, PersonAffinity, org_id) == 0
        assert _count(db, Assignment, org_id) == 0
        bob = db.get_one(Person, (org_id, "bob"))
        assert bob.manager_id is None
        assert bob.organization_id == org_id


def test_deleting_affinity_target_cascades(org_id):
    with SessionLocal() as db:
        db.execute(
            delete(Person).where(Person.organization_id == org_id, Person.id == "bob")
        )
        db.commit()

        assert _count(db, PersonAffinity, org_id) == 0


def test_deleting_project_cascades(org_id):
    with SessionLocal() as db:
        db.execute(
            delete(Project).where(
                Project.organization_id == org_id, Project.id == "apollo"
            )
        )
        db.commit()

        for model in [
            ProjectPhase,
            PhaseSkillRequirement,
            ProjectExcludedTag,
            Assignment,
            Team,
        ]:
            assert _count(db, model, org_id) == 0, model.__tablename__


def test_deleting_tag_cascades_to_people_and_projects(org_id):
    with SessionLocal() as db:
        db.execute(delete(Tag).where(Tag.organization_id == org_id, Tag.id == "remote"))
        db.commit()

        assert _count(db, PersonTag, org_id) == 0
        assert _count(db, ProjectExcludedTag, org_id) == 0
        assert _count(db, Person, org_id) == 2
        assert _count(db, Project, org_id) == 1


@pytest.mark.parametrize("user", [PersonSkill, PhaseSkillRequirement])
def test_deleting_skill_in_use_is_refused(org_id, user):
    other_user = PhaseSkillRequirement if user is PersonSkill else PersonSkill
    with SessionLocal() as db:
        db.execute(delete(other_user).where(other_user.organization_id == org_id))
        db.commit()

        with pytest.raises(IntegrityError):
            db.execute(
                delete(Skill).where(
                    Skill.organization_id == org_id, Skill.id == "python"
                )
            )


def test_deleting_role_in_use_is_refused(org_id):
    with SessionLocal() as db:
        with pytest.raises(IntegrityError):
            db.execute(
                delete(JobRole).where(
                    JobRole.organization_id == org_id, JobRole.id == "dev"
                )
            )


def test_renaming_role_cascades_to_people(org_id):
    with SessionLocal() as db:
        db.execute(
            update(JobRole)
            .where(JobRole.organization_id == org_id, JobRole.id == "dev")
            .values(id="engineer")
        )
        db.commit()

        assert set(
            db.scalars(select(Person.role_id).where(Person.organization_id == org_id))
        ) == {"engineer"}


def test_affinity_score_outside_range_is_refused(org_id):
    with SessionLocal() as db:
        with pytest.raises(IntegrityError):
            db.execute(
                update(PersonAffinity)
                .where(PersonAffinity.organization_id == org_id)
                .values(score=6)
            )


@pytest.mark.parametrize("ratio", [0, 1.2])
def test_assignment_ratio_outside_range_is_refused(org_id, ratio):
    with SessionLocal() as db:
        with pytest.raises(IntegrityError):
            db.execute(
                update(Assignment)
                .where(Assignment.organization_id == org_id)
                .values(ratio=ratio)
            )
