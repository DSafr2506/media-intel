"""LangGraph flow for read-only selection and checked channel previews."""

import json
from datetime import datetime
from typing import TypedDict

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph

from backend.app.catalog import Entry, parse_time, verification
from backend.app.deadlines import due_at
from backend.app.collector import Scripts, structured_events

from .briefs import plain, public_brief
from .identity import digest
from .publication_options import (
    Options,
    matches,
    metrics,
    periods,
)
from .publication_options import (
    Publication as Publication,
)
from .publication_text import card, english_summary, render
from .verification import source_text


class State(TypedDict, total=False):
    choice: Options
    at: datetime
    url: str
    candidates: list[Entry]
    selected: list[Entry]
    popular: dict[str, int]
    recent: set[str]
    published: set[str]
    briefs: dict
    speakers: dict
    clashes: list[str]
    cards: list[str]
    parts: list[str]
    count: int


def select(state):
    opt = state["choice"]
    selected = [
        e
        for e in state["candidates"]
        if (not opt.excludePublished or e.id not in state["published"])
        and (not opt.newOnly or e.id in state["recent"])
    ]
    if isinstance(opt, Publication):
        if len(opt.ids) != len(set(opt.ids)):
            raise HTTPException(422, "Уберите повторяющиеся мероприятия.")
        ids = set(opt.ids)
        selected = [e for e in selected if e.id in ids]
        if len(selected) != len(ids) or {e.id for e in selected} != ids:
            raise HTTPException(
                409,
                "Состав подборки изменился. Проверьте даты и выберите события заново.",
            )
    return {"selected": selected}


def rank(state):
    opt = state["choice"]

    def key(e):
        score = 0
        if opt.order == "popular":
            score = state["popular"].get(e.id, 0)
        elif opt.order == "relevance" or opt.format == "recommend":
            score = 3 * len(set(opt.topics).intersection(e.topics)) + int(
                bool(state["briefs"].get(e.id))
            )
        when = due_at(e).isoformat() if opt.format == "reminder" else e.start
        return (
            -score,
            parse_time(when)
            if when
            else datetime.max.replace(tzinfo=state["at"].tzinfo),
            e.title,
            e.id,
        )

    items = sorted(state["selected"], key=key)
    chosen = []
    clashes = set()
    limit = 1 if opt.format == "single" else opt.limit
    for e in items:
        if opt.overlaps != "allow" and e.start and e.end:
            other = [
                a
                for a in chosen
                if a.start
                and a.end
                and parse_time(a.start) < parse_time(e.end)
                and parse_time(e.start) < parse_time(a.end)
            ]
            if other:
                if opt.overlaps == "avoid":
                    continue
                clashes.update([a.id for a in other] + [e.id])
        chosen.append(e)
        if limit and len(chosen) >= limit:
            break
    if isinstance(opt, Publication) and len(chosen) != len(opt.ids):
        raise HTTPException(409, "Проверьте ограничение количества и пересечения дат.")
    return {"selected": chosen, "clashes": sorted(clashes)}


def write_cards(state):
    cards = []
    count = 0
    opt = state["choice"]
    for i, e in enumerate(state["selected"], 1):
        brief = state["briefs"].get(e.id, {})
        has_summary = (
            english_summary(brief)
            if opt.language == "en"
            else brief.get("aiDescription")
        )
        count += int(bool(has_summary and "summary" in opt.sections))
        cards.append(
            card(
                e,
                i if len(state["selected"]) > 1 else 0,
                brief,
                opt,
                state["at"],
                state["speakers"].get(e.id, []),
            )
        )
    return {"cards": cards, "count": count}


def finish(state):
    parts = render(state)
    if not all(any(block in part for part in parts) for block in state["cards"]):
        raise HTTPException(409, "Не удалось сохранить все карточки в публикации.")
    return {"parts": parts}


def build_graph():
    graph = StateGraph(State)
    graph.add_node("verify_and_filter", select)
    graph.add_node("rank_and_check_times", rank)
    graph.add_node("compose_cards", write_cards)
    graph.add_node("validate_post", finish)
    graph.add_edge(START, "verify_and_filter")
    graph.add_edge("verify_and_filter", "rank_and_check_times")
    graph.add_conditional_edges(
        "rank_and_check_times",
        lambda s: "compose_cards" if isinstance(s["choice"], Publication) else END,
    )
    graph.add_edge("compose_cards", "validate_post")
    graph.add_edge("validate_post", END)
    return graph.compile()


FLOW = build_graph()


def speaker_names(db, e):
    ev = e.evidence
    if not db or not ev.get("documentId"):
        return []
    try:
        doc = dict(
            id=ev["documentId"],
            contentHash=ev["documentHash"],
            kind="html",
            renderedId=ev.get("renderedId"),
        )
        text, body = source_text(db, dict(url=e.sourceUrl, document=doc))
        parser = Scripts()
        parser.feed(body)
        names = []
        for script in parser.scripts:
            for obj in structured_events(json.loads(script)):
                if (
                    obj.get("name") != e.title
                    or obj.get("startDate") != ev["date"].split(" — ")[0]
                ):
                    continue
                speakers = obj.get("speaker", [])
                for item in speakers if isinstance(speakers, list) else [speakers]:
                    if (
                        isinstance(item, dict)
                        and item.get("@type") == "Person"
                        and isinstance(item.get("name"), str)
                    ):
                        name = plain(item["name"])
                        if 2 < len(name) < 80 and name in text and name not in names:
                            names.append(name)
        return names[:5]
    except (ValueError, TypeError, KeyError, RecursionError):
        return []


def publication(config, db, entries, choice, at, published=()):
    bounds = periods(at, config.catalog_year)
    if not bounds["start"] <= choice.start <= choice.end <= bounds["limit"]:
        raise HTTPException(422, "Проверьте даты начала и окончания периода.")
    popular, recent = metrics(db, choice, at)
    ids = set(choice.ids) if isinstance(choice, Publication) else None
    countries = {}
    if choice.geography in ("russia", "abroad", "unknown"):
        with db.connect() as conn:
            countries = {
                row["event_id"]: json.loads(row["seed"]).get("country", "")
                for row in conn.execute(
                    "SELECT event_id,seed FROM conference_editions WHERE year=?",
                    (config.catalog_year,),
                )
            }
    candidates = [
        e for e in entries if not e.isInternal and e.status != "cancelled" and (ids is None or e.id in ids)
        and matches(e, choice, at, countries.get(e.id, ""))
    ]
    briefs = {
        e.id: public_brief(db, config, e)
        for e in candidates
        if verification(e, at)[0] == "verified"
    }
    speakers = (
        {e.id: speaker_names(db, e) for e in candidates}
        if ids and "speakers" in choice.sections
        else {}
    )
    result = FLOW.invoke(
        dict(
            choice=choice,
            candidates=candidates,
            at=at,
            url=config.public_url,
            popular=popular,
            recent=recent,
            published=set(published),
            briefs=briefs,
            speakers=speakers,
        )
    )
    selection = dict(ids=[e.id for e in result["selected"]], clashes=result["clashes"])
    if ids is None:
        return selection
    signature = digest(
        json.dumps(
            [
                choice.model_dump(mode="json"),
                result["parts"],
                [e.model_dump() for e in result["selected"]],
            ],
            sort_keys=True,
            ensure_ascii=False,
        )
    )
    return dict(
        **selection,
        parts=result["parts"],
        count=len(ids),
        summaryCount=result["count"],
        signature=signature,
    )
