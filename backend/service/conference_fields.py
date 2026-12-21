"""Evidence and diagnostics for the four fields used in conference posts."""

from datetime import date
import re
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from backend.app.collector import SourceHTTPError, USER_AGENT, fetch_bytes
from backend.app.deadlines import MONTH, extract_deadline, parse_day

from .discovery import Page, clean_url, title_pattern
from .documents import snapshot
from .registry import normalize

KEYS = ("description", "date", "city", "registrationDeadline")
REGISTRATION = re.compile(r"regist|регистрац|участи[ея]|купить билет|tickets?|cost|билет", re.I)
OTHER_FORM = re.compile(r"call.for.papers|submit|speaker|submission|sponsor|подач|докладчик|партн[её]р", re.I)
ABOUT = re.compile(r"^(?:о конференции|о форуме|о мероприятии|about(?: the)? (?:conference|forum|event))", re.I)
BAD_DESCRIPTION = re.compile(r"cookie|политика конфиденциальности|<[^>]+>|https?://|\S+@\S+", re.I)
RATE_DEADLINE = re.compile(
    r"\b(?:the )?registration deadline is \d{1,2}:\d{2}"
    r"(?:\s+[^.!?]{1,60}?)? on the respective date\b",
    re.I,
)
RATE_RANGE = re.compile(
    rf"\blate\s*(?:{MONTH})\.?\s+\d{{1,2}}(?:,?\s+20\d\d)?"
    rf"\s*[-–—]\s*(?P<month>{MONTH})\.?\s+(?P<day>\d{{1,2}}),?\s+(?P<year>20\d\d)\b",
    re.I,
)
RATE_SECTION_END = re.compile(
    r"\b(?:pass types|registration types|what.s included|additional information)\b", re.I
)


def field(status, reason="", *, value=None, source=None):
    return {"status": status, **({"reason": reason} if reason else {}),
            **({"value": value} if value is not None else {}),
            **({"source": source} if source else {})}


def unavailable(reason):
    return {key: field("unavailable", reason) for key in KEYS}


class AnnouncementPage(Page):
    def __init__(self):
        super().__init__()
        self.meta = []
        self.about = []
        self.paragraphs = []
        self.base = ""
        self.block = []
        self.block_tag = ""
        self.in_about = False

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.hidden:
            return
        data = dict(attrs)
        if tag == "base" and not self.base:
            self.base = data.get("href") or ""
        if tag == "meta" and (data.get("property") or data.get("name")) in ("og:description", "description"):
            self.meta.append(data.get("content") or "")
        if tag in ("p", "h1", "h2", "h3", "h4"):
            self.block_tag, self.block = tag, []

    def handle_data(self, data):
        super().handle_data(data)
        if self.block_tag and not self.hidden:
            self.block.append(data)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == self.block_tag:
            content = " ".join(" ".join(self.block).split())
            if tag != "p":
                self.in_about = bool(ABOUT.search(content)) or (
                    self.in_about and content.casefold().startswith(("что такое ", "what is "))
                )
            else:
                self.paragraphs.append(content)
                if content.casefold() in ("о конференции", "о форуме", "about the conference"):
                    self.in_about = True
                elif self.in_about:
                    self.about.append(content)
            self.block_tag = ""


def official_excerpt(page, descriptions, seed):
    topical = re.compile(r"тем[аыу]|обсуд|посвящ[её]н|проектирован|explor|focus|cover|topics?|discuss", re.I)
    pattern = title_pattern(seed)
    named_paragraphs = [
        p for p in page.paragraphs if pattern.search(normalize(p)) and topical.search(p)
    ]
    for group in (descriptions, page.about, named_paragraphs, page.meta):
        for raw in group:
            text = " ".join(raw.split())
            if len(text) < 45 or BAD_DESCRIPTION.search(text):
                continue
            if group is page.meta and not topical.search(text):
                continue
            first = re.split(r"(?<=[.!?])\s+", text)[0]
            return first if 45 <= len(first) <= 350 else (
                text if len(text) <= 350 else text[:349].rsplit(" ", 1)[0] + "…"
            )
    return ""


def registration_links(page, source_url, native=()):
    host = urlsplit(source_url).hostname
    base = clean_url(source_url, page.base) if page.base else source_url
    if not base or urlsplit(base).hostname != host:
        base = source_url
    found = {}
    candidates = [
        (url, "registration")
        for url in sorted(native)
        if url.startswith(("https://", "/"))
    ] + page.links
    for href, label in candidates:
        url = clean_url(base, href)
        if not url or urlsplit(url).hostname != host or url == clean_url("", source_url):
            continue
        path = urlsplit(url).path
        if OTHER_FORM.search(label + " " + path) or not REGISTRATION.search(label + " " + path):
            continue
        found[url] = bool(REGISTRATION.search(path))
    return sorted(found, key=lambda url: not found[url])[:2]


