import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.db import business
from api.db.rows import assignment_row
from api.db.session import Transaction
from api.models.assignment import Assignment


class AssignmentRepository:
    """Reads and writes an organization's assignments.

    Keeps `FileRepository`'s interface, on the request's session. Writes flush
    and never commit: the `Transaction` dependency commits once the handler
    returns.
    """

    def __init__(self, db: Session):
        self._db = db

    def _to_model(self, row: business.Assignment) -> Assignment:
        return Assignment(
            id=row.id,
            organization_id=str(row.organization_id),
            person_id=row.person_id,
            project_id=row.project_id,
            phase_id=row.phase_id,
            ratio=row.ratio,
            start=row.start,
            end=row.end,
        )

    def _row(self, id: str, organization_id: str) -> business.Assignment | None:
        return self._db.get(business.Assignment, (uuid.UUID(organization_id), id))

    def lock(self, organization_id: str) -> None:
        """Waits for, then holds until the transaction ends, the organization's assignment lock.

        Take it before reading the assignments an over-allocation check runs on,
        so concurrent writers of the same organization check one after another.
        """
        # pg_advisory_xact_lock takes a bigint key: the UUID's first 8 bytes.
        key = int.from_bytes(uuid.UUID(organization_id).bytes[:8], signed=True)
        self._db.execute(select(func.pg_advisory_xact_lock(key)))

    def list(self, organization_id: str) -> list[Assignment]:
        rows = self._db.scalars(
            select(business.Assignment)
            .where(business.Assignment.organization_id == uuid.UUID(organization_id))
            .order_by(business.Assignment.start, business.Assignment.id)
        )
        return [self._to_model(row) for row in rows]

    def get(self, id: str, organization_id: str) -> Assignment | None:
        row = self._row(id, organization_id)
        return self._to_model(row) if row else None

    def create(self, data: dict, organization_id: str) -> Assignment:
        assignment = Assignment.model_validate(
            {
                **data,
                "id": data.get("id") or str(uuid.uuid4()),
                "organization_id": organization_id,
            }
        )
        self._db.add(assignment_row(assignment))
        self._db.flush()
        return assignment

    def update(self, id: str, data: dict, organization_id: str) -> Assignment | None:
        row = self._row(id, organization_id)
        if row is None:
            return None
        assignment = Assignment.model_validate(
            {**data, "id": id, "organization_id": organization_id}
        )
        row.person_id = assignment.person_id
        row.project_id = assignment.project_id
        row.phase_id = assignment.phase_id
        row.ratio = assignment.ratio
        row.start = assignment.start
        row.end = assignment.end
        self._db.flush()
        return assignment

    def delete(self, id: str, organization_id: str) -> bool:
        row = self._row(id, organization_id)
        if row is None:
            return False
        self._db.delete(row)
        self._db.flush()
        return True


def get_assignment_repo(db: Transaction) -> AssignmentRepository:
    """Builds the assignments repository on the request's transaction."""
    return AssignmentRepository(db)
