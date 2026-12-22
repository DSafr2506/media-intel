"""One worker graph. Durable jobs stay in SQL, credentials stay outside graph state."""

from threading import Lock
from typing import Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph

from .discovery_jobs import job_key, run_due
from .extraction_jobs import run_extraction
from .identity import now, stamp
from .resolution import run_resolution
from .schedule import collection_due, next_collection
from .updates import run_updates
from .verification import policy_key, run_verification


class DocumentJob(TypedDict):
    batch_id: str
    document_id: str
    ai_format: NotRequired[str]
    ai_program: NotRequired[bool]
    staff: NotRequired[list[str]]


class AgentState(TypedDict, total=False):
    trigger: Literal["catalog", "calendar"]
    run_id: str
    sources: int
    failed: int
    calendar_status: str


def collect_sources(db, config, collector, stop):
    def scheduled():
        return next_collection(
            now(), config.collection_weekday, config.collection_hour
        ).isoformat()

    attempted = failed = 0
    for record in db.rows("sources"):
        if stop.is_set():
            break
        if not record.get("enabled", True) or not collection_due(record, now()):
            continue
        attempted += 1
        record.update(lastAttempt=stamp(), status="collecting", nextRun=scheduled())
        db.put("sources", record["id"], record)
        try:
            details = collector.run(record)
            update = {
                **details,
                "lastSuccess": stamp(),
                "status": "ok" if details["count"] else "no_events",
                "error": "",
                "failures": 0,
            }
        except Exception:
            failed += 1
            update = {
                "status": "error",
                "error": "Источник недоступен или формат не поддержан. Сохранены последние сведения.",
                "failures": min(record.get("failures", 0) + 1, 6),
            }
        if stop.is_set():
            # Leave collecting for recovery instead of marking a partial pass successful.
            break
        latest = next((r for r in db.rows("sources") if r["id"] == record["id"]), None)
        if latest:
            db.put(
                "sources",
                record["id"],
                {
                    **latest,
                    **update,
                    "lastAttempt": record["lastAttempt"],
                    "nextRun": scheduled(),
                },
            )
    return {"sources": attempted, "failed": failed}


def build_agent(db, config, collector, google, stop):
    year = config.catalog_year
    calendar_lock = Lock()

    def start(state):
        if stop.is_set():
            return END
        return {"catalog": "collect", "calendar": "calendar"}[state["trigger"]]

    def collect(state):
        return collect_sources(db, config, collector, stop)

    def discover(state):
        run_due(db, config, stop)
        job = db.get_setting(job_key(year), {})
        return {"run_id": job.get("runId", "") if job.get("state") == "done" else ""}

    def current(state):
        job = db.get_setting(job_key(year), {})
        return (
            state["run_id"]
            and job.get("state") == "done"
            and job.get("runId") == state["run_id"]
        )

    def after_discovery(state):
        if not current(state):
            return "calendar"
        extraction = db.get_setting(f"extraction-job:{year}", {})
        if extraction.get("runId") != state["run_id"] or not extraction.get("done"):
            return "extract"
        return "verify"

    def extract(state):
        run_extraction(db, config, stop)
        return {}

    def after_extraction(state):
        return "verify" if after_discovery(state) == "verify" else END

    def verify(state):
        run_verification(db, config, stop)
        return {}

    def after_verification(state):
        batch = db.get_setting(f"verification:{year}", {})
        if (
            not current(state)
            or batch.get("runId") != state["run_id"]
            or batch.get("policy") != policy_key(db.rows("sources"))
        ):
            return END
        if "publication" in batch:
            return "calendar"
        if any(
            d["status"] == "disputed" and "resolution" not in d
            for d in batch["decisions"].values()
        ):
            return "resolve"
        return "commit"

    def resolve(state):
        run_resolution(db, config, stop)
        return {}

    def after_resolution(state):
        return "commit" if after_verification(state) == "commit" else END

    def commit(state):
        run_updates(db, config, stop)
        return {}

    def after_commit(state):
        return "calendar" if after_verification(state) == "calendar" else END

    def calendar(state):
        if not calendar_lock.acquire(blocking=False):
            return {"calendar_status": "busy"}
        try:
            google.sync_due()
            return {"calendar_status": "checked"}
        finally:
            calendar_lock.release()

    graph = StateGraph(AgentState)
    graph.add_conditional_edges(START, start, ["collect", "calendar", END])

    def step(name, action, route, targets):
        graph.add_node(name, action)
        graph.add_conditional_edges(
            name, lambda state: END if stop.is_set() else route(state), [*targets, END]
        )

    step("collect", collect, lambda _: "discover", ["discover"])
    step("discover", discover, after_discovery, ["extract", "verify", "calendar"])
    step("extract", extract, after_extraction, ["verify"])
    step("verify", verify, after_verification, ["resolve", "commit", "calendar"])
    step("resolve", resolve, after_resolution, ["commit"])
    step("commit", commit, after_commit, ["calendar"])
    graph.add_node("calendar", calendar)
    graph.add_edge("calendar", END)
    return graph.compile()
