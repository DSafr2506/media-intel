from datetime import datetime
from backend.app.catalog import MSK
from backend.service.catalog_window import catalog_event
from backend.service.overview import build_overview, OverviewPreferences
from backend.tests.test_overview import entry, AT


def test_catalog_excludes_other_years_past_and_unknown_dates():
    for changes in [
        dict(start="2025-12-10T12:00:00+03:00", end="2025-12-10T14:00:00+03:00"),
        dict(start="2027-01-01T10:00:00+03:00", end="2027-01-01T12:00:00+03:00"),
        dict(start=None, end=None),
        dict(start="2026-12-08T10:00:00+03:00", end="2026-12-08T12:00:00+03:00"),
    ]:
        assert not catalog_event(entry().model_copy(update=changes), AT)
    assert catalog_event(entry(), AT)


def test_year_boundary_uses_moscow_and_rolls_over_automatically():
    at = datetime.fromisoformat("2026-12-31T22:00:00+00:00")
    event = entry().model_copy(
        update={
            "start": "2027-01-02T10:00:00+03:00",
            "end": "2027-01-02T12:00:00+03:00",
        }
    )
    assert catalog_event(event, at)
    assert not catalog_event(event, datetime(2026, 12, 31, 23, tzinfo=MSK))


def test_overview_clips_periods_to_year_end():
    at = datetime(2026, 12, 28, 12, tzinfo=MSK)
    data = build_overview([], OverviewPreferences(), at)
    assert data["conferenceEnd"] == data["eventEnd"] == "2026-12-31"


def test_explicit_2027_year_includes_future_edition_before_new_year():
    event = entry().model_copy(
        update={
            "start": "2027-01-02T10:00:00+03:00",
            "end": "2027-01-02T12:00:00+03:00",
            "checkedAt": AT.isoformat(),
        }
    )
    assert catalog_event(event, AT, 2027)
    assert not catalog_event(entry(), AT, 2027)
    data = build_overview([event], OverviewPreferences(), AT, year=2027)
    assert data["year"] == 2027 and data["eventStart"] == "2027-01-01"
    assert data["eventEnd"] == "2027-01-14" and data["eventCount"] == 1
    assert not catalog_event(event, datetime(2027, 1, 3, tzinfo=MSK), 2027)
