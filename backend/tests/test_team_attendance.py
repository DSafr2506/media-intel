from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from time import sleep
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import httpx
import pytest

from backend.app.catalog import Entry
from backend.service.identity import now
from backend.tests.test_google_calendar import due, google  # noqa: F401
from backend.tests.test_imports import send_document, team  # noqa: F401
from backend.tests.test_service import PASSWORD, member_client, service as service_fixture  # noqa: F401


def filled_program(*events):
    template = Path("frontend/public/internal-event-template.docx")
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    output = BytesIO()
    with ZipFile(template) as source, ZipFile(output, "w") as target:
        doc = ET.fromstring(source.read("word/document.xml"))
        body = doc.find(ns + "body")
        event_table, talk_table = body.findall(ns + "tbl")
        position = list(body).index(event_table)
        body.remove(event_table)
        body.remove(talk_table)

        for fields, talks in events:
            event = deepcopy(event_table)
            for row in event.findall(ns + "tr")[1:]:
                label, cell = row.findall(ns + "tc")
                value = fields.get("".join(t.text or "" for t in label.iter(ns + "t")))
                if value:
                    paragraph = cell.find(ns + "p")
                    ET.SubElement(ET.SubElement(paragraph, ns + "r"), ns + "t").text = value
            program = deepcopy(talk_table)
            rows = program.findall(ns + "tr")
            for row in rows[1:]:
                program.remove(row)
            for talk in talks:
                row = deepcopy(rows[1])
                for cell, value in zip(row.findall(ns + "tc"), talk):
                    ET.SubElement(ET.SubElement(cell.find(ns + "p"), ns + "r"), ns + "t").text = value
                program.append(row)
            body.insert(position, event)
            body.insert(position + 1, program)
            position += 2
        for name in source.namelist():
            target.writestr(name, ET.tostring(doc) if name == "word/document.xml" else source.read(name))
    return output.getvalue()


def preview_internal(client, data, key):
    res = client.post("/api/imports/batches", json={"mode": "internal"}, headers={"Idempotency-Key": key})
    assert res.status_code == 201, res.text
    path = "/api/imports/batches/" + res.json()["batchId"]
    assert send_document(client, path, "event.docx", data).status_code == 202
    assert client.post(path + "/process").status_code == 202
    for _ in range(100):
        if client.get(path).json()["status"] == "ready":
            break
        sleep(.03)
    res = client.get(path + "/preview")
    assert res.status_code == 200, res.text
    return path, res.json()


def test_internal_template_preview_import_and_reschedule(team):  # noqa: F811
    client, db, identity, config = team
    data = filled_program(
        ({"Название": "Внутренняя встреча", "Начало": "18.03.2027", "Формат": "онлайн"}, []),
        ({"Название": "Ошибка даты", "Начало": "99.01.2027", "Формат": "онлайн"}, []),
    )
    assert client.get("/downloads/internal-event-template.docx").content.startswith(b"PK")

    def preview(key):
        return preview_internal(client, data, key)

    path, report = preview("internal-1")
    assert report["counts"] == {"new": 1, "invalid": 1}
    res = client.post(path + "/apply", json=[0], headers={"If-Match": report["token"]})
    assert res.json() == {"created": 1, "updated": 0, "queued": False}
    assert not db.get_setting("discovery:2027")
    assert preview("internal-2")[1]["counts"] == {"existing": 1, "invalid": 1}
    entry = next(e for e in client.get("/api/events").json()["entries"] if e["isInternal"])
    assert entry["start"].startswith("2027-03-18") and entry["allDay"]
    assert entry["sourceUrl"] == "" and entry["verificationReason"] == "Внутренний документ"
    assert entry["eventDecision"]["source"] == "internal"
    assert entry["eventDecision"]["calendar"] == "sync"
    assert entry["eventDecision"]["reminder"] == "scheduled"
    uid = client.get("/api/auth/me").json()["id"]
    attendance = "/api/events/" + entry["id"] + "/team-attendance"
    change = {"status": "review", "participantIds": [uid, uid], "revision": 0}
    with member_client(client, db, identity, config) as member:
        login = member.post("/api/auth/login", json={"email": "member@example.org", "password": PASSWORD})
        member.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert member.put(attendance, json=change).status_code == 403

    assert len(client.put(attendance, json=change).json()["participants"]) == 1
    assert client.put(attendance, json=change).status_code == 409
    assignee = client.put(attendance, json={**change, "status": "attending", "revision": 1}).json()
    assert assignee["assigned"] and assignee["status"] == "attending"
    import asyncio
    from backend.app.catalog import parse_time
    from backend.service.bot import TeamBot
    from backend.service.reminders import inbox
    from backend.tests.test_team_bot import Chat

    bot = TeamBot(db, "fake-token", identity, "https://example.org")
    try:
        chat = Chat((bot, identity, uid))
        bot.now = lambda: parse_time(entry["start"]) - timedelta(hours=2)
        chat.command("/alerts")
        assert "Внутренний документ" in chat.messages[chat.find("Скоро в вашем плане")]["text"]
        (notice,) = inbox(db, uid, at=bot.now(), year=2027)["items"]
        assert notice["eventDecision"] == entry["eventDecision"]
        calendar = client.app.state.planning.calendar_entries(uid, held=set())
        assert [(item["id"], item["teamStatus"]) for item in calendar] == [(entry["id"], "attending")]
    finally:
        asyncio.run(bot.close())
    res = client.put("/api/events/" + entry["id"] + "/internal-schedule",
                     json={"start": "20.03.2027", "zone": "Europe/Moscow", "revision": entry["revision"]})
    assert res.status_code == 200, res.text
    moved = next(e for e in client.get("/api/events").json()["entries"] if e["id"] == entry["id"])
    assert moved["start"].startswith("2027-03-20") and moved["teamAttendance"]["assigned"]


