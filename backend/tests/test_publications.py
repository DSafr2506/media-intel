from datetime import date

import pytest
from fastapi import HTTPException

from backend.service.config import Config
from backend.service.publications import Publication, periods, publication
from backend.tests.test_overview import AT, entry
from backend.tests.test_service import service as service_fixture  # noqa: F401

CONFIG = Config(catalog_year=2026)
CHOICE = Publication(
    service="local",
    start="2026-12-10",
    end="2026-12-11",
    ids=["event"],
    verifiedOnly=True,
)


def test_periods_and_template(monkeypatch):
    assert periods(AT, 2027) == dict(
        start=date(2027, 1, 1),
        conference=date(2027, 3, 31),
        local=date(2027, 1, 14),
        limit=date(2027, 12, 31),
    )
    monkeypatch.setattr(
        "backend.service.publications.public_brief",
        lambda *args: dict(aiDescription="Обсудят управление проектами."),
    )
    items = [
        entry("other", days=2).model_copy(update={"title": "Другая встреча"}),
        entry(),
        entry("hidden", days=1).model_copy(update={"title": "Скрытая встреча"}),
    ]
    draft = publication(
        CONFIG, None, items, CHOICE.model_copy(update={"ids": ["other", "event"]}), AT
    )
    (text,) = draft["parts"]
    assert draft["summaryCount"] == draft["count"] == 2
    assert "Ивенты" in text and "Конференции" not in text
    assert text.index("1. Проверенный") < text.index("2. Другая")
    assert "Скрытая" not in text and "127.0.0.1" not in text
    assert text.count("Обсудят управление проектами.") == 2
    assert "Информация проверена на 09.12.2026" in text


@pytest.mark.parametrize(
    "changes",
    [
        dict(status="cancelled"),
        dict(status="disputed"),
        dict(status="pending"),
        dict(isDemo=True),
        dict(service="conference"),
        dict(checkedAt="2026-12-01T10:00:00+03:00"),
        dict(id="other"),
        dict(start="2026-12-12T00:00:00+03:00", end="2026-12-13T00:00:00+03:00"),
    ],
)
def test_recheck_before_copy(changes):
    with pytest.raises(HTTPException) as exc:
        publication(CONFIG, None, [entry().model_copy(update=changes)], CHOICE, AT)
    assert exc.value.status_code == 409


