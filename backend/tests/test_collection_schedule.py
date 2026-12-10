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


def test_recovery_keeps_manual_queue_and_reschedules_interrupted_collection(tmp_path):
    from backend.service.storage import Storage
    from backend.service.cli import migrate
    from backend.service.schedule import recover_collections

    db = Storage("sqlite:///" + str(tmp_path / "recovery.db"))
    migrate(db)
    for key, status in [
        ("broken", "collecting"),
        ("manual", "queued"),
        ("disabled", "collecting"),
    ]:
        db.put(
            "sources",
            key,
            {
                "id": key,
                "status": status,
                "enabled": key != "disabled",
                "nextRun": "2026-12-10T12:30:00+03:00",
                "count": 3,
            },
        )
    recover_collections(db, datetime(2026, 12, 10, 13, tzinfo=MSK))
    rows = {r["id"]: r for r in db.rows("sources")}
    assert rows["broken"]["status"] == "error" and rows["broken"]["count"] == 3
    assert rows["broken"]["nextRun"] == "2026-12-12T09:00:00+03:00"
    assert rows["manual"]["status"] == "queued"
    assert rows["disabled"]["enabled"] is False
    db.close()
