"""One-off CLI to copy the JSON business data in DATA_DIR into Postgres.

Runs in one transaction and only reads the JSON files. Rows that already exist
are skipped, so running it again is safe; each cutover can import its own
entity groups with --entities. Groups must be imported in foreign-key order
(skills, roles, tags, people, projects, assignments, teams), across runs too:
references are checked against what is already in the database.

Usage:
    uv run python scripts/import_json_data.py [--data-dir DIR]
        [--entities skills,roles,tags] [--dry-run]
"""

import argparse
from pathlib import Path

from api.core.config import get_configs
from api.db.json_import import ENTITY_GROUPS, import_json_data
from api.db.session import SessionLocal


def _entities(value: str) -> list[str]:
    entities = [entity.strip() for entity in value.split(",") if entity.strip()]
    unknown = [entity for entity in entities if entity not in ENTITY_GROUPS]
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unknown entity groups {', '.join(unknown)}; "
            f"choose among {','.join(ENTITY_GROUPS)}"
        )
    return [entity for entity in ENTITY_GROUPS if entity in entities]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=get_configs().data_dir,
        help="directory holding the <entity>.json files (default: DATA_DIR)",
    )
    parser.add_argument(
        "--entities",
        type=_entities,
        default=list(ENTITY_GROUPS),
        help=f"comma-separated entity groups to import (default: {','.join(ENTITY_GROUPS)})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and print the report, then roll back",
    )
    args = parser.parse_args()

    with SessionLocal() as db:
        report = import_json_data(db, args.data_dir, args.entities)
        if args.dry_run:
            db.rollback()
        else:
            db.commit()

    print(report.format(args.entities))
    print()
    print("Dry run: nothing committed." if args.dry_run else "Committed.")


if __name__ == "__main__":
    main()
