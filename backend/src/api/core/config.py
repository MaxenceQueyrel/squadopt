from typing import Self

from pydantic import NonNegativeFloat, PositiveFloat, model_validator
from pydantic_settings import BaseSettings

DEFAULT_JWT_SECRET = "change-me"


class Settings(BaseSettings):
    cors_origins: str = "http://localhost:3000"
    debug: bool = False
    database_url: str = (
        "postgresql+psycopg://team_manager:team_manager@localhost:5432/team_manager"
    )
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_access_ttl_minutes: int = 15
    refresh_ttl_days: int = 30
    solver_time_limit_seconds: PositiveFloat = 10
    solver_start_scan_budget_seconds: NonNegativeFloat = 60

    # hide_input_in_errors: a validation error must not echo DATABASE_URL or
    # JWT_SECRET into the logs.
    model_config = {"env_file": ".env", "extra": "ignore", "hide_input_in_errors": True}

    @model_validator(mode="after")
    def _require_jwt_secret_outside_debug(self) -> Self:
        if not self.debug and self.jwt_secret == DEFAULT_JWT_SECRET:
            raise ValueError(
                "JWT_SECRET is still the default 'change-me'. Set JWT_SECRET to a "
                "random secret (e.g. `openssl rand -hex 32`), or DEBUG=true for "
                "local development."
            )
        return self


def get_configs() -> Settings:
    return Settings()
