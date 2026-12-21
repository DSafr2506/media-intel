"""Render publication blocks. Only verified field values enter the event body."""

import re
from datetime import timezone
from urllib.parse import urlencode, urlsplit

from fastapi import HTTPException

from backend.app.deadlines import deadline_label, due_at
from backend.app.catalog import MSK, parse_time, verification

from .overview import clean, display_date

# Topic, audience and an optional English discussion prompt for the same topic.
TOPICS = {
    "ai": ("ИИ", "AI", "ML-инженерам", "ML engineers"),
    "recsys": (
        "Рекомендательные системы",
        "Recommender systems",
        "командам рекомендаций",
        "recommender teams",
    ),
    "it": ("ИТ", "IT", "ИТ-специалистам", "IT professionals"),
    "startups": ("Стартапы", "Startups", "основателям стартапов", "founders"),
    "marketing": (
        "Маркетинг и PR",
        "Marketing and PR",
        "маркетологам и PR-командам",
        "marketing and PR teams",
    ),
    "media": ("Медиа", "Media", "редакторам", "editors"),
    "business": ("Бизнес", "Business", "руководителям", "managers"),
    "science": ("Наука", "Research", "исследователям", "researchers"),
}
GREETINGS = {
    "team": ("Коллеги, добрый день!", "Hello, team!"),
    "friendly": ("Всем привет!", "Hi everyone!"),
    "business": ("Добрый день, коллеги.", "Dear colleagues,"),
    "neutral": ("Календарь мероприятий", "Events calendar"),
    "engaging": (
        "Коллеги, куда пойдём вместе?",
        "Which events should we attend together?",
    ),
}
KINDS = {
    "conference": ("Конференции и саммиты", "Conferences and summits"),
    "summit": ("Саммиты", "Summits"),
    "local": ("Ивенты", "Local events"),
    "all": ("Мероприятия", "Events"),
}
HEADINGS = {
    "reminder": ("Регистрация скоро закроется", "Registration deadlines"),
    "recommend": ("Что стоит посетить", "Our picks"),
    "weekly": ("План недели", "Weekly plan"),
    "quarter": ("План на три месяца", "Three-month plan"),
    "short": ("Дайджест", "Digest"),
    "extended": ("Подробный обзор", "In depth"),
    "single": ("Анонс", "Spotlight"),
}


def calendar_link(e):
    def value(text):
        dt = parse_time(text)
        return (
            dt.strftime("%Y%m%d")
            if e.allDay
            else dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        )

    return "https://calendar.google.com/calendar/render?" + urlencode(
        dict(
            action="TEMPLATE",
            text=clean(e.title, 180),
            dates=value(e.start) + "/" + value(e.end),
            location=clean(e.address, 180),
            details=e.sourceUrl,
        )
    )


def english_summary(brief):
    quote = brief.get("aiQuote", "")
    if re.search(r"[a-zA-Z]{3}", quote) and not re.search(
        r"[а-яА-ЯёЁ0-9]|https?://", quote, re.I
    ):
        return clean(re.split(r"(?<=[.!?])\s", quote)[0], 220)
    return ""


def card(e, number, brief, opt, at, speakers):
    en = opt.language == "en"

    def tr(a, b):
        return b if en else a

    sections = opt.sections
    icons = opt.emoji and opt.channel not in ("email", "manager")
    lines = [(f"{number}. " if number else "") + clean(e.title, 180)]
    status = verification(e, at)[0]
    manual = e.evidence.get("manualConfirmedBy")
    if status == "cancelled":
        lines.append(tr("Мероприятие отменено", "Event cancelled"))
    elif manual:
        lines.append(tr("Подтверждено вручную", "Manually confirmed"))
    elif status != "verified":
        lines.append(tr("Сведения требуют подтверждения", "Details await confirmation"))
    if "date" in sections:
        when = (
            display_date(e)
            if e.start and e.end
            else tr("Дата уточняется", "Date to be announced")
        )
        if en:
            when = when.replace("весь день", "all day").replace("МСК", "MSK")
        lines.append(("📅 " if icons else "") + when)
    if "place" in sections:
        city = {
            "moscow": tr("Москва", "Moscow"),
            "spb": tr("Санкт-Петербург", "Saint Petersburg"),
            "online": tr("Онлайн", "Online"),
        }.get(e.city, e.cityLabel)
        lines.append(
            ("📍 " if icons else "")
            + (clean(" · ".join(filter(None, [city, e.address])), 220) or tr("Город уточняется", "City to be announced"))
        )
    summary = english_summary(brief) if en else brief.get("aiDescription")
    if "summary" in sections:
        if summary:
            lines.append(summary)
        elif not en and e.description:
            lines.append("По данным карточки · " + clean(e.description, 200 if opt.format == "short" else 450))
        else:
            lines.append(tr("Описание уточняется", "Description to be announced"))
    tags = [TOPICS[k] for k in e.topics if k in TOPICS]
    if "topics" in sections and tags:
        lines.append(tr("Темы", "Topics") + " · " + ", ".join(t[int(en)] for t in tags))
    if "speakers" in sections and speakers:
        lines.append(tr("Спикеры", "Speakers") + " · " + ", ".join(speakers))
    if "audience" in sections and tags:
        lines.append(
            tr("Может быть интересно", "Suggested for")
            + " · "
            + ", ".join(t[2 + int(en)] for t in tags)
        )
    if "benefit" in sections and brief.get("aiQuestion"):
        lines.append(
            tr(
                "Для команды · " + brief["aiQuestion"],
                "For discussion · Which ideas could we test in our next project?",
            )
        )
    if "price" in sections and e.price and e.price != "Стоимость уточняется":
        price = clean(e.price, 90)
        lines.append(
            ("🎟 " if icons else tr("Участие · ", "Admission · "))
            + ("Free" if en and price.lower() == "бесплатно" else price)
        )
    if "deadline" in sections and e.registrationDeadline and status == "verified":
        due = due_at(e)
        label = deadline_label(e)
        lines.append(
            ("⏳ " if icons else "")
            + (
                tr(
                    f"Регистрация до {label}",
                    "Register by " + label.replace("МСК", "MSK"),
                )
                if due > at
                else tr("Регистрация завершена", "Registration closed")
            )
        )
    elif "deadline" in sections and e.service == "conference":
        lines.append(tr("Срок регистрации уточняется", "Registration deadline to be confirmed"))
    if "links" in sections:
        if e.registrationUrl.startswith("https://"):
            lines.append(tr("Регистрация", "Register") + " — " + e.registrationUrl)
        if e.sourceUrl.startswith("https://") and e.sourceUrl != e.registrationUrl:
            lines.append(tr("Программа", "Program") + " — " + e.sourceUrl)
    if "calendar" in sections and e.start and e.end and status == "verified":
        lines.append(
            tr("В Google Календарь", "Add to Google Calendar")
            + " — "
            + calendar_link(e)
        )
    if "tags" in sections:
        lines.append(
            " ".join("#" + k for k in e.topics if k in TOPICS) or "#" + e.service
        )
    return "\n".join(lines)


