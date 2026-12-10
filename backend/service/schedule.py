"""Weekly collection uses Moscow time, independent of host timezone."""

from datetime import datetime, time, timedelta
from backend.app.catalog import MSK


def next_collection(at, weekday=5, hour=9):
    local = at.astimezone(MSK)
    day = local.date() + timedelta(days=(weekday - local.weekday()) % 7)
    result = datetime.combine(day, time(hour), MSK)
    if result <= local:
        result += timedelta(days=7)
    return result
