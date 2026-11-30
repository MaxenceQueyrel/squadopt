import subprocess
import sys
import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select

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
from api.db.json_import import ENTITY_GROUPS, ImportReport, import_json_data
from api.db.models import Organization
from api.db.session import SessionLocal

BACKEND_DIR = Path(__file__).resolve().parent.parent
JSON_DIR = Path(__file__).resolve().parent / "fixtures" / "json_data"

# The fixture's records belong to ORG_ID, which the tests create, or GHOST_ORG_ID,
# which has no organizations row.
ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
GHOST_ORG_ID = "22222222-2222-4222-8222-222222222222"


# Set up after _test_transaction, so the organization joins the test's rollback,
# or, in a `commits` test, is committed for the script's subprocess to see and
# deleted at teardown.
@pytest.fixture(autouse=True)
def _organization(_test_transaction):
    with SessionLocal() as db:
        db.add(Organization(id=ORG_ID, name="Acme"))
        db.commit()


def _import(entities: list[str] = list(ENTITY_GROUPS)) -> ImportReport:
    with SessionLocal() as db:
        report = import_json_data(db, JSON_DIR, entities)
        db.commit()
    return report


def _ids(db, model, *columns) -> set:
    rows = db.execute(select(*columns).where(model.organization_id == ORG_ID))
    return {tuple(row) if len(row) > 1 else row[0] for row in rows}


def _count(db, model) -> int:
    return db.scalar(
        select(func.count()).select_from(model).where(model.organization_id == ORG_ID)
    )


def test_import_copies_valid_records_in_the_current_shape():
    report = _import()

    assert dict(report.imported) == {
        "skills": 2,
        "roles": 1,
        "tags": 1,
        "people": 2,
        "projects": 3,
        "assignments": 2,
        "teams": 2,
    }
    with SessionLocal() as db:
        assert _ids(db, Skill, Skill.id) == {"python", "sql", "kubernetes"}
        assert _ids(db, JobRole, JobRole.id) == {"dev"}
        assert _ids(db, Tag, Tag.id) == {"remote"}

        alice = db.get_one(Person, (ORG_ID, "alice"))
        assert alice.manager_id == "bob"
        assert alice.vacations == [{"start": "2026-08-03", "end": "2026-08-14"}]
        assert alice.availability_windows == [
            {"start": "2026-09-01", "end": "2026-09-30", "ratio": 0.6}
        ]
        assert alice.preferences == ["python"]
        assert alice.growth_targets == ["sql"]
        assert db.get_one(Person, (ORG_ID, "bob")).manager_id is None
        assert _ids(
            db,
            PersonSkill,
            PersonSkill.person_id,
            PersonSkill.skill_id,
            PersonSkill.level,
        ) == {("alice", "python", 4.0), ("bob", "sql", 3.0)}
        assert _ids(db, PersonTag, PersonTag.person_id, PersonTag.tag_id) == {
            ("alice", "remote")
        }
        assert _ids(
            db,
            PersonAffinity,
            PersonAffinity.person_id,
            PersonAffinity.other_person_id,
            PersonAffinity.score,
        ) == {("alice", "bob", 2.0)}

        nova = db.get_one(Project, (ORG_ID, "nova"))
        assert nova.priority == "critical"
        assert (nova.start_window_start, nova.start_window_end) == (
            date(2026, 8, 3),
            date(2026, 8, 31),
        )
        assert _ids(db, ProjectExcludedTag, ProjectExcludedTag.tag_id) == {"remote"}
        assert _ids(
            db,
            PhaseSkillRequirement,
            PhaseSkillRequirement.project_id,
            PhaseSkillRequirement.phase_id,
            PhaseSkillRequirement.skill_id,
            PhaseSkillRequirement.position,
            PhaseSkillRequirement.max_people,
        ) == {
            ("atlas", "main", "python", 0, 1),
            ("atlas", "main", "kubernetes", 1, 1),
            ("atlas", "main-2", "python", 0, 1),
            ("atlas", "main-2", "kubernetes", 1, 1),
            ("orion", "main", "sql", 0, 3),
            ("nova", "design", "python", 0, 1),
            ("nova", "build", "sql", 0, 2),
            ("nova", "build", "python", 1, 1),
        }


def test_import_converts_pre_phases_records():
    _import()

    with SessionLocal() as db:
        assert _ids(
            db,
            ProjectPhase,
            ProjectPhase.project_id,
            ProjectPhase.id,
            ProjectPhase.position,
            ProjectPhase.start,
            ProjectPhase.end,
        ) == {
            ("atlas", "main", 0, date(2026, 7, 1), date(2026, 7, 31)),
            ("atlas", "main-2", 1, date(2026, 9, 1), date(2026, 9, 30)),
            ("orion", "main", 0, None, None),
            ("nova", "design", 0, date(2026, 8, 3), date(2026, 8, 28)),
            ("nova", "build", 1, date(2026, 8, 31), date(2026, 10, 30)),
        }
        unphased = db.get_one(Assignment, (ORG_ID, "a-unphased"))
        assert unphased.phase_id == "main"
        team = db.get_one(Team, (ORG_ID, "t-unphased"))
        assert [member["phase_id"] for member in team.members] == ["main"]
        assert [phase["phase_id"] for phase in team.coverage] == ["main"]
        assert team.created_at is not None


