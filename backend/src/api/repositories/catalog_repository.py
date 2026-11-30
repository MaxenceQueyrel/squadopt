import uuid
from typing import Generic, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.db import business
from api.db.session import Transaction
from api.models.role import Role
from api.models.skill import Skill
from api.models.tag import Tag

T = TypeVar("T", Skill, Role, Tag)
CatalogRow = business.Skill | business.JobRole | business.Tag


class CatalogRepository(Generic[T]):
    """Reads and writes one organization-scoped catalog (skills, roles or tags).

    Keeps `FileRepository`'s interface, on the request's session. Every write
    flushes, so a constraint violation raises `IntegrityError` at the call site,
    where the handler maps it to an HTTP error. Nothing is committed here: the
    `Transaction` dependency commits once the handler returns.
    """

    def __init__(self, db: Session, row_type: type[CatalogRow], model: type[T]):
        self._db = db
        self._row_type = row_type
        self._model = model

    def _to_model(self, row: CatalogRow) -> T:
        return self._model(
            id=row.id,
            description=row.description,
            organization_id=str(row.organization_id),
        )

    def _row(self, id: str, organization_id: str) -> CatalogRow | None:
        return self._db.get(self._row_type, (uuid.UUID(organization_id), id))

    def list(self, organization_id: str) -> list[T]:
        rows = self._db.scalars(
            select(self._row_type)
            .where(self._row_type.organization_id == uuid.UUID(organization_id))
            .order_by(self._row_type.id)
        )
        return [self._to_model(row) for row in rows]

    def get(self, id: str, organization_id: str) -> T | None:
        row = self._row(id, organization_id)
        return self._to_model(row) if row else None

    def create(self, data: dict, organization_id: str) -> T:
        row = self._row_type(
            organization_id=uuid.UUID(organization_id),
            id=data["id"],
            description=data["description"],
        )
        self._db.add(row)
        self._db.flush()
        return self._to_model(row)

    def update(self, id: str, data: dict, organization_id: str) -> T | None:
        row = self._row(id, organization_id)
        if row is None:
            return None
        row.description = data["description"]
        self._db.flush()
        return self._to_model(row)

    def delete(self, id: str, organization_id: str) -> bool:
        row = self._row(id, organization_id)
        if row is None:
            return False
        self._db.delete(row)
        self._db.flush()
        return True


def get_skill_repo(db: Transaction) -> CatalogRepository[Skill]:
    """Builds the skills catalog repository on the request's transaction."""
    return CatalogRepository(db, business.Skill, Skill)


def get_role_repo(db: Transaction) -> CatalogRepository[Role]:
    """Builds the roles catalog repository on the request's transaction."""
    return CatalogRepository(db, business.JobRole, Role)


def get_tag_repo(db: Transaction) -> CatalogRepository[Tag]:
    """Builds the tags catalog repository on the request's transaction."""
    return CatalogRepository(db, business.Tag, Tag)
