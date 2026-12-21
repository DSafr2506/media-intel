import asyncio
import json
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZipFile

import pytest

from backend.service.bot import TeamBot
from backend.service.model_client import ModelClient
from backend.tests.test_google_calendar import due, mock_google
from backend.tests.test_import_ai import wait_batch
from backend.tests.test_imports import send_document, team  # noqa: F401
from backend.tests.test_team_bot import Chat


def program_version(clock, *, moved=False):
    forum = "Облачный форум"
    summit = "День платформ"
    organizer = "Технологическая редакция"

    def event(title, date, speaker, role, topic, time, previous=None):
        talk = f"{time} {role} «{topic}», {speaker}."
        banner = f"{title}. Организатор — {organizer}. Формат онлайн. Дата {date}."
        if previous:
            banner += f" Перенос с {previous}."
        return {
            "title": title, "organizer": organizer, "start": date, "format": "онлайн",
            "previousStart": previous, "quote": f"{banner} {talk}",
            "talks": [{"employee": speaker, "role": role, "title": topic, "clock": time, "quote": talk}],
        }

    events = [
        event(forum, "18.03.2027", "Анна Иванова", "доклад", "Облачные сервисы", clock),
        event(summit, "21.03.2027" if moved else "20.03.2027", "Борис Петров",
              "панель", "Инженерия платформ", "11:00", "20.03.2027" if moved else None),
    ]
    if moved:
        events.reverse()
    return "\n\n".join(item["quote"] for item in events), events


def upload(client, key, content, expected=True, *, staff="", filename="programme.txt"):
    batch = client.post(
        "/api/imports/batches", json={"mode": "program", "allowExternalAi": expected, "staffNames": staff},
        headers={"Idempotency-Key": key},
    )
    if not expected:
        assert batch.status_code == 422
        return None
    assert batch.status_code == 201, batch.text
    path = "/api/imports/batches/" + batch.json()["batchId"]
    data = content.encode() if isinstance(content, str) else content
    assert send_document(client, path, filename, data).status_code == 202
    assert wait_batch(client, path)["status"] == "ready"
    return path, client.get(path + "/preview").json()


def test_program_versions_preserve_event_and_talk_identity(team, monkeypatch):  # noqa: F811
    client, db, _, config = team
    client.app.state.config = config.model_copy(update={"model_enabled": True})
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("backend.service.internal_import.now", lambda: at)
    monkeypatch.setattr("backend.service.planning.now", lambda: at)
    v1, events1 = program_version("10:00")
    v2, events2 = program_version("12:00", moved=True)
    events1[0]["start"] += " 10:00"
    events1[0]["talks"][0]["day"] = "18.03.2027"

    def complete(self, messages, schema, name, max_tokens):
        assert name == "document_program"
        document = json.loads(messages[1]["content"])["document"]
        assert "contact@example.org" not in document
        return json.dumps({"events": events2 if "12:00" in document else events1})

    monkeypatch.setattr(ModelClient, "complete", complete)

    def apply(path, report):
        result = client.post(path + "/apply", json=[r["index"] for r in report["rows"]],
                             headers={"If-Match": report["token"]})
        assert result.status_code == 200, result.text
        return result.json()

    upload(client, "no-consent", v1, expected=False)
    path, preview = upload(client, "program-v1", v1 + " contact@example.org")
    assert preview["counts"] == {"new": 2}
    assert [r["talks"][0]["employeeName"] for r in preview["rows"]] == ["Анна Иванова", "Борис Петров"]
    assert not db.rows("entries")
    assert apply(path, preview) == {"created": 2, "updated": 0, "queued": False, "talksAdded": 2}
    initial = {e["title"]: e for e in client.get("/api/events").json()["entries"]}
    assert initial["Облачный форум"]["allDay"]

    path, preview = upload(client, "program-v2", v2)
    assert preview["counts"] == {"update": 2}
    first, second = preview["rows"]
    assert first["scheduleChange"]["before"].startswith("2027-03-20")
    assert first["scheduleChange"]["after"].startswith("2027-03-21")
    assert second["talkChanges"][0]["before"].endswith("10:00:00+03:00")
    assert second["talkChanges"][0]["after"].endswith("12:00:00+03:00")
    assert apply(path, preview) == {"created": 0, "updated": 2, "queued": False, "talksChanged": 2}
    current = {e["title"]: e for e in client.get("/api/events").json()["entries"]}
    assert {title: e["id"] for title, e in current.items()} == {title: e["id"] for title, e in initial.items()}
    assert [[t["employeeName"] for t in entry["teamTalks"]["talks"]] for entry in current.values()] == [
        [t["employeeName"] for t in initial[title]["teamTalks"]["talks"]] for title in current
    ]
    assert upload(client, "program-v2-retry", v2)[1]["counts"] == {"existing": 2}


