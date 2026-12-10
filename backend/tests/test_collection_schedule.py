from datetime import datetime
from backend.app.catalog import MSK
from backend.service.schedule import next_collection


def test_weekend_schedule_before_and_after_boundary():
    assert next_collection(datetime(2026, 12, 10, 15, tzinfo=MSK)) == datetime(
        2026, 12, 12, 9, tzinfo=MSK
    )
    assert next_collection(datetime(2026, 12, 12, 8, 59, tzinfo=MSK)) == datetime(
        2026, 12, 12, 9, tzinfo=MSK
    )
    assert next_collection(datetime(2026, 12, 12, 9, tzinfo=MSK)) == datetime(
        2026, 12, 19, 9, tzinfo=MSK
    )
    assert next_collection(datetime(2026, 12, 13, 10, tzinfo=MSK)) == datetime(
        2026, 12, 19, 9, tzinfo=MSK
    )
