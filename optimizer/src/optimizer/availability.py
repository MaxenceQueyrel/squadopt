from datetime import date, timedelta

from optimizer.models import AvailabilityWindow, DateRange, PersonInput


def base_availability_ratio(person: PersonInput) -> float:
    """Derives a person's base availability ratio from their weekly working pattern.

    Args:
        person: The person whose working_days_per_week sets the ratio.

    Returns:
        working_days_per_week / 5, capped at 1.0 so a pattern beyond a standard week
        never yields more than one full-time equivalent.
    """
    return min(person.working_days_per_week / 5, 1.0)


def effective_availability(
    person: PersonInput, date_range: DateRange | None, assignments: list[AvailabilityWindow] | None = None
) -> float:
    """Computes the person's availability ratio over a phase's calendar span.

    Each day's ratio is resolved as follows: a day inside person.vacations is 0;
    otherwise the day's capacity is the minimum ratio of the
    person.availability_windows covering it, or the base ratio from the working
    pattern when no window covers it, minus the summed ratios of the overlapping
    assignments, floored at 0.

    Args:
        person: The candidate person, with their working pattern, vacations and
            availability windows.
        date_range: The span to average over, e.g. a phase's date_range. None means no
            date constraint.
        assignments: The person's active project commitments, as date-ranged ratios of
            FTE, subtracted from the day's capacity on days no vacation covers.

    Returns:
        The day-weighted average of the daily ratios across date_range. If date_range
        is None, returns the base ratio from the working pattern.
    """
    if date_range is None:
        return base_availability_ratio(person)
    return _weighted_ratio_sum(person, date_range, assignments) / _days_in(date_range)


def daily_availability(
    person: PersonInput, date_range: DateRange, assignments: list[AvailabilityWindow] | None = None
) -> list[tuple[date, date, float]]:
    """Breaks a date range down into contiguous segments of constant availability ratio.

    Each day's ratio is resolved as follows: a day inside person.vacations is 0;
    otherwise the day's capacity is the minimum ratio of the
    person.availability_windows covering it, or the base ratio from the working
    pattern when no window covers it, minus the summed ratios of the overlapping
    assignments, floored at 0.

    Args:
        person: The candidate person, with their working pattern, vacations and
            availability windows.
        date_range: The date range to break down (e.g. a phase's date_range).
        assignments: The person's active project commitments, as date-ranged ratios of
            FTE, subtracted from the day's capacity on days no vacation covers.

    Returns:
        A list of (segment_start, segment_end, ratio) tuples, both bounds inclusive, that
        partition date_range with no gaps or overlaps, ordered chronologically.
    """
    return _segments(person, date_range, assignments)


def lowest_availability(
    person: PersonInput, date_range: DateRange | None, assignments: list[AvailabilityWindow] | None = None
) -> float:
    """Finds the person's lowest daily ratio over a date range, vacations aside.

    Each day's ratio is the minimum ratio of the person.availability_windows covering
    it, or the base ratio from the working pattern when no window covers it, minus the
    summed ratios of the overlapping assignments, floored at 0. Vacation days count as
    working days here; vacation_share accounts for them.

    Args:
        person: The candidate person, with their working pattern and availability windows.
        date_range: The span to inspect, e.g. a phase's date_range. None means no date
            constraint.
        assignments: The person's active project commitments, as date-ranged ratios of FTE.

    Returns:
        The minimum daily ratio across date_range. If date_range is None, returns the
        base ratio from the working pattern.
    """
    if date_range is None:
        return base_availability_ratio(person)
    return min(ratio for _, _, ratio, _ in _working_segments(person, date_range, assignments))


def vacation_share(
    person: PersonInput, date_range: DateRange | None, assignments: list[AvailabilityWindow] | None = None
) -> float:
    """Spreads the capacity the person's vacations remove from a date range evenly over it.

    Args:
        person: The candidate person, with their vacations.
        date_range: The span the vacations are spread over, e.g. a phase's date_range.
            None means no date constraint.
        assignments: The person's active project commitments, as date-ranged ratios of FTE.

    Returns:
        The day-weighted share of FTE lost to vacations: the sum, over vacation days in
        date_range, of the ratio the day would have had without the vacation, divided by
        the number of days in date_range. 0.0 if date_range is None. Together with
        lowest_availability's daily ratios, it gives back effective_availability: the
        mean of those ratios minus this share.
    """
    if date_range is None:
        return 0.0
    lost = sum(
        ((seg_end - seg_start).days + 1) * ratio
        for seg_start, seg_end, ratio, on_vacation in _working_segments(person, date_range, assignments)
        if on_vacation
    )
    return lost / _days_in(date_range)


