"""Waits until the database accepts connections, or until it is migrated.

The Helm chart runs it as an init container: the migration Job waits for the
database, which the same release may still be creating, and the backend pods wait
for the Job with --migrated. It never gives up, so the pods recover by themselves
once the database or the migration is fixed. It only reads the database.

Usage:
    uv run python scripts/wait_for_db.py [--migrated]
"""

import argparse
import time
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import NullPool, create_engine
from sqlalchemy.exc import OperationalError

from api.core.config import get_configs
from api.db.migrations import is_migrated

ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"
POLL_SECONDS = 2


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--migrated",
        action="store_true",
        help="also wait until no migration of this version is pending",
    )
    args = parser.parse_args()

    script = ScriptDirectory.from_config(Config(ALEMBIC_INI))
    engine = create_engine(
        get_configs().database_url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 5},
    )
    while True:
        try:
            with engine.connect() as connection:
                if not args.migrated or is_migrated(connection, script):
                    break
            print("Waiting for the migrations to be applied", flush=True)
        except OperationalError as error:
            print(f"Waiting for the database: {error.orig}", flush=True)
        time.sleep(POLL_SECONDS)
    print("Database ready", flush=True)


if __name__ == "__main__":
    main()