def registration_snapshot(db, source_url, url):
    root = urlsplit(source_url).hostname
    policy = RobotFileParser()

    def guard(link):
        clean = clean_url("", link)
        if not clean or urlsplit(clean).hostname != root:
            raise ValueError("Ссылка ведёт на другой домен.")
        if policy.last_checked and not policy.can_fetch(USER_AGENT, clean):
            raise ValueError("robots.txt запрещает загрузку страницы регистрации.")

    try:
        robots, _ = fetch_bytes(urljoin(source_url, "/robots.txt"), guard=guard, timeout=5)
        policy.parse(robots.decode("utf-8", "replace").splitlines())
    except SourceHTTPError as exc:
        if exc.status not in (404, 410):
            raise
        policy.parse([])
    raw, final = fetch_bytes(url, guard=guard, timeout=5)
    page = Page()
    page.feed(raw.decode("utf-8", "replace"))
    snapshot(db, final, raw, "html")
    return final, " ".join(page.parts)


def rate_deadlines(text, start, end):
    """Find the last attendee tier only when the organizer also states the closing policy."""
    text = " ".join(text.split())
    closing = {}
    policies = list(RATE_DEADLINE.finditer(text))
    for index, policy in enumerate(policies):
        bound = policies[index + 1].start() if index + 1 < len(policies) else len(text)
        section = text[policy.end() : min(bound, policy.end() + 2000)]
        if stop := RATE_SECTION_END.search(section):
            section = section[:stop.start()]
        for tier in RATE_RANGE.finditer(section):
            try:
                day = parse_day(f"{tier['month']} {tier['day']} {tier['year']}")
            except (KeyError, ValueError):
                continue
            if day <= end and (start - day).days <= 366:
                closing[day.isoformat()] = f"{policy[0]} · {tier[0]}"
    return closing


def deadline_result(db, seed, page, source_url, texts, dates, native_links, zone, loader):
    span = dates.get("value", {})
    start = span.get("start")
    if not start or dates["status"] != "confirmed":
        return field("missing", "Сначала нужно подтвердить дату проведения.")
    end = span["end"]
    values = {}
    rates = {}
    problems = []
    date_conflict = False

    def add(url, chunks):
        nonlocal date_conflict
        value, proof = extract_deadline(chunks, start, zone, through=end)
        if value:
            values[value] = (url, proof["registrationDeadline"])
        if proof.get("deadlineConflict"):
            date_conflict = True

    add(source_url, texts)
    links = registration_links(page, source_url, native_links)
    for url in links if loader else ():
        try:
            final, text = loader(db, source_url, url)
        except SourceHTTPError as exc:
            problems.append(field("unavailable", f"Сайт регистрации вернул HTTP {exc.status}.", source=url))
            continue
        except (OSError, ValueError):
            problems.append(field("unavailable", "Не удалось безопасно загрузить страницу регистрации.", source=url))
            continue
        if not title_pattern(seed).search(normalize(text)) or str(seed.year) not in text:
            problems.append(field("missing", "На странице регистрации не удалось подтвердить выпуск.", source=final))
            continue
        add(final, [text])
        for value, quote in rate_deadlines(text, date.fromisoformat(start), date.fromisoformat(end)).items():
            rates[value] = (final, quote)
    if date_conflict or len(values) > 1 or len(rates) > 1 or (
        values and rates and next(iter(values))[:10] not in rates
    ):
        return field("conflict", "На страницах указаны разные сроки регистрации.")
    if values:
        value, (url, quote) = next(iter(values.items()))
        return {**field("confirmed", value=value, source=url), "quote": quote}
    if rates:
        value, (url, quote) = next(iter(rates.items()))
        return {
            **field("confirmed", "Подтверждена дата закрытия последнего тарифа. Время зависит от типа билета.", value=value, source=url),
            "quote": quote,
        }
    if problems:
        return problems[0]
    for href, label in page.links:
        target = clean_url(source_url, href)
        if (
            target
            and urlsplit(target).hostname != urlsplit(source_url).hostname
            and REGISTRATION.search(label + " " + urlsplit(target).path)
            and not OTHER_FORM.search(label + " " + urlsplit(target).path)
        ):
            return field(
                "unavailable",
                "Ссылка регистрации ведёт на внешний сайт, который требует проверки.",
                source=target,
            )
    return field("missing", "Не найден явный дедлайн регистрации участников.", source=links[0] if links else source_url)
