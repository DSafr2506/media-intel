from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from backend.service.api import create_service
from backend.service.cli import migrate
from backend.service.config import Config
from backend.service.discovery_jobs import job_key
from backend.service.identity import Identity
from backend.service.registry import seed_registry
from backend.service.storage import Storage
from backend.tests.test_service import PASSWORD, member_client
from backend.tests.test_discovery import make_pdf

BOOK = (Path(__file__).parents[2] / "data/conferences-2027-source.xlsx").read_bytes()


@pytest.fixture
def team(tmp_path):
    url = "sqlite:///" + str(tmp_path / "import.db")
    config = Config(
        environment="test",
        database_url=url,
        public_url="http://testserver",
        catalog_year=2027,
    )
    db = Storage(url)
    migrate(db)
    identity = Identity(db, config)
    identity.create_admin("admin@example.org", PASSWORD, "Admin")
    with TestClient(create_service(config)) as client:
        auth = client.post(
            "/api/auth/login", json=dict(email="admin@example.org", password=PASSWORD)
        )
        client.headers["X-CSRF-Token"] = auth.json()["csrf"]
        yield client, db, identity, config
    db.close()


def upload(client, kind, data, token=None, rows="0"):
    headers = {"Content-Type": "application/octet-stream"}
    if token is not None:
        headers.update({"If-Match": token, "X-Selected-Rows": rows})
    return client.post(
        f"/api/imports/{kind}/" + ("apply" if token is not None else "preview"),
        content=data,
        headers=headers,
    )


def test_real_book_empty_and_repeated(team):
    client, db, _, _ = team
    report = upload(client, "xlsx", BOOK).json()
    assert report["counts"] == dict(new=185, duplicate=28)
    assert not db.rows("entries") and not db.get_setting(job_key(2027))
    selected = ",".join(str(r["index"]) for r in report["rows"] if r["status"] == "new")
    assert upload(client, "xlsx", BOOK, report["token"], "185").status_code == 409
    response = upload(client, "xlsx", BOOK, report["token"], selected)
    assert response.json() == dict(created=185, updated=0, queued=True)
    assert db.get_setting(job_key(2027))["state"] == "queued"
    assert len(db.rows("entries")) == 185
    assert all(e["status"] == "pending" for e in db.rows("entries"))
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM registry_rows").fetchone()[0] == 213
    assert upload(client, "xlsx", BOOK, report["token"], selected).status_code == 409
    assert upload(client, "xlsx", BOOK).json()["counts"] == dict(
        existing=185, duplicate=28
    )


def test_existing_registry_is_preserved(team):
    client, db, _, _ = team
    seed_registry(db)
    original = db.rows("entries")
    assert len(original) == 186
    result = upload(client, "xlsx", BOOK).json()
    assert result["counts"] == dict(existing=185, duplicate=28)
    assert upload(client, "xlsx", BOOK, result["token"]).status_code == 409
    assert db.rows("entries") == original
    assert not db.get_setting(job_key(2027))


def test_select_update_and_conflict(team):
    client, db, _, _ = team
    data = "Название;Год;Город\nПервый;2027;Москва\nВторой;2027;Омск\nПрошлый;2026;Москва".encode()
    report = upload(client, "csv", data).json()
    assert report["counts"] == dict(new=2, invalid=1)
    assert upload(client, "csv", data + b"x", report["token"]).status_code == 409
    assert upload(client, "csv", data, report["token"]).json()["created"] == 1
    (original,) = db.rows("entries")
    data = "Название;Дата;Город;Сайт\nПервый 2027;02.05.2027;Москва;https://example.org".encode()
    report = upload(client, "csv", data).json()
    assert report["counts"] == dict(update=1)
    assert upload(client, "csv", data, report["token"]).json()["updated"] == 1
    (changed,) = db.rows("entries")
    assert changed["id"] == original["id"] and changed["start"].startswith("2027-05-02")
    assert changed["sourceUrl"] == "https://example.org"
    assert upload(client, "csv", data).json()["counts"] == dict(existing=1)
    conflict = data.decode().replace("Москва", "Казань").encode()
    assert upload(client, "csv", conflict).json()["counts"] == dict(conflict=1)
    assert db.rows("entries") == [changed]


def test_document_types_and_limits(team):
    client, db, _, _ = team
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="urn:test"><w:body><w:p><w:r><w:t>Forum 2027</w:t></w:r></w:p></w:body></w:document>',
        )
    for kind, data in [
        ("docx", stream.getvalue()),
        ("pdf", make_pdf("Forum 2027")),
        ("txt", b"Forum 2027 | Moscow | https://example.org"),
    ]:
        result = upload(client, kind, data).json()
        assert result["counts"] == {"new": 1}
        assert result["rows"][0]["title"] == "Forum 2027"
    assert upload(client, "xlsx", b"fake").status_code == 422
    assert upload(client, "pdf", make_pdf(encrypted=True)).status_code == 422
    assert upload(client, "txt", b"x" * 5000001).status_code == 413
    assert upload(client, "exe", b"test").status_code == 415
    assert not db.rows("entries")