def test_report_lists_every_dropped_record_with_its_reason():
    report = _import()

    assert {
        (note.entity, note.organization_id, note.id, note.reason)
        for note in report.dropped
        if note.organization_id != GHOST_ORG_ID
    } == {
        ("people", str(ORG_ID), "carol", "role 'designer' is not in the roles catalog"),
        ("people", str(ORG_ID), "dave", "skills 'figma' are not in the skills catalog"),
        (
            "people",
            str(ORG_ID),
            "eve",
            "invalid record: seniority: Input should be 'junior', 'mid', 'senior' or 'lead'",
        ),
        (
            "people",
            str(ORG_ID),
            "frank",
            "invalid record: affinities.bob: Input should be less than or equal to 5",
        ),
        ("assignments", str(ORG_ID), "a-person-gone", "person 'carol' does not exist"),
        ("assignments", str(ORG_ID), "a-project-gone", "project 'gone' does not exist"),
        (
            "assignments",
            str(ORG_ID),
            "a-phase-gone",
            "phase 'qa' of project 'nova' does not exist",
        ),
        ("teams", str(ORG_ID), "t-project-gone", "project 'gone' does not exist"),
    }
    assert {
        (note.entity, note.id, note.reason)
        for note in report.dropped
        if note.organization_id == GHOST_ORG_ID
    } == {
        (entity, record_id, "organization does not exist")
        for entity, record_id in [
            ("skills", "python"),
            ("roles", "dev"),
            ("people", "ghost"),
            ("projects", "ghost-project"),
            ("assignments", "a-ghost"),
        ]
    }
    assert {(note.id, note.reason) for note in report.dropped_references} == {
        ("alice", "affinity with 'zed' who does not exist"),
        ("alice", "tag 'gone-tag' is not in the tags catalog"),
        ("bob", "manager 'nobody' does not exist"),
        ("nova", "excluded tag 'gone-tag' is not in the tags catalog"),
        ("alice", "skill 'python' is listed more than once"),
        ("alice", "tag 'remote' is listed more than once"),
        ("nova", "excluded tag 'remote' is listed more than once"),
    }
    assert {(note.id, note.reason) for note in report.created_skills} == {
        ("kubernetes", "required by project 'atlas' phase 'main'")
    }
    assert [(note.id, note.reason) for note in report.reversed_assignments] == [
        ("a-reversed", "end 2026-08-03 is before start 2026-08-28")
    ]
    with SessionLocal() as db:
        assert db.get(Assignment, (ORG_ID, "a-reversed")) is not None


def test_second_run_imports_nothing():
    _import()
    report = _import()

    assert sum(report.imported.values()) == 0
    assert dict(report.skipped) == {
        "skills": 2,
        "roles": 1,
        "tags": 1,
        "people": 2,
        "projects": 3,
        "assignments": 2,
        "teams": 2,
    }
    assert report.created_skills == []


def test_entities_limits_the_import_and_later_runs_see_earlier_groups():
    catalogs = _import(["skills", "roles", "tags"])

    assert set(catalogs.imported) == {"skills", "roles", "tags"}
    with SessionLocal() as db:
        assert _count(db, Person) == 0
        assert _count(db, Project) == 0

    rest = _import(["people", "projects", "assignments", "teams"])

    assert rest.imported["people"] == 2
    with SessionLocal() as db:
        assert _count(db, Assignment) == 2


def _run_script(*args: str) -> subprocess.CompletedProcess:
    # The subprocess inherits the test DATABASE_URL and JWT_SECRET from conftest.
    return subprocess.run(
        [
            sys.executable,
            "scripts/import_json_data.py",
            "--json-dir",
            str(JSON_DIR),
            *args,
        ],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
    )


@pytest.mark.commits
def test_script_dry_run_commits_nothing():
    result = _run_script("--dry-run")

    assert result.returncode == 0, result.stderr
    assert "Dry run: nothing committed." in result.stdout
    assert "Dropped records (13):" in result.stdout
    with SessionLocal() as db:
        assert _count(db, Skill) == 0
        assert _count(db, Person) == 0


@pytest.mark.commits
def test_script_commits_and_rejects_unknown_entity_groups():
    result = _run_script("--entities", "tags,skills")

    assert result.returncode == 0, result.stderr
    assert "Committed." in result.stdout
    with SessionLocal() as db:
        assert _ids(db, Skill, Skill.id) == {"python", "sql"}
        assert _ids(db, Tag, Tag.id) == {"remote"}
        assert _count(db, JobRole) == 0

    unknown = _run_script("--entities", "skills,widgets")

    assert unknown.returncode != 0
    assert "unknown entity groups widgets" in unknown.stderr