def test_program_rejects_talk_from_another_event(team, monkeypatch):  # noqa: F811
    client, db, _, config = team
    client.app.state.config = config.model_copy(update={"model_enabled": True})
    monkeypatch.setattr("backend.service.internal_import.now", lambda: datetime(2027, 1, 1, tzinfo=timezone.utc))
    text, events = program_version("10:00")
    events[0]["talks"] += events[1]["talks"]
    monkeypatch.setattr(ModelClient, "complete", lambda *args: json.dumps({"events": events}))
    report = upload(client, "misattached", text)[1]
    assert report["counts"] == {"invalid": 1, "new": 1}
    assert "не подтверждается" in report["rows"][0]["reason"]
    assert not db.rows("entries")


def test_program_docx_preserves_heading_order_and_filters_staff(team, monkeypatch):  # noqa: F811
    client, _, _, config = team
    client.app.state.config = config.model_copy(update={"model_enabled": True})
    monkeypatch.setattr("backend.service.internal_import.now", lambda: datetime(2027, 1, 1, tzinfo=timezone.utc))
    _, events = program_version("10:00")
    word = BytesIO()
    xml = ['<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>']
    for event in events:
        heading = event["quote"].removesuffix(event["talks"][0]["quote"]).strip()
        xml.append(f"<w:p><w:r><w:t>{heading}</w:t></w:r></w:p>")
        xml.append(f"<w:tbl><w:tr><w:tc><w:p><w:r><w:t>{event['talks'][0]['quote']}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>")
    xml.append("</w:body></w:document>")
    with ZipFile(word, "w") as archive:
        archive.writestr("word/document.xml", "".join(xml))

    def complete(self, messages, *args):
        request = json.loads(messages[1]["content"])
        assert all(event["quote"] in request["document"] for event in events)
        assert request["selectedSpeakers"] == ["анна иванова"]
        return json.dumps({"events": events})

    monkeypatch.setattr(ModelClient, "complete", complete)
    _, report = upload(client, "word-roster", word.getvalue(),
                       staff="анна иванова\nимя вне программы", filename="program.docx")
    assert report["counts"] == {"new": 2}
    assert report["rows"][0]["talks"][0]["employeeName"] == "Анна Иванова"
    assert not report["rows"][1].get("talks")