def render(state):
    opt = state["choice"]
    items = state["selected"]
    en = int(opt.language == "en")

    def tr(a, b):
        return b if en else a

    kind = KINDS[opt.service][en]
    heading = HEADINGS.get(opt.format)
    title = (
        (heading[en] + " · " if heading else "")
        + kind
        + f" · {opt.start:%d.%m.%Y}–{opt.end:%d.%m.%Y}"
    )
    if opt.variant == 1:
        title = tr("В календаре команды", "Team calendar") + " · " + title
    elif opt.variant == 2:
        title = tr("Куда пойти", "Where to go") + " · " + title
    intro = []
    if opt.channel == "email":
        intro.append(tr("Тема письма — ", "Subject — ") + title)
    if opt.opening.strip():
        intro.append(opt.opening.strip())
    elif "greeting" in opt.sections:
        intro.append(
            GREETINGS[opt.style][en]
            + (
                " 👋"
                if opt.emoji
                and opt.style in ("friendly", "team")
                and opt.channel in ("chat", "telegram")
                else ""
            )
        )
    if opt.channel != "email":
        intro.append(title)
    if "count" in opt.sections:
        intro.append(
            [
                tr("Мероприятий в подборке", "Events selected"),
                tr("В этом выпуске", "In this edition"),
                tr("В центре внимания", "In focus"),
            ][opt.variant]
            + f" — {len(items)}."
        )
    if opt.channel == "manager":
        intro.append(
            tr("Для планирования участия команды.", "For team attendance planning.")
        )
    if opt.channel == "portal":
        intro.append(
            tr("Материал для внутреннего портала.", "Internal events bulletin.")
        )
    closing = []
    if opt.closing.strip():
        closing.append(opt.closing.strip())
    elif "cta" in opt.sections:
        closing.append(
            [
                tr(
                    "Что заинтересовало? Напишите в ответ название мероприятия и темы, которые хотите обсудить.",
                    "Reply with the event and topics that interest you.",
                ),
                tr(
                    "Кто планирует участвовать? Давайте согласуем планы.",
                    "Planning to attend? Let’s coordinate.",
                ),
                tr(
                    "Какие доклады стоит разобрать вместе с командой?",
                    "Which talks should we discuss as a team?",
                ),
            ][opt.variant]
        )
    if "service" in opt.sections and urlsplit(state["url"]).hostname not in (
        "localhost",
        "127.0.0.1",
        "::1",
    ):
        closing.append(
            tr("Полная подборка и календарь", "Full list and calendar")
            + " — "
            + state["url"]
        )
    checked = min(
        (parse_time(e.checkedAt) for e in items if e.checkedAt), default=state["at"]
    ).astimezone(MSK)
    all_verified = all(verification(e, state["at"])[0] == "verified" for e in items)
    closing.append(
        tr(
            f"Информация проверена на {checked:%d.%m.%Y}. Перед регистрацией уточните условия у организатора.",
            f"Checked on {checked:%d.%m.%Y}. Confirm details with the organizer before registering.",
        )
        if all_verified
        else tr(
            "Подборка содержит предварительные сведения. Даты и условия уточняйте у организаторов. События без даты могут оказаться за пределами выбранного периода.",
            "This list includes preliminary information. Confirm dates and conditions with organizers. Undated events may fall outside the selected period.",
        )
    )
    parts = []
    current = "\n\n".join(intro)
    limit = {
        "telegram": 3900,
        "chat": 3900,
        "email": 12000,
        "portal": 15000,
        "manager": 5000,
    }[opt.channel]

    def size(text):
        return len(text.encode("utf-16-le")) // 2

    for i, block in enumerate(state["cards"]):
        if size(current + "\n\n" + block) > limit:
            if i == 0 or size(title + "\n\n" + block) > limit:
                raise HTTPException(
                    422,
                    "Слишком длинная карточка. Уберите дополнительные блоки или выберите другую площадку.",
                )
            parts.append(current)
            current = title
        current += "\n\n" + block
    last = "\n\n".join(closing)
    if size(current + "\n\n" + last) > limit:
        parts.append(current)
        current = last
    else:
        current += "\n\n" + last
    return parts + [current]