def test_access(team):
    client, db, identity, config = team
    with member_client(client, db, identity, config) as member:
        auth = member.post(
            "/api/auth/login",
            json={"email": "member@example.org", "password": PASSWORD},
        )
        member.headers["X-CSRF-Token"] = auth.json()["csrf"]
        assert upload(member, "xlsx", BOOK).status_code == 403
        assert upload(member, "xlsx", BOOK, "x").status_code == 403
    client.headers.pop("X-CSRF-Token")
    assert upload(client, "xlsx", BOOK).status_code == 403


def batch_path(client):
    url = "/api/imports/batches"
    headers = {"Idempotency-Key": "test-key"}
    response = client.post(url, headers=headers)
    assert response.status_code == 201
    assert client.post(url, headers=headers).json() == response.json()
    return url + "/" + response.json()["batchId"]


def send_document(client, path, filename, data):
    return client.post(
        path + "/files",
        content=data,
        headers={
            "Content-Type": "application/octet-stream",
            "X-Filename": filename,
        },
    )


def test_batch_parallel_partial_and_apply(team, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from time import sleep
    from backend.service import import_queue

    client, db, _, _ = team
    path = batch_path(client)
    original = import_queue.read
    barrier = Barrier(2, timeout=10)

    def parallel(data, kind, **kwargs):
        if kind in ("csv", "xlsx"):
            barrier.wait()
        return original(data, kind, **kwargs)

    monkeypatch.setattr(import_queue, "read", parallel)
    with ThreadPoolExecutor(2) as pool:
        responses = list(
            pool.map(
                lambda f: send_document(client, path, *f),
                [
                    ("list.xlsx", BOOK),
                    ("more.csv", "Название;Год\nExample Special;2027".encode()),
                ],
            )
        )
    assert all(r.status_code == 202 for r in responses)
    assert send_document(client, path, "copy.xlsx", BOOK).json()["duplicate"]
    assert send_document(client, path, "bad.pdf", b"broken").status_code == 202
    assert client.get(path + "/preview").status_code == 409
    assert client.post(path + "/process").status_code == 202
    for _ in range(200):
        batch = client.get(path).json()
        if batch["status"] != "processing":
            break
        sleep(0.05)
    assert batch["status"] == "partial", batch
    assert sorted(d["rowsFound"] for d in batch["documents"]) == [0, 1, 213]
    assert send_document(client, path, "late.txt", b"Late 2027").status_code == 409
    preview = client.get(path + "/preview").json()
    assert preview["counts"] == {"new": 186, "duplicate": 28}
    assert not db.rows("entries")
    headers = {"If-Match": preview["token"]}
    selected = [r["index"] for r in preview["rows"] if r["status"] == "new"]
    assert (
        client.post(
            path + "/apply", json=selected, headers={"If-Match": "stale"}
        ).status_code
        == 409
    )
    assert (
        client.post(path + "/apply", json=selected, headers=headers).json()["created"]
        == 186
    )
    assert (
        client.post(path + "/apply", json=selected, headers=headers).status_code == 409
    )
    assert len(db.rows("entries")) == 186


def test_batch_cancel_and_owner(team, monkeypatch):
    from backend.service import import_queue
    from threading import Event

    client, db, identity, config = team
    path = batch_path(client)
    other = member_client(client, db, identity, config)
    with other:
        auth = other.post(
            "/api/auth/login",
            json={"email": "member@example.org", "password": PASSWORD},
        )
        other.headers["X-CSRF-Token"] = auth.json()["csrf"]
        assert other.get(path).status_code == 403
        with db.connect() as conn:
            conn.execute("UPDATE users SET role='editor' WHERE role='member'")
        assert other.get(path).status_code == 404
        assert other.delete(path).status_code == 404
    started, release = Event(), Event()
    original = import_queue.read

    def pause(*args, **kwargs):
        started.set()
        release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(import_queue, "read", pause)
    try:
        send_document(client, path, "one.txt", b"Forum 2027")
        assert started.wait(5)
        assert client.delete(path).status_code == 200
    finally:
        release.set()
    assert client.get(path).status_code == 404
    assert not db.rows("entries")


def test_batch_limits_expiry_and_cleanup(team):
    from time import sleep

    client, db, _, _ = team
    path = batch_path(client)
    for i in range(10):
        data = "Название;Год\n" + "\n".join(
            f"Event {i} part {j};2027" for j in range(250)
        )
        assert send_document(client, path, f"{i}.csv", data.encode()).status_code == 202
    assert send_document(client, path, "extra.txt", b"Extra 2027").status_code == 422
    client.post(path + "/process")
    for _ in range(200):
        batch = client.get(path).json()
        if batch["status"] != "processing":
            break
        sleep(0.05)
    assert batch["status"] == "partial"
    assert sum(d["rowsFound"] for d in batch["documents"]) == 2000
    assert sum(d["status"] == "failed" for d in batch["documents"]) == 2
    assert len(client.get(path + "/preview").json()["rows"]) == 2000
    with db.connect() as conn:
        conn.execute("UPDATE import_batches SET expires_at='2000-01-01'")
    assert client.get(path).status_code == 404
    client.app.state.import_queue.cleanup()
    with db.connect() as conn:
        assert not conn.execute("SELECT id FROM import_candidates").fetchone()
        assert not conn.execute("SELECT id FROM import_documents").fetchone()
