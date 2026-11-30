import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from api.db import business
from api.db.rows import person_link_rows, person_row
from api.db.session import Transaction
from api.models.person import Person


class PersonRepository:
    """Reads and writes an organization's people and their skill, tag and affinity links.

    Keeps `FileRepository`'s interface, on the request's session. Writes flush
    and never commit: the `Transaction` dependency commits once the handler
    returns. A person's skill descriptions come from the skills catalog.
    """

    def __init__(self, db: Session):
        self._db = db

    def _to_models(
        self, rows: list[business.Person], organization_id: str
    ) -> list[Person]:
        org = uuid.UUID(organization_id)
        person_ids = [row.id for row in rows]
        descriptions = {
            skill_id: description
            for skill_id, description in self._db.execute(
                select(business.Skill.id, business.Skill.description).where(
                    business.Skill.organization_id == org
                )
            ).tuples()
        }
        skills: dict[str, list[dict]] = {}
        for link in self._db.scalars(
            select(business.PersonSkill)
            .where(
                business.PersonSkill.organization_id == org,
                business.PersonSkill.person_id.in_(person_ids),
            )
            .order_by(business.PersonSkill.skill_id)
        ):
            skills.setdefault(link.person_id, []).append(
                {
                    "id": link.skill_id,
                    "description": descriptions[link.skill_id],
                    "level": link.level,
                }
            )
        tags: dict[str, list[str]] = {}
        for link in self._db.scalars(
            select(business.PersonTag)
            .where(
                business.PersonTag.organization_id == org,
                business.PersonTag.person_id.in_(person_ids),
            )
            .order_by(business.PersonTag.tag_id)
        ):
            tags.setdefault(link.person_id, []).append(link.tag_id)
        affinities: dict[str, dict[str, float]] = {}
        for link in self._db.scalars(
            select(business.PersonAffinity)
            .where(
                business.PersonAffinity.organization_id == org,
                business.PersonAffinity.person_id.in_(person_ids),
            )
            .order_by(business.PersonAffinity.other_person_id)
        ):
            affinities.setdefault(link.person_id, {})[link.other_person_id] = link.score
        return [
            Person(
                id=row.id,
                organization_id=organization_id,
                name=row.name,
                role=row.role_id,
                seniority=row.seniority,
                working_days_per_week=row.working_days_per_week,
                manager_id=row.manager_id,
                skills=skills.get(row.id, []),
                vacations=row.vacations,
                availability_windows=row.availability_windows,
                preferences=row.preferences,
                growth_targets=row.growth_targets,
                affinities=affinities.get(row.id, {}),
                tags=tags.get(row.id, []),
            )
            for row in rows
        ]

    def _row(self, id: str, organization_id: str) -> business.Person | None:
        return self._db.get(business.Person, (uuid.UUID(organization_id), id))

    def ids(self, organization_id: str) -> set[str]:
        return set(
            self._db.scalars(
                select(business.Person.id).where(
                    business.Person.organization_id == uuid.UUID(organization_id)
                )
            )
        )

    def get(self, id: str, organization_id: str) -> Person | None:
        row = self._row(id, organization_id)
        return self._to_models([row], organization_id)[0] if row else None

    def create(self, data: dict, organization_id: str) -> Person:
        return self.create_many([data], organization_id)[0]

    def create_many(self, records: list[dict], organization_id: str) -> list[Person]:
        """Inserts several people, whose managers and affinities may point at each other.

        Args:
            records: The people's fields; a record without an `id` gets a new one.
            organization_id: The active organization.

        Returns:
            The created people, in record order.
        """
        people = [
            Person.model_validate(
                {
                    **data,
                    "id": data.get("id") or str(uuid.uuid4()),
                    "organization_id": organization_id,
                }
            )
            for data in records
        ]
        # Managers are set once every row exists, since a manager may come later
        # in the batch.
        rows = [person_row(person) for person in people]
        for row in rows:
            row.manager_id = None
        self._db.add_all(rows)
        self._db.flush()
        for row, person in zip(rows, people, strict=True):
            row.manager_id = person.manager_id
            self._db.add_all(person_link_rows(person))
        self._db.flush()
        return self._to_models(rows, organization_id)

    def list(self, organization_id: str) -> list[Person]:
        rows = self._db.scalars(
            select(business.Person)
            .where(business.Person.organization_id == uuid.UUID(organization_id))
            .order_by(business.Person.name, business.Person.id)
        )
        return self._to_models(list(rows), organization_id)

    def update(self, id: str, data: dict, organization_id: str) -> Person | None:
        row = self._row(id, organization_id)
        if row is None:
            return None
        person = Person.model_validate(
            {**data, "id": id, "organization_id": organization_id}
        )
        replacement = person_row(person)
        for column in (
            "name",
            "role_id",
            "seniority",
            "working_days_per_week",
            "manager_id",
            "vacations",
            "availability_windows",
            "preferences",
            "growth_targets",
        ):
            setattr(row, column, getattr(replacement, column))
        org = uuid.UUID(organization_id)
        for link in (
            business.PersonSkill,
            business.PersonTag,
            business.PersonAffinity,
        ):
            self._db.execute(
                delete(link).where(link.organization_id == org, link.person_id == id)
            )
        self._db.add_all(person_link_rows(person))
        self._db.flush()
        return self._to_models([row], organization_id)[0]

    def delete(self, id: str, organization_id: str) -> bool:
        row = self._row(id, organization_id)
        if row is None:
            return False
        self._db.delete(row)
        self._db.flush()
        return True


def get_person_repo(db: Transaction) -> PersonRepository:
    """Builds the people repository on the request's transaction."""
    return PersonRepository(db)