def test_internal_import_links_talks_to_the_selected_event_and_appends_once(team, monkeypatch):  # noqa: F811
    client, db, _, _ = team
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("backend.service.internal_import.now", lambda: at)
    monkeypatch.setattr("backend.service.planning.now", lambda: at)
    first = {"Название": "Встреча по ИИ", "Начало": "18.03.2027", "Формат": "онлайн"}
    second = {**first, "Название": "Облачный форум"}
    talk = ("Анна Иванова", "доклад", "ИИ в продуктах", "подтверждено")
    other = ("Борис Петров", "панель", "Облачные сервисы", "")
    data = filled_program((first, [talk, talk]), (second, [other]))
    path, report = preview_internal(client, data, "talks-1")
    assert report["counts"] == {"new": 2}
    assert [row["talks"][0]["employeeName"] for row in report["rows"]] == ["Анна Иванова", "Борис Петров"]
    assert report["rows"][1]["talks"][0]["status"] == "review"
    assert db.rows("entries") == []
    assert client.post(path + "/apply", json=[0], headers={"If-Match": report["token"]}).json() == {
        "created": 1, "updated": 0, "queued": False, "talksAdded": 1,
    }

    def talks_in_catalog():
        event, = client.get("/api/events").json()["entries"]
        assert event["title"] == first["Название"]
        return event["teamTalks"]["talks"]

    assert [item["title"] for item in talks_in_catalog()] == [talk[2]]
    repeated = preview_internal(client, data, "talks-repeat")[1]
    assert repeated["counts"] == {"existing": 1, "new": 1}
    path, report = preview_internal(client, filled_program((first, [talk, other])), "talks-add")
    assert report["counts"] == {"update": 1}
    assert [item["title"] for item in report["rows"][0]["talks"]] == [other[2]]
    assert client.post(path + "/apply", json=[0], headers={"If-Match": report["token"]}).json() == {
        "created": 0, "updated": 1, "queued": False, "talksAdded": 1,
    }
    assert [item["title"] for item in talks_in_catalog()] == [talk[2], other[2]]
    conflict = filled_program((first, [(*talk[:3], "на согласовании")]))
    assert preview_internal(client, conflict, "talks-conflict")[1]["counts"] == {"conflict": 1}
    invalid = filled_program((first, [("Сотрудник", "приглашён", "Доклад", "")]), (second, [other]))
    report = preview_internal(client, invalid, "talks-invalid")[1]
    assert report["counts"] == {"invalid": 1, "new": 1}
    assert "строка 2" in report["rows"][0]["reason"]


def test_team_talks_are_separate_from_attendance(team, monkeypatch):  # noqa: F811
    client, db, identity, config = team
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("backend.service.planning.now", lambda: at)
    event = Entry(
        id="talk-event", service="conference", title="Технологический форум",
        eventType="conference", city="moscow",
        start=(at + timedelta(days=2)).isoformat(),
        end=(at + timedelta(days=3)).isoformat(), status="pending",
    )
    db.put("entries", event.id, event.model_dump())
    uid = client.get("/api/auth/me").json()["id"]
    path = "/api/events/talk-event/team-talks"
    first = {"employeeId": uid, "role": "speaker", "title": "ИИ в продуктах", "status": "confirmed"}
    second = {**first, "role": "panelist", "title": "Панель по ИИ", "status": "review"}
    manual = {"employeeId": None, "employeeName": "Анна Иванова", "role": "moderator",
              "title": "Дискуссия", "status": "confirmed"}

    def save(talks, revision):
        return client.put(path, json={"talks": talks, "revision": revision})

    assert save([first, first], 0).status_code == 422
    assert save([{**first, "employeeId": "unknown"}], 0).status_code == 422
    assert save([first, second, manual], 0).status_code == 200
    assert save([first, second, manual], 0).status_code == 409
    entry, = client.get("/api/events").json()["entries"]
    assert entry["teamAttendance"]["status"] == "none"
    speakers = entry["teamTalks"]["talks"]
    assert len({talk["slotId"] for talk in speakers}) == 3
    assert [{k: v for k, v in talk.items() if k != "slotId"} for talk in speakers] == [
        {**first, "employeeName": "Admin", "mine": True},
        {**second, "employeeName": "Admin", "mine": True},
        {**manual, "mine": False},
    ]
    with member_client(client, db, identity, config) as member:
        auth = member.post("/api/auth/login", json={"email": "member@example.org", "password": PASSWORD})
        member.headers["X-CSRF-Token"] = auth.json()["csrf"]
        assert member.put(path, json={"talks": [], "revision": 1}).status_code == 403
        member_entry, = member.get("/api/events").json()["entries"]
        assert not member_entry["teamTalks"]["talks"][0]["mine"]
    assert save([second], 1).status_code == 200
    assert save([], 2).json() == {"revision": 3, "talks": []}