def flat_availability(
    person: PersonInput, date_range: DateRange | None, assignments: list[AvailabilityWindow] | None = None
) -> float:
    """Computes the highest FTE the person can hold at a flat rate over a whole date range.

    A flat allocation must fit every day's commitments and availability windows, so it
    is capped by the lowest daily ratio; vacations are averaged instead, as if their
    lost capacity were a flat load over the range.

    Args:
        person: The candidate person, with their working pattern, vacations and
            availability windows.
        date_range: The scope's date range. None means no date constraint.
        assignments: The person's active project commitments, as date-ranged ratios of FTE.

    Returns:
        lowest_availability minus vacation_share over date_range, floored at 0.
    """
    return max(
        lowest_availability(person, date_range, assignments) - vacation_share(person, date_range, assignments), 0.0
    )


def _days_in(date_range: DateRange) -> int:
    return (date_range.end - date_range.start).days + 1


def _weighted_ratio_sum(
    person: PersonInput, date_range: DateRange, assignments: list[AvailabilityWindow] | None = None
) -> float:
    return sum(
        ((seg_end - seg_start).days + 1) * ratio
        for seg_start, seg_end, ratio in _segments(person, date_range, assignments)
    )


def _clip_to_range(date_range: DateRange, windows: list[AvailabilityWindow]) -> list[tuple[date, date, float]]:
    clipped = []
    for w in windows:
        start = max(date_range.start, w.start)
        end = min(date_range.end, w.end)
        if start <= end:
            clipped.append((start, end, w.ratio))
    return clipped


def _segments(
    person: PersonInput, date_range: DateRange, assignments: list[AvailabilityWindow] | None = None
) -> list[tuple[date, date, float]]:
    return [
        (seg_start, seg_end, 0.0 if on_vacation else ratio)
        for seg_start, seg_end, ratio, on_vacation in _working_segments(person, date_range, assignments)
    ]


def _working_segments(
    person: PersonInput, date_range: DateRange, assignments: list[AvailabilityWindow] | None = None
) -> list[tuple[date, date, float, bool]]:
    # (start, end, ratio ignoring vacations, whether a vacation covers the segment)
    base_ratio = base_availability_ratio(person)
    vacation_windows = [AvailabilityWindow(start=v.start, end=v.end, ratio=0.0) for v in person.vacations]
    clipped_vacations = _clip_to_range(date_range, vacation_windows)
    clipped_windows = _clip_to_range(date_range, person.availability_windows)
    clipped_assignments = _clip_to_range(date_range, assignments or [])

    if not clipped_vacations and not clipped_windows and not clipped_assignments:
        return [(date_range.start, date_range.end, base_ratio, False)]

    # Sweep line: collect exclusive upper boundaries so every segment between
    # consecutive boundaries is fully inside or fully outside each range.
    boundaries = {date_range.start, date_range.end + timedelta(days=1)}
    for start, end, _ in clipped_vacations + clipped_windows + clipped_assignments:
        boundaries.add(start)
        boundaries.add(end + timedelta(days=1))

    sorted_bounds = sorted(boundaries)
    segments = []
    for seg_start, seg_end_excl in zip(sorted_bounds, sorted_bounds[1:]):
        seg_end = seg_end_excl - timedelta(days=1)
        on_vacation = any(s <= seg_start and e >= seg_end for s, e, _ in clipped_vacations)
        active_windows = [ratio for s, e, ratio in clipped_windows if s <= seg_start and e >= seg_end]
        # A window sets the working pattern for its days; load already committed
        # elsewhere still comes out of it.
        capacity = min(active_windows) if active_windows else base_ratio
        active_assignments = [ratio for s, e, ratio in clipped_assignments if s <= seg_start and e >= seg_end]
        ratio = max(capacity - sum(active_assignments), 0.0)
        segments.append((seg_start, seg_end, ratio, on_vacation))

    return segments
