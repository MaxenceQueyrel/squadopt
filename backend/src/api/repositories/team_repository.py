import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from api.db import business
from api.db.rows import team_row
from api.db.session import Transaction
from api.models.team import Team


class TeamRepository:
    """Reads and writes an organization's saved teams.

    Keeps `FileRepository`'s interface, on the request's session. Writes flush
    and never commit: the `Transaction` dependency commits once the handler
    returns. Teams list oldest first, as they were saved.
    """

    def __init__(self, db: Session):
        self._db = db

    def _to_model(self, row: business.Team) -> Team:
        return Team(
            id=row.id,
            organization_id=str(row.organization_id),
            project_id=row.project_id,
            members=row.members,
            is_optimized=row.is_optimized,
            optimization_score=row.optimization_score,
            optimization_max_score=row.optimization_max_score,
            coverage=row.coverage,
            fully_covered=row.fully_covered,
            created_at=row.created_at,
            start_date=row.start_date,
        )

    def list(self, organization_id: str) -> list[Team]:
        rows = self._db.scalars(
            select(business.Team)
            .where(business.Team.organization_id == uuid.UUID(organization_id))
            .order_by(business.Team.created_at.asc().nulls_first(), business.Team.id)
        )
        return [self._to_model(row) for row in rows]

    def get(self, id: str, organization_id: str) -> Team | None:
        row = self._db.get(business.Team, (uuid.UUID(organization_id), id))
        return self._to_model(row) if row else None

    def create(self, data: dict, organization_id: str) -> Team:
        team = Team.model_validate(
            {
                **data,
                "id": data.get("id") or str(uuid.uuid4()),
                "organization_id": organization_id,
            }
        )
        self._db.add(team_row(team))
        self._db.flush()
        return team

    def delete(self, id: str, organization_id: str) -> bool:
        row = self._db.get(business.Team, (uuid.UUID(organization_id), id))
        if row is None:
            return False
        self._db.delete(row)
        self._db.flush()
        return True

    def delete_with_member(self, person_id: str, organization_id: str) -> None:
        self._db.execute(
            delete(business.Team).where(
                business.Team.organization_id == uuid.UUID(organization_id),
                business.Team.members.contains([{"person_id": person_id}]),
            )
        )


def get_team_repo(db: Transaction) -> TeamRepository:
    """Builds the saved-teams repository on the request's transaction."""
    return TeamRepository(db)