def test_google_assignment_updates_only_the_managed_event(google, monkeypatch):  # noqa: F811
    client, db, uid, gateway, _, remote = google
    start = now() + timedelta(days=1)
    event = Entry(
        id="internal", title="Тестовое совещание", service="local", eventType="meetup", city="online",
        start=start.isoformat(), end=(start+timedelta(hours=1)).isoformat(), status="active",
        isInternal=True, sourceUrl="https://example.org/private-link",
    )
    monkeypatch.setattr(gateway.planning, "entries", lambda **_: [Entry.model_validate(x) for x in db.rows("entries")])
    db.put("entries", event.id, event.model_dump())
    gateway.save(uid, {"refresh": "REFRESH", "target": "primary", "mode": "plan", "events": {}})
    remote["other"] = {"summary": "Чужая запись"}
    path = "/api/events/internal/team-attendance"
    record = {"status": "review", "participantIds": [uid], "revision": 0}
    assert client.put(path, json=record).status_code == 200
    due(gateway, uid)
    assert list(remote) == ["other"]
    assert client.put(path, json={**record, "status": "attending", "revision": 1}).status_code == 200
    assert gateway.plan_sync_status(uid)["internal"] == "pending"
    due(gateway, uid)
    remote_id = next(key for key in remote if key != "other")
    body = remote[remote_id]
    assert body["summary"].startswith("Участвуем") and body["colorId"] == "10"
    assert "private-link" not in repr(body)
    assert gateway.plan_sync_status(uid)["internal"] == "synced"
    event.end = (start + timedelta(hours=2)).isoformat()
    db.put("entries", event.id, event.model_dump())
    available_client = gateway.client
    gateway.client = lambda: httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(503, request=req)
    ))
    due(gateway, uid)
    assert gateway.plan_sync_status(uid)["internal"] == "error"
    assert set(remote) == {"other", remote_id}
    gateway.client = available_client
    due(gateway, uid)
    assert set(remote) == {"other", remote_id}
    assert remote[remote_id]["end"]["dateTime"] == event.end
    assert client.put(path, json={**record, "status": "attending", "participantIds": [], "revision": 2}).status_code == 200
    due(gateway, uid)
    assert remote == {"other": {"summary": "Чужая запись"}}


@pytest.mark.parametrize("calendar_mode", ["plan", "overview"])
def test_disputed_date_preserves_google_record_and_warns_in_telegram(google, monkeypatch, calendar_mode):  # noqa: F811
    import asyncio
    from backend.app.catalog import MSK
    from backend.service import reminders
    from backend.service.bot import TeamBot
    from backend.service.identity import Identity
    from backend.tests.test_team_bot import Chat

    client, db, uid, gateway, _, remote = google
    at = now()
    start = at + timedelta(minutes=45)
    until = start + timedelta(hours=1)
    gateway.planning.identity.config = gateway.planning.identity.config.model_copy(
        update={"catalog_year": start.astimezone(MSK).year}
    )
    monkeypatch.setattr(reminders, "now", lambda: at)
    event = Entry.model_validate({
        **db.rows("entries")[0], "start": start.isoformat(),
        "end": until.isoformat(), "checkedAt": at.isoformat(),
    })
    db.put("entries", event.id, event.model_dump())
    identity = Identity(db, gateway.planning.identity.config)
    bot = TeamBot(db, "fake-token", identity, "https://example.org")
    bot.now = lambda: at
    try:
        chat = Chat((bot, identity, uid))
        assert client.put("/api/me/plans/" + event.id, json={"decision": "going"}).status_code == 200
        target = "primary" if calendar_mode == "plan" else "app"
        gateway.save(uid, {"refresh": "REFRESH", "target": target, "mode": calendar_mode, "events": {}})
        due(gateway, uid)
        before = deepcopy(remote)
        assert len(before) == 1

        from backend.service.verification import policy_key

        db.setting(f"verification:{gateway.planning.identity.config.catalog_year}", {
            "runId": "test-run",
            "policy": policy_key(db.rows("sources")),
            "decisions": {event.id: {"status": "disputed", "reasons": ["Организатор указал разные даты"]}},
        })
        chat.command("/alerts")
        card = next(e for e in client.get("/api/events").json()["entries"] if e["id"] == event.id)
        decision = card["eventDecision"]
        assert decision["status"] == "disputed" and decision["calendar"] == "hold"
        if calendar_mode == "plan":
            assert card["googlePlanSync"] == "held"
        (notice,) = client.get("/api/me/state").json()["planReminders"]["items"]
        assert notice["eventDecision"] == decision
        assert notice["otherIds"] == [] and not notice["google"]
        message = chat.messages[chat.find("Уточните сведения о мероприятии")]["text"]
        assert decision["reason"] in message
        assert not any("Скоро в вашем плане" in m["text"] for m in chat.messages.values())
        due(gateway, uid)
        assert remote == before
    finally:
        asyncio.run(bot.close())

