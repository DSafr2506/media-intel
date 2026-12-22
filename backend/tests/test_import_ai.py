import json
from time import sleep

import pytest

from backend.service.import_ai import Finding, grounded
from backend.service.model_client import ModelClient, ModelError
from backend.tests.test_imports import team, send_document  # noqa: F401

QUOTE = "Форум «Облака» пройдёт 15 апреля 2027 года. Город Москва."
EVENT = dict(
    quote=QUOTE, title="Форум «Облака»", city="Москва", date="15 апреля 2027 года"
)


@pytest.mark.parametrize(
    "patch",
    [
        {"city": "Казань"},
        {"quote": QUOTE.replace("Москва", "Казань")},
        {"title": "Иной форум"},
        {"date": "10 апреля 2027"},
        {"website": "https://example.org"},
        {
            "quote": "Форум «Облака» в Москве. Регистрация до 15 апреля 2027 года.",
            "city": None,
        },
        {
            "quote": "Форум «Облака» в Москве. Регистрация до 15.04.2027",
            "date": "15.04.2027",
            "city": None,
        },
    ],
)
def test_unsubstantiated_fields(patch):
    with pytest.raises(ValueError):
        grounded(
            Finding(**(EVENT | patch)),
            "TXT",
            QUOTE
            + " Форум «Облака» в Москве. Регистрация до 15 апреля 2027 года. Форум «Облака» в Москве. Регистрация до 15.04.2027",
            [(0, 1)],
            2027,
        )


def wait_batch(client, path):
    batch = client.post(path + "/process").json()
    for _ in range(150):
        if batch["status"] != "processing":
            return batch
        sleep(0.05)
        batch = client.get(path).json()
    pytest.fail("Document job did not finish")


def test_consent_and_grounded_preview(team, monkeypatch):  # noqa: F811
    client, db, _, config = team
    calls = []

    def complete(self, messages, *args):
        calls.append(messages[1]["content"])
        return json.dumps({"events": [EVENT, EVENT | {"city": "Казань"}]})

    monkeypatch.setattr(ModelClient, "complete", complete)

    def create(key, body):
        return client.post(
            "/api/imports/batches", headers={"Idempotency-Key": key}, json=body
        )

    yes = {"allowExternalAi": True}
    assert create("off", yes).status_code == 409
    client.app.state.config = config.model_copy(update={"model_enabled": True})
    base = "/api/imports/batches/"
    path = base + create("manual", {}).json()["batchId"]
    assert create("manual", yes).status_code == 409
    send_document(client, path, "test.txt", QUOTE.encode())
    wait_batch(client, path)
    assert not calls
    path = base + create("consented", yes).json()["batchId"]
    send_document(
        client, path, "private.txt", (QUOTE + " contact@example.org").encode()
    )
    send_document(client, path, "offline.csv", "Название;Год\nLocal;2027".encode())
    assert wait_batch(client, path)["status"] == "ready"
    assert (
        len(calls) == 1
        and "contact@example.org" not in calls[0]
        and "private.txt" not in calls[0]
    )
    report = client.get(path + "/preview").json()
    assert report["counts"] == {"new": 2, "invalid": 1}
    row = next(r for r in report["rows"] if r.get("aiQuote"))
    assert row["aiQuote"] == QUOTE and "Казань" not in str(report)
    assert not db.rows("entries")
    saved = client.post(
        path + "/apply", json=[row["index"]], headers={"If-Match": report["token"]}
    )
    assert saved.json()["created"] == 1
    (entry,) = db.rows("entries")
    assert entry["start"].startswith("2027-04-15") and entry["status"] == "pending"


def test_api_failure_keeps_table(team, monkeypatch):  # noqa: F811
    client, db, _, config = team
    client.app.state.config = config.model_copy(update={"model_enabled": True})

    def fail(*args):
        raise ModelError("sensitive diagnostic")

    monkeypatch.setattr(ModelClient, "complete", fail)
    base = "/api/imports/batches"
    path = (
        base
        + "/"
        + client.post(
            base, headers={"Idempotency-Key": "fail"}, json={"allowExternalAi": True}
        ).json()["batchId"]
    )
    send_document(client, path, "a.txt", QUOTE.encode())
    send_document(client, path, "b.csv", "Название;Год\nReserve;2027".encode())
    batch = wait_batch(client, path)
    assert batch["status"] == "partial" and "sensitive diagnostic" not in str(batch)
    assert client.get(path + "/preview").json()["counts"] == {"new": 1}
    assert not db.rows("entries")


def test_two_events_in_one_paragraph(team, monkeypatch):  # noqa: F811
    client, db, _, config = team
    client.app.state.config = config.model_copy(update={"model_enabled": True})
    second = dict(
        title="Саммит данных",
        date="20 мая 2027",
        quote="Саммит данных состоится 20 мая 2027 в Омске.",
    )
    monkeypatch.setattr(
        ModelClient, "complete", lambda *args: json.dumps({"events": [EVENT, second]})
    )
    base = "/api/imports/batches"
    batch = client.post(
        base, headers={"Idempotency-Key": "paragraph"}, json={"allowExternalAi": True}
    )
    path = base + "/" + batch.json()["batchId"]
    send_document(client, path, "forum.txt", (QUOTE + " " + second["quote"]).encode())
    assert wait_batch(client, path)["status"] == "ready"
    report = client.get(path + "/preview").json()
    assert [r["row"] for r in report["rows"]] == [1, 1]
    result = client.post(
        path + "/apply", json=[0, 1], headers={"If-Match": report["token"]}
    )
    assert result.json()["created"] == 2
    assert {e["start"][:10] for e in db.rows("entries")} == {"2027-04-15", "2027-05-20"}
