"""Fail-closed adapters for reviewed organizer page layouts, never event fixtures."""

import hashlib
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from backend.app.catalog import Entry, MSK
from .models import TextPage

# Values are extraction rules. Dates, years, addresses and descriptions come from each fetch.
PROFILES = {
    "itm-ai.ru/": dict(
        title=r"И[ТT][МM] ИИ (?P<year>20\d{2})",
        date=r"(?P<a>\d{1,2})[-–](?P<b>\d{1,2}) февраля (?P<year>20\d{2})",
        location=r"Москва, Проспект мира, \d+, Конгресс-центр гостиницы Космос",
        description=r"Практическое внедрение и использование.{20,800}?(?=ИНФОГРАФИКА)",
        status=r"РЕГИСТРАЦИЯ",
        topics=["ai", "it"],
        kind="conference",
    ),
    "esresforum.ru/": dict(
        title=r"ЕстьРесурс ERP AI FORUM (?P<year>20\d{2})",
        date=r"ФЕВРАЛЯ (?P<a>\d{1,2})[-–](?P<b>\d{1,2})",
        location=r"Большой бульвар, \d+, стр\. \d+, Технопарк Сколково, Москва",
        description=r"Профессиональная конференция для тех,.{20,500}?искусственного интеллекта\.",
        status=r"КУПИТЬ БИЛЕТЫ",
        topics=["ai", "business", "it"],
        kind="forum",
    ),
    "ocs-forum.ru/": dict(
        title=r"ИТ-ОСЬ (?P<year>20\d{2})",
        date=r"(?P<a>\d{1,2}) февраля (?P<year>20\d{2}) года",
        location=r"Форум пройдёт в Москве, в кластере «Ломоносов» по адресу Раменский бульвар, \d+",
        description=r"Облака, инфраструктура, данные и безопасность.{20,600}?(?=#внедрение)",
        status=r"Регистрация",
        topics=["it", "business"],
        kind="forum",
    ),
    "interforums.ru/pr27/home": dict(
        title=r"PR\+ Forum (?P<year>20\d{2})",
        date=r"Москва, (?P<a>\d{1,2})-\d{1,2}-(?P<b>\d{1,2}) февраля (?P<year>20\d{2})",
        location=r"Сущевский Сафмар Москва, ул\. Сущёвский Вал, \d+",
        description=r"Пересборка PR .{20,1200}?(?=От площадок к людям)",
        status=r"Купить билет",
        topics=["marketing", "media", "business"],
        kind="forum",
    ),
}


def extract_organizer(html, source, at):
    url = urlsplit(source.url)
    key = (url.hostname or "") + (url.path.rstrip("/") or "/")
    profile = PROFILES.get(key)
    if not profile or not source.official:
        return []
    parser = TextPage()
    parser.feed(html)
    content = " ".join(" ".join(parser.parts).split())
    matches = {
        field: re.search(profile[field], content, re.I)
        for field in ("title", "date", "location", "description", "status")
    }
    if not all(matches.values()):
        return []
    year = int(matches["title"]["year"])
    dates = matches["date"].groupdict()
    if dates.get("year") and int(dates["year"]) != year:
        return []
    try:
        start = datetime(year, 2, int(dates["a"]), tzinfo=MSK)
        last = datetime(year, 2, int(dates.get("b") or dates["a"]), tzinfo=MSK)
        if last < start or (last - start).days > 7:
            return []
    except ValueError:
        return []
    title = matches["title"][0]
    key = hashlib.sha256((source.url + "|" + str(year)).encode()).hexdigest()[:24]
    cancelled = bool(
        re.search(r"(мероприятие|конференция|форум) отмен[её]н", content, re.I)
    )
    return [
        Entry(
            id="live-" + key,
            title=title,
            service=source.service,
            eventType=profile["kind"],
            city="moscow",
            cityLabel="Москва",
            address=matches["location"][0],
            start=start.isoformat(),
            end=(last + timedelta(days=1)).isoformat(),
            allDay=True,
            sourceUrl=source.url,
            registrationUrl=source.url,
            sourceOfficial=True,
            checkedAt=at.isoformat(),
            status="cancelled" if cancelled else "active",
            description=matches["description"][0][:1500],
            topics=source.topics or profile["topics"],
            evidence={
                "date": matches["date"][0] + "; " + title,
                "location": matches["location"][0],
                "status": matches["status"][0],
                "description": matches["description"][0][:1500],
                "parser": "organizer-layout-1",
            },
        )
    ]