def test_local_days_and_long_messages():
    items = [
        entry(str(i)).model_copy(
            update={
                "eventZone": "Asia/Singapore",
                "service": "conference",
                "title": f"Summit #{i:03d}",
                "allDay": True,
                "start": "2026-12-10T00:00:00+08:00",
                "end": "2026-12-12T00:00:00+08:00",
            }
        )
        for i in range(60)
    ]
    choice = CHOICE.model_copy(
        update={
            "service": "conference",
            "ids": [e.id for e in items],
            "start": date(2026, 12, 11),
        }
    )
    draft = publication(CONFIG, None, items, choice, AT)
    assert len(draft["parts"]) > 1
    assert all(len(p.encode("utf-16-le")) // 2 <= 4000 for p in draft["parts"])
    assert all(sum(e.title in p for p in draft["parts"]) == 1 for e in items)
    with pytest.raises(HTTPException):
        publication(
            CONFIG,
            None,
            items,
            choice.model_copy(
                update={"start": date(2026, 12, 12), "end": date(2026, 12, 12)}
            ),
            AT,
        )


def test_private_endpoint(service_fixture, monkeypatch):  # noqa: F811
    client, db, _, _, config = service_fixture
    from datetime import datetime, timezone

    at = datetime(config.catalog_year, 12, 9, 10, tzinfo=timezone.utc)
    monkeypatch.setattr("backend.service.api.now", lambda: at)
    monkeypatch.setattr("backend.service.planning.now", lambda: at)
    e = entry()
    e.start = e.start.replace("2026", str(config.catalog_year))
    e.end = e.end.replace("2026", str(config.catalog_year))
    e.checkedAt = at.isoformat()
    db.put("entries", e.id, e.model_dump())
    path = "/api/me/publication"
    body = CHOICE.model_dump(mode="json")
    for field in ("start", "end"):
        body[field] = body[field].replace("2026", str(config.catalog_year))
    assert client.post(path, json=body).status_code == 200
    assert client.post(path, json={**body, "ids": []}).status_code == 422
    assert (
        client.post(path, json={**body, "ids": ["event", "event"]}).status_code == 422
    )
    assert client.post(path, json={**body, "note": "private"}).status_code == 422
    from backend.service.publication_options import library

    options = {k: v for k, v in body.items() if k not in ("ids", "opening", "closing")}
    template = dict(name="Новости", period="week", options=options)
    saved = client.post(path + "/templates", json=template).json()["templates"][0]
    assert client.post(path + "/templates", json=template).status_code == 409
    assert client.get(path).json()["templates"] == [saved]
    assert client.delete(path + "/templates/" + saved["id"]).json()["templates"] == []
    selection = path + "/selection"
    for extra in (dict(order="popular"), dict(newOnly=True)):
        assert client.post(selection, json={**options, **extra}).status_code == 200
    signature = client.post(path, json=body).json()["signature"]
    record = dict(choice=body, signature=signature)
    history = path + "/history"
    for published in (False, False, True, False):
        rows = client.post(history, json={**record, "published": published}).json()[
            "history"
        ]
        assert len(rows) == 1
        if published:
            assert rows[0]["published"]
    assert rows[0]["published"]
    assert not library(db, "another-user")["history"]
    assert not client.post(
        selection, json={**options, "excludePublished": True}
    ).json()["ids"]
    e.title = "Другое название"
    db.put("entries", e.id, e.model_dump())
    assert client.post(history, json=record).status_code == 409
    client.headers.pop("X-CSRF-Token")
    assert client.post(path, json=body).status_code == 403
    client.cookies.clear()
    assert client.post(path, json=body).status_code == 401


def test_ai_edits_keep_conference_facts(service_fixture, monkeypatch):  # noqa: F811
    import json
    from backend.service.model_client import ModelClient
    from backend.service.publication_edits import revise_choice

    client, db, _, _, config = service_fixture
    at = AT.replace(year=config.catalog_year)
    monkeypatch.setattr("backend.service.api.now", lambda: at)
    monkeypatch.setattr("backend.service.planning.now", lambda: at)
    monkeypatch.setattr("backend.service.api.revise_choice", lambda c, db, value:
                        revise_choice(c.model_copy(update={"model_enabled": True}), db, value))
    e = entry().model_copy(update={
        "service": "conference", "title": "IT-форум",
        "start": at.replace(day=10).isoformat(), "end": at.replace(day=10, hour=16).isoformat(),
        "checkedAt": at.isoformat(), "registrationDeadline": f"{at.year}-12-09",
        "description": "Практика внедрения ИИ.", "price": "Бесплатно",
    })
    db.put("entries", e.id, e.model_dump())
    choice = CHOICE.model_copy(update={"service": "conference", "start": at.date(),
                                     "end": at.date().replace(day=11)}).model_dump(mode="json")
    path = "/api/me/publication"
    first = client.post(path, json=choice).json()
    calls = []

    def complete(self, messages, *args):
        instruction = json.loads(messages[-1]["content"])["request"]
        calls.append(instruction)
        if "дату" in instruction:
            return '{"unsupported":true}'
        return '{"unsupported":false,"compact":true,"style":"business","emoji":false}'

    monkeypatch.setattr(ModelClient, "complete", complete)
    value = {"instruction": "Сделай короче, деловым тоном и без эмодзи", "choice": choice,
             "signature": first["signature"]}
    assert client.post(path + "/edit", json={**value, "signature": "0" * 64}).status_code == 409
    assert not calls
    reply = client.post(path + "/edit", json=value)
    assert reply.status_code == 200, reply.text
    result = reply.json()
    text = "\n".join(result["parts"])
    assert result["choice"]["ids"] == [e.id]
    assert result["choice"]["style"] == "business"
    assert all(fact in text for fact in ("IT-форум", "10.12.", "Москва", e.description, "Регистрация до 09.12."))
    assert "📅" not in text and "Бесплатно" not in text
    assert client.post(path + "/edit", json={**value, "instruction": "Подмени дату"}).status_code == 422
    saved = client.post(path + "/history", json={"choice":result["choice"], "signature":result["signature"]})
    assert saved.status_code == 200
    assert saved.json()["history"][0]["parts"] == result["parts"]


def test_selection_rules():
    from backend.service.publication_options import Options

    options = Options(service="local", start=CHOICE.start, end=CHOICE.end)
    events = [
        entry("a", price="Бесплатно", topics=["ai"]),
        entry("b", price="250 ₽", topics=["it"]),
        entry("c", days=2),
    ]

    def select(**kwargs):
        return publication(
            CONFIG, None, events, options.model_copy(update=kwargs), AT, ["a"]
        )

    assert select()["clashes"] == ["a", "b"]
    assert select(overlaps="avoid")["ids"] == ["a", "c"]
    assert select(overlaps="allow")["clashes"] == []
    assert select(excludePublished=True)["ids"] == ["b", "c"]
    assert select(cost="free")["ids"] == ["a"]
    assert select(cost="paid")["ids"] == ["b"]
    assert select(geography="spb")["ids"] == []
    assert select(topics=["it"], order="relevance", limit=1)["ids"] == ["b"]
    assert select(newOnly=True)["ids"] == []
    assert select(format="reminder")["ids"] == []
    assert select(format="single")["ids"] == ["a"]
    assert publication(
        CONFIG,
        None,
        events,
        CHOICE.model_copy(update=dict(format="single", ids=["b"])),
        AT,
    )["ids"] == ["b"]


@pytest.mark.parametrize("channel", ["email", "chat", "portal", "manager", "telegram"])
@pytest.mark.parametrize("language", ["ru", "en"])
def test_variants_and_manual_calendar(channel, language):
    opt = CHOICE.model_copy(
        update=dict(
            channel=channel, language=language, sections=["calendar"], opening="Hello"
        )
    )
    parts = [
        publication(
            CONFIG, None, [entry()], opt.model_copy(update=dict(variant=i)), AT
        )["parts"][0]
        for i in range(3)
    ]
    assert len(set(parts)) == 3
    for part in parts:
        assert "https://calendar.google.com/calendar/render?action=TEMPLATE" in part
        assert "Hello" in part
        assert ("Subject" in part or "Тема письма" in part) == (channel == "email")


def test_preliminary_undated_and_conflicting_entries_are_available():
    items = [
        entry("undated").model_copy(
            update={"start": None, "end": None, "checkedAt": None, "status": "pending"}
        ),
        entry("conflict").model_copy(update={"status": "disputed"}),
    ]
    choice = CHOICE.model_copy(
        update={
            "verifiedOnly": False,
            "ids": ["undated", "conflict"],
            "sections": ["date", "calendar"],
        }
    )
    result = publication(CONFIG, None, items, choice, AT)
    text = "\n".join(result["parts"])
    assert result["count"] == 2
    assert "Дата уточняется" in text and "Сведения требуют подтверждения" in text
    assert "Информация проверена на" not in text and "calendar.google.com" not in text
    assert "предварительные сведения" in text


def test_manual_confirmation_requires_editor_and_expires_on_fact_change(
    service_fixture, monkeypatch,  # noqa: F811
):
    client, db, identity, uid, config = service_fixture
    monkeypatch.setattr("backend.service.planning.now", lambda: AT.replace(year=config.catalog_year))
    from backend.tests.test_service import member_client, PASSWORD
    from backend.service.confirmations import annotate
    from backend.app.catalog import Entry

    original = next(x for x in db.rows("entries") if x["id"] == "real")
    db.put(
        "entries",
        "real",
        {
            **original,
            "start": f"{config.catalog_year}-12-20T10:00:00+03:00",
            "end": f"{config.catalog_year}-12-20T12:00:00+03:00",
        },
    )
    catalog = client.get("/api/events").json()["entries"]
    e = next(x for x in catalog if x["id"] == "real")
    path = "/api/events/real/confirmation"
    body = dict(revision=e["revision"], confirmed=True)
    with member_client(client, db, identity, config) as member:
        login = member.post(
            "/api/auth/login",
            json={"email": "member@example.org", "password": PASSWORD},
        )
        member.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert member.put(path, json=body).status_code == 403
    assert client.put(path, json={**body, "revision": "old"}).status_code == 409
    assert client.put(path, json=body).status_code == 200
    marked = next(
        x for x in client.get("/api/events").json()["entries"] if x["id"] == "real"
    )
    assert marked["manualConfirmation"]["name"] == "Admin"
    old = next(x for x in db.rows("entries") if x["id"] == "real")
    assert (
        annotate(
            Entry.model_validate(old),
            db.get_setting("event-confirmations"),
        ).evidence["manualConfirmedBy"]
        == "Admin"
    )
    assert client.put(path, json={**body, "confirmed": False}).status_code == 200
    assert not db.get_setting("event-confirmations")
    assert client.put(path, json=body).status_code == 200
    db.put("entries", "real", {**old, "title": "Updated title"})
    updated = next(
        x for x in client.get("/api/events").json()["entries"] if x["id"] == "real"
    )
    assert updated["manualConfirmation"] is None


@pytest.mark.parametrize("country,city,seed,expected", [
    ("  Russian  Federation ", "other", "", "russia"),
    ("РФ", "other", "", "russia"),
    ("", "moscow", "", "russia"),
    ("", "other", "Россия", "russia"),
    ("Китай", "other", "Россия", "abroad"),
    ("", "online", "Канада", "abroad"),
    ("Уточняется", "other", "", "unknown"),
    ("", "online", "", "unknown"),
    ("Китай", "spb", "", "unknown"),
])
def test_publication_regions(country, city, seed, expected):
    from backend.service.publication_options import matches
    event = entry().model_copy(update=dict(country=country, city=city, attendanceMode="hybrid"))
    def selected(area):
        return matches(event, CHOICE.model_copy(update=dict(geography=area, verifiedOnly=False)), AT, seed)
    assert [a for a in ("russia", "abroad", "unknown") if selected(a)] == [expected]
    assert selected("online")


def test_date_only_registration():
    from datetime import timedelta
    from backend.app.deadlines import deadline_info
    from backend.service.publication_options import matches
    from backend.service.publication_text import card
    event = entry(registrationDeadline="2026-12-10")
    options = CHOICE.model_copy(update={"format": "reminder"})
    assert matches(event, options, AT)
    assert deadline_info(event, AT)["days"] == 1
    assert "Регистрация до 10.12.2026\n" in card(event, 1, {}, options, AT, [])
    assert not deadline_info(event, AT + timedelta(days=1))["closed"]
    assert deadline_info(event, AT + timedelta(days=2))["closed"]
    event.registrationDeadline = "2026-12-09T09:00:00+00:00"
    assert not matches(event, options, AT)
    assert "Регистрация завершена" in card(event, 1, {}, options, AT, [])
