from datetime import datetime
import pytest
from backend.app.catalog import MSK, verification
from backend.app.collector import SourceSpec
from backend.service.organizers import extract_organizer

AT = datetime(2026, 12, 10, 12, tzinfo=MSK)
PAGE = """<h1>ИTM ИИ 2027</h1><p>11-12 февраля 2027</p><p>Москва, Проспект мира, 150, Конгресс-центр гостиницы Космос</p><a>РЕГИСТРАЦИЯ</a><p>Практическое внедрение и использование медицинских программ, использующих методы Искусственного Интеллекта и аналитики больших данных. ИНФОГРАФИКА</p>"""


def test_organizer_extracts_dates_address_and_description_from_document():
    entry = extract_organizer(
        PAGE,
        SourceSpec(url="https://itm-ai.ru/", official=True, service="conference"),
        AT,
    )[0]
    assert entry.start == "2027-02-11T00:00:00+03:00"
    assert entry.end == "2027-02-13T00:00:00+03:00" and entry.allDay
    assert "150" in entry.address and "медицинских программ" in entry.description
    assert verification(entry, AT)[0] == "verified"
    moved = extract_organizer(
        PAGE.replace("11-12 февраля", "14-15 февраля"),
        SourceSpec(url="https://itm-ai.ru/", official=True),
        AT,
    )[0]
    assert moved.start.startswith("2027-02-14") and moved.id == entry.id
    edition = extract_organizer(
        PAGE.replace("2027", "2028"),
        SourceSpec(url="https://itm-ai.ru/", official=True),
        AT,
    )[0]
    assert edition.id != entry.id


@pytest.mark.parametrize(
    "content",
    [
        PAGE.replace("11-12 февраля 2027", "Дата уточняется"),
        PAGE.replace(
            "Москва, Проспект мира, 150, Конгресс-центр гостиницы Космос",
            "Площадка уточняется",
        ),
        PAGE.replace("РЕГИСТРАЦИЯ", "Закрыто"),
        PAGE.replace("11-12 февраля 2027", "11-12 февраля 2026"),
    ],
)
def test_missing_or_conflicting_proof_never_publishes(content):
    assert (
        extract_organizer(
            content, SourceSpec(url="https://itm-ai.ru/", official=True), AT
        )
        == []
    )


def test_unapproved_source_and_hidden_script_are_not_proof():
    assert (
        extract_organizer(
            PAGE, SourceSpec(url="https://itm-ai.ru/", official=False), AT
        )
        == []
    )
    assert (
        extract_organizer(
            "<script>" + PAGE + "</script>",
            SourceSpec(url="https://itm-ai.ru/", official=True),
            AT,
        )
        == []
    )
