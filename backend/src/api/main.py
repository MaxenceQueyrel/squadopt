from importlib.metadata import version

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.core.config import get_configs
from api.db.session import get_db
from api.v1.router import router as v1_router

settings = get_configs()

app = FastAPI(
    title="SquadOpt API",
    version=version("squadopt-api"),
    description="Team management with Operations Research optimization",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(v1_router, prefix="/api/v1")


@app.get("/health", tags=["health"])
def health_check():
    return {"status": "ok"}


@app.get("/ready", tags=["health"])
def readiness_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        # The exception text can carry the connection string, so it stays out
        # of the response.
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    return {"status": "ok"}
