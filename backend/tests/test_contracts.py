import os
import secrets
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from backend.service.cli import migrate
from backend.service.contracts import (
    ApplySelection,
    BatchCreate,
    CalendarConflict,
    ConflictDecision,
    EventCandidate,
    EventSchedule,
    ImportDocument,
    ImportManifest,
    ImportSummary,
)
from backend.service.storage import Storage


@pytest.mark.parametrize(
    "data",
    [
        dict(datePrecision="quarter", quarter=2, start="2027-04-01"),
        dict(datePrecision="month", month=13),
        dict(datePrecision="date", start="2026-03-03"),
        dict(datePrecision="date_range", start="2027-02-28", end="2027-02-27"),
        dict(
            datePrecision="datetime",
            start="2027-03-01T10:00:00",
            timezone="Europe/Moscow",
        ),
        dict(
            datePrecision="datetime",
            start="2027-03-01T10:00:00+01:00",
            timezone="Europe/Moscow",
        ),
        dict(
            datePrecision="datetime",
            start="2027-03-01T10:00:00+03:00",
            end="2027-03-01T09:00:00+03:00",
            timezone="Europe/Moscow",
        ),
    ],
)
def test_bad_dates(data):
    with pytest.raises(ValidationError):
        EventSchedule(year=2027, **data)


def test_partial_date_and_provenance():
    item = dict(
        candidateId="a",
        batchId="b",
        title="Конференция",
        eventType="summit",
        service="conference",
        year=2027,
        datePrecision="month",
        month=4,
        sourceRefs=[{"documentId": "d", "row": 4}],
        importStatus="new",
    )
    card = EventCandidate(**item)
    assert card.start is card.end is card.price is None
    assert card.model_dump(by_alias=True)["verificationStatus"] == "pending"
    with pytest.raises(ValidationError):
        EventCandidate(
            **item,
            evidence=[dict(documentId="other", field="month", fragment="апрель")],
        )
    assert (
        EventSchedule(
            year=2027,
            datePrecision="datetime",
            timezone="Europe/Moscow",
            start="2027-05-01T12:00:00+03:00",
        ).end
        is None
    )


def test_import_boundaries():
    assert not BatchCreate(targetYear=2027).allow_external_ai
    with pytest.raises(ValidationError):
        BatchCreate(targetYear=2027, createdBy="other")
    with pytest.raises(ValidationError):
        ApplySelection(candidateIds=["a", "a"])
    with pytest.raises(ValidationError):
        ImportDocument(
            batchId="a",
            documentId="b",
            filename="a.xlsx",
            format="xlsx",
            sizeBytes=5000001,
            sha256="a" * 64,
            status="uploaded",
            rowsFound=0,
        )
    with pytest.raises(ValidationError):
        ImportSummary(
            rows=2, new=1, updates=0, duplicates=0, existing=0, conflicts=0, invalid=0
        )


def test_conflicts():
    data = dict(
        conflictId="c",
        scope="personal",
        eventA="a",
        eventB="b",
        type="partial_overlap",
        severity="high",
        certainty="exact",
        overlapStart="2027-01-03T11:00:00+03:00",
        overlapEnd="2027-01-03T09:00:00Z",
        durationMinutes=60,
        status="open",
        reason="Совпадение",
        detectedAt="2027-01-01T00:00:00Z",
        scheduleRevision=1,
    )
    CalendarConflict(**data)
    for patch in (
        dict(eventB="a"),
        dict(durationMinutes=120),
        dict(certainty="potential"),
        dict(type="external_busy", scope="catalog", eventB=None),
    ):
        with pytest.raises(ValidationError):
            CalendarConflict(**(data | patch))
    with pytest.raises(ValidationError):
        ConflictDecision(scheduleRevision=1, action="snooze")


@pytest.fixture(
    params=["sqlite"] + (["postgres"] if os.getenv("SERVICE_TEST_DATABASE_URL") else [])
)
def old_db(request, tmp_path):
    url = "sqlite:///" + str(tmp_path / "old.db")
    if request.param == "postgres":
        url = os.environ["SERVICE_TEST_DATABASE_URL"]
        schema = "contracts_" + secrets.token_hex(8)
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.execute(text("CREATE SCHEMA " + schema))
        url += ("&" if "?" in url else "?") + "options=-csearch_path%3D" + schema
    db = Storage(url)
    try:
        cfg = Config()
        cfg.set_main_option(
            "script_location", str(Path(__file__).parents[1] / "service/alembic")
        )
        with db.engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "0002")
        yield db
    finally:
        db.close()
        if db.postgres:
            with engine.begin() as conn:
                conn.execute(text("DROP SCHEMA " + schema + " CASCADE"))
            engine.dispose()


def test_upgrade_preserves_plans_and_isolates_batches(old_db):
    db = old_db
    assert not inspect(db.engine).has_table("import_batches")
    with db.connect() as conn:
        for key in ("a", "b"):
            conn.execute(
                "INSERT INTO users (id,email,name,password,role,created_at) VALUES (?,?,?,'x','editor','now')",
                (key, key, key),
            )
            db.put("entries", key, {"id": key})
        conn.execute(
            "INSERT INTO plans VALUES ('a','a','going','private note','private',1,1,'now')"
        )
    migrate(db)
    migrate(db)
    db.ready()
    with db.connect() as conn:
        assert (
            conn.execute("SELECT note FROM plans WHERE user_id='a'").fetchone()[0]
            == "private note"
        )
        for key in ("a", "b"):
            conn.execute(
                "INSERT INTO import_batches (id,created_by,target_year,service,status,created_at,expires_at,idempotency_key,allow_external_ai) VALUES (?,?,2027,'auto','created','now','later','same',0)",
                (key, key),
            )
            conn.execute(
                "INSERT INTO import_documents VALUES (?,?, 'file.pdf','pdf',100,?,'uploaded',0,NULL)",
                (key, key, "a" * 64),
            )
            conn.execute(
                "INSERT INTO event_occurrences VALUES (?,?,NULL,'monthly',?)",
                (key, key, key),
            )
        conn.execute(
            "INSERT INTO import_candidates (id,batch_id,status,payload) VALUES ('c','a','new','{}')"
        )
        conn.execute(
            "INSERT INTO calendar_conflicts VALUES ('c','a','a','b','pair',1,'open','{}','now')"
        )
    for statement in (
        "INSERT INTO import_evidence (id,batch_id,candidate_id,document_id,field,fragment) VALUES ('e','a','c','b','month','April')",
        "INSERT INTO conflict_decisions VALUES ('d','b','c',1,'accept',NULL,'now')",
        "INSERT INTO event_occurrences VALUES ('third','a',NULL,'monthly','third')",
    ):
        with pytest.raises(IntegrityError), db.connect() as conn:
            conn.execute(statement)


def test_manifest_validates_aggregate_limits_and_identity():
    files = [
        ImportDocument(
            batchId="batch",
            documentId=str(i),
            filename="test.xlsx",
            format="xlsx",
            sizeBytes=5000000,
            sha256=f"{i:064x}",
            rowsFound=500,
            status="processed",
        )
        for i in range(5)
    ]
    ImportManifest(batchId="batch", revision=1, documents=files[:4])
    for documents in (
        files,
        files[:1] * 2,
        [files[0].model_copy(update={"batch_id": "foreign"})],
    ):
        with pytest.raises(ValidationError):
            ImportManifest(batchId="batch", revision=1, documents=documents)
