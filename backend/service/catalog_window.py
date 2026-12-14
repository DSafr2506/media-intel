"""The active catalog contains only unfinished events starting in the configured calendar year."""

from backend.app.catalog import MSK, parse_time


def catalog_event(entry, at, year=None):
    if not entry.start or not entry.end:
        return False
    start = parse_time(entry.start)
    return (start.year if entry.eventZone else start.astimezone(MSK).year) == (
        year if year is not None else at.astimezone(MSK).year
    ) and parse_time(entry.end) > at
