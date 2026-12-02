from optimizer.availability import flat_availability
from optimizer.grid import floor_to_grid
from optimizer.models import PersonInput, ProjectPhase


def feasible_people(phase: ProjectPhase, people: list[PersonInput]) -> list[PersonInput]:
    """Returns the people eligible for the phase: able to hold at least one allocation step flat over it."""
    return [p for p in people if floor_to_grid(flat_availability(p, phase.date_range, p.assignments)) > 0]
