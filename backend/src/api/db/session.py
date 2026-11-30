from collections.abc import Generator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from api.core.config import get_configs

settings = get_configs()

# Sync engine to match the existing sync `def` handlers in v1/*.py (FastAPI
# already runs those in a threadpool) — no async session needed.
engine = create_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db() -> Generator[Session]:
    """Yields a SQLAlchemy session scoped to a single request.

    Use as a FastAPI `Depends()` in route handlers that need auth-schema access.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_transaction(db: Session = Depends(get_db)) -> Generator[Session]:
    """Yields the request's session and commits it once the handler returns.

    Shares the session of `get_db`, so the organization membership check and the
    handler's reads and writes run in one transaction. If the handler raises, the
    commit is skipped and closing the session rolls the transaction back.

    Declare it through `Transaction`, whose function scope runs the commit before
    the response is sent: with the default request scope a client could get its
    201 before the row is visible, or a failed commit after its 201.
    """
    yield db
    db.commit()


Transaction = Annotated[Session, Depends(get_transaction, scope="function")]
