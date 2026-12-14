from datetime import datetime, date, timedelta
from backend.app.catalog import Entry, MSK
from backend.service.overview import (
    OverviewPreferences,
    add_months,
    build_overview,
    event_block,
)

AT = datetime(2026, 12, 9, 12, tzinfo=MSK)


def entry(id="event", days=1, **changes):
    start = AT + timedelta(days=days)
    return Entry.model_validate(
        dict(
            id=id,
            service="local",
            title="Проверенный ивент",
            eventType="meetup",
            city="moscow",
            address="Москва, улица 1",
            start=start.isoformat(),
            end=(start + timedelta(hours=2)).isoformat(),
            sourceUrl="https://example.org/event",
            sourceOfficial=True,
            checkedAt=AT.isoformat(),
            evidence={
                "date": "подтверждено",
                "location": "подтверждено",
                "status": "открыт",
            },
            status="active",
            **changes,
        )
    )


def test_rolling_months_and_calendar_edges():
    assert add_months(date(2026, 12, 9), 3) == date(2027, 3, 9)
    assert add_months(date(2027, 1, 31), 3) == date(2027, 4, 30)
    assert add_months(date(2023, 11, 30), 3) == date(2024, 2, 29)
    data = build_overview([], OverviewPreferences(), AT)
    assert data["conferenceEnd"] == "2026-12-31"
    assert data["eventEnd"] == "2026-12-22"


def test_periods_filters_ongoing_and_verification():
    items = [
        entry(),
        entry("boundary", 14),
        entry("conference", 10).model_copy(
            update={"service": "conference", "city": "spb"}
        ),
        entry("excluded-city").model_copy(update={"city": "spb"}),
        entry("pending").model_copy(update={"status": "pending"}),
        entry("demo").model_copy(update={"isDemo": True}),
        entry("cancelled").model_copy(update={"status": "cancelled"}),
        entry("undated").model_copy(update={"start": None, "end": None}),
        entry("stale").model_copy(
            update={"checkedAt": (AT - timedelta(days=4)).isoformat()}
        ),
        entry("ongoing", -1).model_copy(
            update={"end": (AT + timedelta(hours=1)).isoformat()}
        ),
        entry("past", -1),
    ]
    data = build_overview(items, OverviewPreferences(cities=["moscow"]), AT)
    assert [e["id"] for e in data["events"]] == ["ongoing", "event"]
    assert [e["id"] for e in data["conferences"]] == ["conference"]
    assert data["heldCount"] == 2 and data["undatedCount"] == 0
    assert (
        build_overview(items, OverviewPreferences(topics=["ai"]), AT)["eventCount"] == 0
    )


def test_atomic_message_parts_long_links_and_emoji():
    items = [
        entry(str(i)).model_copy(
            update={
                "title": str(i) + "🎉" * 175,
                "address": "🎉" * 220,
                "sourceUrl": "https://example.org/" + "a" * 1300,
                "registrationUrl": "https://example.org/" + "b" * 700,
            }
        )
        for i in range(10)
    ]
    data = build_overview(items, OverviewPreferences(), AT)
    assert len(data["parts"]) > 1
    for part in data["parts"]:
        assert len(part.encode("utf-16-le")) // 2 < 4096
    for item in items:
        assert sum(event_block(item) in part for part in data["parts"]) == 1
    block = event_block(
        items[0].model_copy(update={"sourceUrl": "https://example.org/" + "a" * 2000})
    )
    assert "ссылка доступна в карточке" in block
    assert "a" * 2000 not in block