@pytest.mark.parametrize(("title", "expected_start"), [
    ("Облачный форум", "2027-03-18T12:00:00+03:00"),
    ("День платформ", "2027-03-21T11:00:00+03:00"),
])
def test_program_move_updates_the_same_google_slot_and_sends_one_notification(team, monkeypatch, title, expected_start):  # noqa: F811
    client, db, identity, config = team
    client.app.state.config = config.model_copy(update={"model_enabled": True})
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("backend.service.internal_import.now", lambda: at)
    monkeypatch.setattr("backend.service.planning.now", lambda: at)
    monkeypatch.setattr("backend.service.team_talks.now", lambda: at)
    source1, events1 = program_version("10:00")
    source2, events2 = program_version("12:00", moved=True)

    def complete(self, messages, *args):
        source = json.loads(messages[1]["content"])["document"]
        return json.dumps({"events": events2 if "12:00" in source else events1})

    monkeypatch.setattr(ModelClient, "complete", complete)
    uid = client.get("/api/auth/me").json()["id"]
    gateway, calls, remote = mock_google(client, db, config)
    gateway.save(uid, {"refresh": "REFRESH", "target": "primary", "mode": "plan", "events": {}})
    remote["other"] = {"summary": "Посторонняя запись"}
    bot = TeamBot(db, "fake-token", identity, "https://example.org")
    try:
        chat = Chat((bot, identity, uid))

        def find_event():
            return next(e for e in client.get("/api/events").json()["entries"] if e["title"] == title)

        def apply(key, source):
            path, review = upload(client, key, source)
            result = client.post(path + "/apply", json=[r["index"] for r in review["rows"]],
                                 headers={"If-Match": review["token"]})
            assert result.status_code == 200, result.text
            return result.json()

        assert apply("talk-integrations-v1", source1)["created"] == 2
        due(gateway, uid)
        assert set(remote) == {"other"}
        event = find_event()
        talk, = event["teamTalks"]["talks"]
        slot = talk["slotId"]
        path = f"/api/events/{event['id']}"
        linked = {k: talk[k] for k in ("slotId", "role", "title", "startsAt")}
        linked.update(employeeId=uid, status="confirmed")
        res = client.put(path + "/team-talks", json={"revision": event["teamTalks"]["revision"], "talks": [linked]})
        assert res.status_code == 200, res.text
        # A team attendee should not receive a second message when both the parent and the talk move.
        assert client.put(path + "/team-attendance", json={
            "revision": 0, "participantIds": [uid], "status": "attending",
        }).status_code == 200
        due(gateway, uid)
        binding = gateway.read(uid)["events"]
        remote_id = binding[slot]["id"]
        assert remote_id != binding[event["id"]]["id"]
        assert remote[remote_id]["start"]["dateTime"] == talk["startsAt"]
        assert remote[remote_id]["transparency"] == "transparent"
        assert find_event()["teamTalks"]["talks"][0]["googleSync"] == "synced"
        assert not any("Перенос выступления" in msg["text"] for msg in chat.messages.values())

        before_calls = len(calls)
        assert apply("talk-integrations-v2", source2)["talksChanged"] == 2
        due(gateway, uid)
        assert gateway.read(uid)["events"][slot]["id"] == remote_id
        assert remote[remote_id]["start"]["dateTime"] == expected_start
        assert sum(r.method == "PUT" and r.url.path.endswith("/" + remote_id) for r in calls[before_calls:]) == 1
        assert not any(r.method == "POST" and r.url.path.endswith("/events") for r in calls[before_calls:])
        assert find_event()["teamTalks"]["talks"][0]["slotId"] == slot
        assert len(remote) == 3 and remote["other"] == {"summary": "Посторонняя запись"}
        chat.send()
        chat.send()
        assert upload(client, "talk-integrations-repeat", source2)[1]["counts"] == {"existing": 2}
        due(gateway, uid)
        chat.send()
        notices = [msg["text"] for msg in chat.messages.values() if
                   msg["text"].startswith(("Перенос выступления", "Мероприятие перенесено"))]
        assert len(notices) == 1 and notices[0].startswith("Перенос выступления")
        assert "Было" in notices[0] and "Стало" in notices[0]
        assert client.put(path + "/internal-cancellation", json={
            "revision": find_event()["revision"],
        }).status_code == 200
        due(gateway, uid)
        assert remote == {"other": {"summary": "Посторонняя запись"}}
        chat.send()
        chat.send()
        assert sum(msg["text"].startswith("Мероприятие отменено") for msg in chat.messages.values()) == 1
    finally:
        asyncio.run(bot.close())
