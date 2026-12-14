"""Registry boundary. Workbook data is a search hint, never publication evidence."""

import json
import re
import unicodedata
from collections import defaultdict
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, Field
from backend.app.catalog import Entry
from backend.app.registry import load_registry, registry_entry


class DiscoveryInput(BaseModel):
    series_id: str
    edition_id: str
    event_id: str
    year: int = Field(ge=2000, le=2100)
    title: str = Field(min_length=1)
    website: str = ""
    auditUrl: str = ""
    country: str = ""
    city: str = ""
    topic: str = ""
    month: str = ""
    dateRaw: str = ""


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def identity(title, year):
    name = re.sub(rf"\b{year}\b", "", normalize(title)).strip()
    if not name:
        raise ValueError("Empty series name")
    return " ".join(name.split())


def stable_id(kind, value):
    return str(uuid5(NAMESPACE_URL, f"media-intel/{kind}/{value}"))


def source_key(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.port not in (None, 443)
    ):
        return None
    path = parsed.path.rstrip("/")
    if parsed.hostname == "interforums.ru" and path == "/pr27/home":
        path = "/pr27"
    return parsed.hostname, path, parsed.query


def match_key(title, year, url):
    source = source_key(url)
    if not source:
        return None
    if not normalize(title) or normalize(title) == str(year):
        return None
    name = identity(title, year)
    if source[0] == "itm-ai.ru" and name in {"иtm ии", "итм ии", "иtм ии", "итm ии"}:
        name = "itm-ai"
    return year, name, source


def candidate_id(conn, entry):
    """Only reuse an unambiguous edition from the same official page and year."""
    if entry.service != "conference" or not entry.start or not entry.sourceOfficial:
        return None
    year = int(entry.start[:4])
    key = match_key(entry.title, year, entry.sourceUrl)
    if not key:
        return None
    hits = []
    for row in conn.execute(
        "SELECT c.event_id,c.seed,e.payload FROM conference_editions c "
        "JOIN entries e ON e.id=c.event_id WHERE c.year=?",
        (year,),
    ):
        seed = json.loads(row["seed"])
        saved = json.loads(row["payload"])
        if key in (
            match_key(seed["title"], year, seed["website"]),
            match_key(saved["title"], year, saved.get("sourceUrl", "")),
        ):
            hits.append(row["event_id"])
    return hits[0] if len(hits) == 1 else None


def prepare(source):
    groups = {}
    refs = defaultdict(set)
    for raw in source["editions"]:
        year = int(raw["year"])
        name = identity(raw.get("seriesKey") or raw["title"], year)
        series = stable_id("series", name)
        edition = stable_id("edition", f"{series}/{year}")
        seed = DiscoveryInput.model_validate(
            {
                **raw,
                "year": year,
                "series_id": series,
                "edition_id": edition,
                "event_id": "registry-" + edition,
            }
        )
        if edition in groups and groups[edition][1] != seed:
            raise ValueError(f"Ambiguous edition: {seed.title} ({year})")
        groups[edition] = name, seed, raw
        for ref in [raw["sourceRef"], *raw.get("duplicateRefs", [])]:
            refs[edition].add(
                (
                    ref.get("snapshotId", source["snapshotId"]),
                    ref["sheet"],
                    int(ref["row"]),
                )
            )
    if not groups:
        raise ValueError("Empty registry")
    return groups, refs


def seed_registry(db, source=None):
    groups, refs = prepare(load_registry() if source is None else source)
    created = linked = 0
    with db.connect() as conn:
        db.lock(conn, 20261211)
        entries = [Entry.model_validate(x) for x in db.rows("entries")]
        planned = {r[0] for r in conn.execute("SELECT DISTINCT event_id FROM plans")}
        known = {
            r["id"]: r["event_id"]
            for r in conn.execute("SELECT id,event_id FROM conference_editions")
        }
        occupied = set(known.values()) | {
            r[0] for r in conn.execute("SELECT event_id FROM registry_aliases")
        }
        matches = defaultdict(list)
        for e in entries:
            if e.isDemo or e.service != "conference" or e.id in occupied:
                continue
            legacy = re.fullmatch(r"registry-(\d{4})-\d+", e.id)
            if legacy:
                year = int(legacy[1])
            elif e.start and e.sourceOfficial:
                year = int(e.start[:4])
            else:
                continue
            key = match_key(e.title, year, e.sourceUrl)
            if key:
                matches[key].append(e)

        for edition, (name, seed, raw) in groups.items():
            event_id = known.get(edition)
            aliases = []
            if not event_id:
                key = match_key(seed.title, seed.year, seed.website)
                candidates = matches.pop(key, [])
                official = [e for e in candidates if e.sourceOfficial]
                if len(official) > 1 or any(
                    e.id in planned
                    for e in candidates
                    if official and e not in official
                ):
                    raise ValueError(f"Manual reconciliation required: {seed.title}")
                if candidates:
                    primary = (
                        official
                        or [e for e in candidates if e.id in planned]
                        or candidates
                    )[0]
                    event_id = primary.id
                    aliases = [e.id for e in candidates if e.id != event_id]
                    if planned.intersection(aliases):
                        raise ValueError(f"Conflicting plans: {seed.title}")
                else:
                    event_id = seed.event_id
                    if any(e.id == event_id for e in entries):
                        raise ValueError("Entry id already in use")
                    card = registry_entry({**raw, "id": event_id})
                    db.put("entries", event_id, card.model_dump())
                    created += 1
            seed.event_id = event_id
            conn.execute(
                "INSERT INTO conference_series(id,identity) VALUES(?,?) ON CONFLICT(id) DO NOTHING",
                (seed.series_id, name),
            )
            conn.execute(
                "INSERT INTO conference_editions(id,series_id,year,event_id,seed,step) VALUES(?,?,?,?,?,'discover') "
                "ON CONFLICT(id) DO UPDATE SET seed=excluded.seed WHERE conference_editions.seed<>excluded.seed",
                (edition, seed.series_id, seed.year, event_id, seed.model_dump_json()),
            )
            for alias in aliases:
                conn.execute(
                    "INSERT INTO registry_aliases(event_id,edition_id) VALUES(?,?)",
                    (alias, edition),
                )
                linked += 1
            for ref in refs[edition]:
                result = conn.execute(
                    "INSERT INTO registry_rows(snapshot,sheet,row_number,edition_id) VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
                    (*ref, edition),
                )
                if (
                    not result.rowcount
                    and conn.execute(
                        "SELECT edition_id FROM registry_rows WHERE snapshot=? AND sheet=? AND row_number=?",
                        ref,
                    ).fetchone()[0]
                    != edition
                ):
                    raise ValueError("Source row assigned to two editions")
    return {
        "editions": len(groups),
        "rows": sum(map(len, refs.values())),
        "created": created,
        "linked": linked,
    }


def discovery_inputs(db, year):
    with db.connect() as conn:
        return [
            DiscoveryInput.model_validate_json(row[0])
            for row in conn.execute(
                "SELECT seed FROM conference_editions WHERE year=? AND step='discover' ORDER BY id",
                (year,),
            )
        ]
