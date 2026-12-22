"""A per-user publication wizard. Uses the shared publication graph."""

from datetime import timedelta
from . import bot_plan
from .identity import identifier
from .publication_options import Options, Publication, periods
from .publications import publication
from .confirmations import annotate

PAGE = 6
MAX_SELECTED = 20


def state_key(uid):
    return "bot-publication:" + uid


def action(state, op, **values):
    return {
        "op": "publication",
        "step": op,
        "session": state["session"],
        "revision": state["revision"],
        **values,
    }


def start(bot, uid, chat, key):
    state = {
        "session": identifier(),
        "revision": 1,
        "ids": [],
        "period": "quarter",
        "service": "conference",
        "format": "standard",
        "expires": (bot.now() + timedelta(hours=1)).isoformat(),
    }
    bot.db.setting(state_key(uid), state)
    show(bot, uid, chat, key, state, "settings")


def options(bot, state):
    bounds = periods(bot.now(), bot.identity.config.catalog_year)
    end = {
        "week": min(bounds["start"] + timedelta(days=6), bounds["limit"]),
        "fortnight": min(bounds["start"] + timedelta(days=13), bounds["limit"]),
        "quarter": bounds["conference"],
        "year": bounds["limit"],
    }[state["period"]]
    return Options(
        service=state["service"],
        start=bounds["start"],
        end=end,
        format=state["format"],
        channel="telegram",
        overlaps="allow",
        sections=[
            "greeting",
            "count",
            "date",
            "place",
            "summary",
            "price",
            "deadline",
            "links",
            "cta",
        ],
    )


def candidates(bot, state):
    return publication(
        bot.identity.config,
        bot.db,
        bot.planning.entries(include_undated=True),
        options(bot, state),
        bot.now(),
    )["ids"]


def confirmed_entries(bot):
    confirmations = bot.db.get_setting("event-confirmations", {})
    return [
        annotate(entry, confirmations)
        for entry in bot.planning.entries(include_undated=True)
    ]


def show(bot, uid, chat, key, state, screen="settings", page=0):
    buttons = []
    opt = options(bot, state)
    if screen == "settings":
        text = f"Создать публикацию\nПериод {opt.start:%d.%m.%Y} — {opt.end:%d.%m.%Y}\nВыберите раздел, период и объём описаний."
        for value, label in [
            ("conference", "Конференции и саммиты"),
            ("local", "Ивенты"),
            ("all", "Все разделы"),
        ]:
            buttons.append(
                (
                    ("✓ " if state["service"] == value else "") + label,
                    action(state, "set", field="service", value=value),
                )
            )
        for value, label in [
            ("week", "Неделя"),
            ("fortnight", "Две недели"),
            ("quarter", "Три месяца"),
            ("year", "Весь год"),
        ]:
            buttons.append(
                (
                    ("✓ " if state["period"] == value else "") + label,
                    action(state, "set", field="period", value=value),
                )
            )
        for value, label in [
            ("short", "Короткие описания"),
            ("standard", "Обычные описания"),
        ]:
            buttons.append(
                (
                    ("✓ " if state["format"] == value else "") + label,
                    action(state, "set", field="format", value=value),
                )
            )
        buttons.append(("Выбрать мероприятия", action(state, "select", page=0)))
    else:
        ids = candidates(bot, state)
        by_id = {e.id: e for e in bot.planning.entries(include_undated=True)}
        page = min(max(0, page), max(0, (len(ids) - 1) // PAGE))
        text = f"Выберите мероприятия · {len(ids)} найдено\nОтмечено {len(state['ids'])} из {MAX_SELECTED}.\nСведения без подтверждения будут помечены в тексте."
        for eid in ids[page * PAGE : (page + 1) * PAGE]:
            e = by_id[eid]
            buttons.append(
                (
                    ("✅ " if eid in state["ids"] else "☐ ") + e.title,
                    action(state, "toggle", id=eid, page=page),
                )
            )
        if page:
            buttons.append(("← Назад", action(state, "select", page=page - 1)))
        if (page + 1) * PAGE < len(ids):
            buttons.append(("Далее →", action(state, "select", page=page + 1)))
        if ids and len(ids) <= MAX_SELECTED:
            buttons.append(("Выбрать все", action(state, "all")))
        buttons.extend(
            [
                ("Сформировать сообщение", action(state, "generate")),
                ("Изменить параметры", action(state, "settings")),
            ]
        )
    bot_plan.queue(bot, uid, chat, key, text, buttons)


def apply(bot, uid, chat, key, choice):
    state = bot.db.get_setting(state_key(uid))
    if (
        not state
        or state["expires"] <= bot.now().isoformat()
        or any(choice.get(k) != state[k] for k in ("session", "revision"))
    ):
        return "Выбор изменился или истёк. Откройте /post заново"
    state = {**state, "revision": state["revision"] + 1}
    step = choice["step"]
    screen = "select"
    page = choice.get("page", 0)
    if step == "set":
        state[choice["field"]] = choice["value"]
        if choice["field"] != "format":
            eligible = set(candidates(bot, state))
            state["ids"] = [eid for eid in state["ids"] if eid in eligible]
        screen = "settings"
    elif step == "settings":
        screen = "settings"
    elif step == "toggle":
        ids = candidates(bot, state)
        eid = choice["id"]
        if eid not in ids:
            return "Карточка изменилась. Выберите мероприятия заново"
        if eid in state["ids"]:
            state["ids"] = [i for i in state["ids"] if i != eid]
        elif len(state["ids"]) < MAX_SELECTED:
            state["ids"] = [*state["ids"], eid]
        else:
            return "В одной публикации можно выбрать до 20 мероприятий"
    elif step == "all":
        ids = candidates(bot, state)
        if len(ids) > MAX_SELECTED:
            return "Выберите до 20 мероприятий"
        state["ids"] = ids
    elif step == "generate":
        if not state["ids"]:
            return "Сначала отметьте мероприятия"
        result = publication(
            bot.identity.config,
            bot.db,
            confirmed_entries(bot),
            Publication(**options(bot, state).model_dump(), ids=state["ids"]),
            bot.now(),
        )
        for i, part in enumerate(result["parts"]):
            bot_plan.queue(bot, uid, chat, f"{key}:part:{i:04d}", part)
        bot_plan.queue(
            bot,
            uid,
            chat,
            f"{key}:ready",
            f"Готово · {result['count']} мероприятий. Сообщения выше можно скопировать или переслать.",
            [
                ("Изменить выбор", action(state, "select", page=0)),
                ("Изменить параметры", action(state, "settings")),
            ],
        )
        bot.db.setting(state_key(uid), state)
        return "Сообщение сформировано"
    bot.db.setting(state_key(uid), state)
    show(bot, uid, chat, key, state, screen, page)
    return "Выбор обновлён"