def test_internal_move_and_cancel_deliver_once_and_reuse_google_id(google, monkeypatch):  # noqa: F811
    import asyncio
    from backend.app.catalog import MSK
    from backend.service.bot import TeamBot
    from backend.service.identity import Identity
    from backend.service.internal_import import interval
    from backend.tests.test_team_bot import Chat

    client, db, uid, gateway, _, remote = google
    at = now()
    start = at.astimezone(MSK) + timedelta(hours=4)
    finish = start + timedelta(hours=1)
    event = Entry(
        id="workshop", service="local", title="Внутренняя встреча", eventType="meetup",
        city="online", isInternal=True, status="active", eventZone="Europe/Moscow",
        start=start.isoformat(), end=finish.isoformat(), sourceUrl="https://example.org/private",
    )
    db.put("entries", event.id, event.model_dump())
    monkeypatch.setattr(gateway.planning, "entries", lambda **_: [Entry.model_validate(x) for x in db.rows("entries")])
    identity = Identity(db, gateway.config)
    bot = TeamBot(db, "fake-token", identity, "https://example.org")
    try:
        chat = Chat((bot, identity, uid))
        path = "/api/events/workshop"
        assert client.put(path + "/team-attendance", json={
            "status": "attending", "participantIds": [uid], "revision": 0,
        }).status_code == 200
        assert client.put("/api/me/plans/workshop", json={"decision": "going"}).status_code == 200
        gateway.save(uid, {"refresh": "REFRESH", "target": "primary", "mode": "plan", "events": {}})
        remote["other"] = {"summary": "Чужая запись"}
        due(gateway, uid)
        remote_id = next(key for key in remote if key != "other")

        def version():
            return next(e["revision"] for e in client.get("/api/events").json()["entries"]
                        if e["id"] == "workshop")

        new_end = finish + timedelta(hours=1)
        value = {"start": start.strftime("%Y-%m-%d %H:%M"),
                 "end": new_end.strftime("%Y-%m-%d %H:%M"),
                 "zone": "Europe/Moscow", "revision": version()}
        # Keep this fixture in the configured calendar year if the test runs at New Year.
        monkeypatch.setattr("backend.service.api.internal_interval",
                            lambda data, _: interval(data, start.year))
        moved = client.put(path + "/internal-schedule", json=value)
        assert moved.status_code == 200, moved.text
        assert client.put(path + "/internal-schedule", json=value).status_code == 409
        assert client.put(path + "/internal-schedule", json={**value, "revision": version()}).status_code == 200
        chat.send()
        chat.send()
        moves = [m["text"] for m in chat.messages.values() if m["text"].startswith("Мероприятие перенесено")]
        assert len(moves) == 1 and "Было:" in moves[0] and "Стало:" in moves[0]
        assert "https://" not in moves[0]
        due(gateway, uid)
        due(gateway, uid)
        assert set(remote) == {"other", remote_id}
        assert remote[remote_id]["end"]["dateTime"] == new_end.replace(second=0, microsecond=0).isoformat()

        assert client.put(path + "/internal-cancellation", json={"revision": version()}).status_code == 200
        assert client.put(path + "/internal-cancellation", json={"revision": version()}).status_code == 200
        chat.send()
        chat.send()
        assert sum(m["text"].startswith("Мероприятие отменено") for m in chat.messages.values()) == 1
        due(gateway, uid)
        due(gateway, uid)
        assert remote == {"other": {"summary": "Чужая запись"}}
        assert client.get("/api/me/state").json()["plans"][0]["decision"] == "going"
    finally:
        asyncio.run(bot.close())
