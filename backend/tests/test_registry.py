from copy import deepcopy
from types import SimpleNamespace

import pytest

from backend.app.registry import load_registry, registry_entry
from backend.service.cli import migrate
from backend.service.planning import Planning
from backend.service.registry import candidate_id, discovery_inputs, seed_registry
from backend.service.storage import Storage


@pytest.fixture
def db():
    storage = Storage("sqlite://")
    migrate(storage)
    yield storage
    storage.close()


def sample():
    source = load_registry()
    source["editions"] = source["editions"][:1]
    return source


def test_workbook_idempotent(db):
    assert seed_registry(db) == dict(rows=214, editions=186, created=186, linked=0)
    first = discovery_inputs(db, 2027)
    assert (
        len({x.series_id for x in first}) == len({x.edition_id for x in first}) == 186
    )
    assert sum(x.dateRaw.lower() == "tbd" for x in first) == 84
    source = load_registry()
    source["editions"].reverse()
    assert seed_registry(db, source)["created"] == 0
    assert discovery_inputs(db, 2027) == first
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM registry_rows").fetchone()[0] == 214
        assert conn.execute("SELECT value FROM service_lock").fetchone()[0] == 186


def test_duplicate_renumbering_and_next_year(db):
    source = sample()
    raw = source["editions"][0]
    copy = deepcopy(raw)
    copy.update(id="new", sourceRef={"sheet": "Imported", "row": 1})
    source["editions"].append(copy)
    assert seed_registry(db, source)["created"] == 1
    (old,) = discovery_inputs(db, 2027)
    source["snapshotId"] = "new"
    source["editions"] = [copy]
    copy["sourceRef"]["row"] = 20
    copy["website"] = "https://example.org/new"
    seed_registry(db, source)
    (current,) = discovery_inputs(db, 2027)
    assert current.event_id == old.event_id and current.edition_id == old.edition_id
    source["snapshotId"] = "next"
    copy.update(year=2028, title=copy["title"].replace("2027", "2028"))
    seed_registry(db, source)
    (future,) = discovery_inputs(db, 2028)
    assert future.series_id == old.series_id and future.edition_id != old.edition_id


def test_legacy_and_live(db):
    source = sample()
    legacy = registry_entry(source["editions"][0])
    live = legacy.model_copy(
        update=dict(
            id="live-example",
            status="active",
            sourceOfficial=True,
            start="2027-10-01T10:00:00+03:00",
            end="2027-10-01T11:00:00+03:00",
        )
    )
    for entry in [legacy, live]:
        db.put("entries", entry.id, entry.model_dump())
    assert seed_registry(db, source)["linked"] == 1
    assert seed_registry(db, source)["linked"] == 0
    with db.connect() as conn:
        assert candidate_id(conn, live) == live.id
        assert candidate_id(conn, live.model_copy(update={"service": "local"})) is None
        assert (
            candidate_id(conn, live.model_copy(update={"start": "2028-01-01"})) is None
        )
        assert (
            conn.execute("SELECT event_id FROM registry_aliases").fetchone()[0]
            == legacy.id
        )
    assert (
        next(e for e in db.rows("entries") if e["id"] == live.id) == live.model_dump()
    )


def test_undated_only_in_catalog(db):
    seed_registry(db, sample())
    plans = Planning(db, SimpleNamespace(config=SimpleNamespace(catalog_year=2027)))
    assert not plans.entries()
    (entry,) = plans.entries(include_undated=True)
    assert not entry.start and entry.status == "pending"
    plans.identity.config.catalog_year = 2028
    assert not plans.entries(include_undated=True)


def test_ambiguous_import_is_atomic(db):
    source = sample()
    raw = source["editions"][0]
    source["editions"].append({**raw, "city": "Дубай"})
    with pytest.raises(ValueError, match="Ambiguous"):
        seed_registry(db, source)
    source["editions"][1]["title"] = "Other"
    with pytest.raises(ValueError, match="Source row"):
        seed_registry(db, source)
    assert not db.rows("entries")
