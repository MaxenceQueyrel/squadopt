import csv
import io
import json
from typing import Any

from pydantic import ValidationError

from api.models.project import Project, ProjectCreate

LEGACY_PHASE_ID = "main"

_JSON_FIELDS = (
    "phases",
    "start_window",
    "excluded_tags",
)
FIELDNAMES = (
    "id",
    "name",
    "description",
    "priority",
    "completed_at",
    *_JSON_FIELDS,
)


def legacy_phases(
    skill_requirements: list[dict[str, Any]], date_ranges: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Converts a pre-phases project's top-level staffing needs into phases.

    Each date range becomes one phase with the same skill requirements, with
    ids `main`, `main-2`, `main-3`, ... in range order. A project without date
    ranges becomes a single undated `main` phase.

    Args:
        skill_requirements: The legacy top-level skill requirements, as JSON.
        date_ranges: The legacy top-level date ranges, as JSON.

    Returns:
        The phases, as JSON, ready for `ProjectPhase` validation.
    """
    if not date_ranges:
        return [
            {
                "id": LEGACY_PHASE_ID,
                "skill_requirements": skill_requirements,
                "date_range": None,
            }
        ]
    return [
        {
            "id": LEGACY_PHASE_ID if index == 1 else f"{LEGACY_PHASE_ID}-{index}",
            "skill_requirements": skill_requirements,
            "date_range": date_range,
        }
        for index, date_range in enumerate(date_ranges, start=1)
    ]


class ProjectCsvRowError(ValueError):
    """Raised when a CSV row cannot be decoded into a project."""

    def __init__(self, row_number: int, message: str):
        super().__init__(f"Row {row_number}: {message}")


def encode_projects_csv(projects: list[Project]) -> str:
    """Encodes projects as CSV text.

    Scalar `ProjectBase` fields become plain columns; `phases`,
    `start_window` and `excluded_tags` are each JSON-encoded into a single
    cell, so each phase's skill requirements carry their `min_level`, `fte`
    and `max_people`. An open project's `completed_at` is written as an empty
    cell, and a project without a start window gets `null` in `start_window`.

    Args:
        projects: Projects to encode.

    Returns:
        CSV text (including header row) that `decode_projects_csv` can parse back.
    """
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=FIELDNAMES)
    writer.writeheader()
    for project in projects:
        dumped = project.model_dump(mode="json")
        writer.writerow(
            {
                field: json.dumps(dumped[field])
                if field in _JSON_FIELDS
                else dumped[field]
                for field in FIELDNAMES
            }
        )
    return buffer.getvalue()


def decode_projects_csv(content: str) -> list[tuple[str, ProjectCreate]]:
    """Decodes CSV text produced by `encode_projects_csv` into projects.

    Args:
        content: CSV text with the schema written by `encode_projects_csv`. The
            `completed_at`, `start_window` and `excluded_tags` columns may be
            absent, as in exports made before they existed; an empty or
            missing `completed_at` imports as an open project, an empty,
            `null` or missing `start_window` as a project without a start
            window, and an empty or missing `excluded_tags` as a project that
            excludes no tags.
            A legacy export's `skill_requirements` and `date_ranges` columns
            become the phases of a row whose `phases` cell is empty, as
            `legacy_phases` builds them.

    Returns:
        A list of (project id, ProjectCreate) pairs, in row order.

    Raises:
        ProjectCsvRowError: If a row is missing a column, has a malformed JSON
            cell, or fails `ProjectCreate` validation (e.g. a phase without
            skill requirements, an off-grid `fte`, bad `DateRange`).
    """
    reader = csv.DictReader(io.StringIO(content))
    projects: list[tuple[str, ProjectCreate]] = []
    for row_number, row in enumerate(reader, start=2):
        try:
            project_id = row["id"]
            data: dict[str, Any] = {
                field: json.loads(row[field]) if field in _JSON_FIELDS else row[field]
                for field in FIELDNAMES
                if field not in ("id", "completed_at", "start_window", "excluded_tags")
            }
            data["start_window"] = json.loads(row.get("start_window") or "null")
            data["excluded_tags"] = json.loads(row.get("excluded_tags") or "[]")
            if not data["phases"] and "skill_requirements" in row:
                data["phases"] = legacy_phases(
                    json.loads(row["skill_requirements"]),
                    json.loads(row.get("date_ranges") or "[]"),
                )
        except KeyError as exc:
            raise ProjectCsvRowError(row_number, f"missing column {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ProjectCsvRowError(row_number, f"malformed JSON cell: {exc}") from exc

        data["completed_at"] = row.get("completed_at") or None
        try:
            project = ProjectCreate.model_validate(data)
        except ValidationError as exc:
            raise ProjectCsvRowError(row_number, str(exc)) from exc
        projects.append((project_id, project))
    return projects
