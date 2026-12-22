"""Private Telegram controls backed by the same plan and reminders as the web UI."""

import json
from datetime import timedelta
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from backend.app.catalog import MSK, parse_time
from . import reminders, team_attendance
from .conflicts import digest, schedule_key
from .contracts import ConflictReminders
from .planning import PlanInput
from .overview import display_date
from .event_decision import decide_event

HELP = (
    "/post — создать публикацию\n/my — мой план\n/catalog — ближайшие мероприятия\n/plan — подборка недели\n"
    "/alerts — включить личные напоминания\n/test — проверить доставку\n/quiet — только в сервисе\n"
    "/moscow · /spb · /both — города\n/conferences · /events · /all — разделы\n/stop — остановить рассылку"
)
PAGE = 6


def linked(conn, chat):
    row = conn.execute(
        "SELECT t.user_id FROM telegram_links t JOIN users u ON u.id=t.user_id WHERE t.chat_id=? AND u.active=1",
        (chat,),
    ).fetchone()
    return row[0] if row else None


def when(event):
    if not event.start:
        return "Дата уточняется"
    if event.end:
        return display_date(event).replace(" · весь день", " · время не указано")
    zone = ZoneInfo(event.eventZone) if event.eventZone else MSK
    start = parse_time(event.start).astimezone(zone)
    if event.allDay:
        return f"{start:%d.%m.%Y} · время не указано"
    return start.strftime("%d.%m.%Y · %H:%M ") + ("МСК" if zone == MSK else str(zone))


def queue(bot, uid, chat, key, text, buttons=(), **extra):
    # Only the small action index goes to Telegram. Bind it to the sent message.
    payload = {
        "owner": uid,
        "binding": bot.db.get_setting("bot-link:" + uid),
        "text": text,
        **extra,
    }
    if buttons:
        payload["actions"] = [action for _, action in buttons]
        payload["reply_markup"] = {
            "inline_keyboard": [
                [{"text": label[:60], "callback_data": f"mi:{idx}"}]
                for idx, (label, _) in enumerate(buttons)
            ]
        }
    with bot.db.connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO outbox(id,chat_id,payload,created_at) VALUES(?,?,?,?)",
            (key, chat, json.dumps(payload, ensure_ascii=False), bot.now().isoformat()),
        )


def list_events(bot, uid, chat, key, mode, page=0):
    plans = {p["event_id"]: p for p in bot.planning.state(uid)["plans"]}
    team = bot.db.get_setting(team_attendance.KEY, {})
    events = [
        e
        for e in bot.planning.entries(include_undated=True)
        if e.status != "cancelled"
        and (mode == "catalog" or plans.get(e.id, {}).get("decision", "none") != "none"
             or uid in team.get(e.id, {}).get("participantIds", []))
    ]
    events.sort(
        key=lambda e: (
            parse_time(e.start).timestamp() if e.start else float("inf"),
            e.title,
        )
    )
    page = min(page, max(0, (len(events) - 1) // PAGE))
    text = "Мой план" if mode == "my" else "Каталог мероприятий"
    buttons = []
    for e in events[page * PAGE : (page + 1) * PAGE]:
        tag = {"saved": "★ ", "going": "✓ "}.get(
            plans.get(e.id, {}).get("decision"), ""
        )
        buttons.append(
            (
                tag + (when(e)[:5] if e.start else "Дата уточняется") + " · " + e.title,
                {"op": "open", "id": e.id},
            )
        )
    if page:
        buttons.append(("← Назад", {"op": mode, "page": page - 1}))
    if (page + 1) * PAGE < len(events):
        buttons.append(("Далее →", {"op": mode, "page": page + 1}))
    if not buttons:
        text += " пока пуст. /catalog — выбрать мероприятие."
    else:
        text += f" · {len(events)}\n✓ или ★ — в личном плане\nВыберите мероприятие."
    queue(bot, uid, chat, key, text, buttons)


def card(bot, uid, chat, key, event, plan, notice=None, warning=None):
    decision = plan.get("decision", "none")
    readiness = notice["eventDecision"] if notice else decide_event(event, bot.now())
    date_review = readiness["reminder"] == "date_review"
    text = event.title[:300]
    if not date_review or not notice:
        prefix = "Последняя известная дата: " if readiness["status"] == "disputed" else ""
        text += "\n" + prefix + when(event)
    place = " · ".join(
        filter(
            None,
            [
                event.cityLabel
                or {
                    "moscow": "Москва",
                    "spb": "Санкт-Петербург",
                    "online": "Онлайн",
                }.get(event.city),
                event.venue or event.address,
            ],
        )
    )
    if place:
        text += "\n" + place[:180]
    if readiness["status"] != "ready" or event.isInternal:
        text += "\n" + readiness["reason"]
    text += (
        "\n"
        + {"going": "✓ В личном плане", "saved": "★ В личном плане", "none": "Вне личного плана"}[decision]
    )
    record = bot.db.get_setting(team_attendance.KEY, {}).get(event.id, {})
    with bot.db.connect() as conn:
        attendance = team_attendance.view(record, team_attendance.members(conn), uid)
        actor = conn.execute("SELECT role FROM users WHERE id=? AND active=1", (uid,)).fetchone()
    if label := team_attendance.LABELS.get(attendance["status"]):
        text += f"\n{label} · участников: {len(attendance['participants'])}"
    if attendance["assigned"]:
        text += "\nВы в списке участников организации."
    base = {
        "id": event.id,
        "revision": plan.get("revision", 0),
        "schedule": schedule_key(event),
    }
    buttons = []
    extra = {}
    if notice:
        text = ("⚠ Уточните сведения о мероприятии\n" if date_review else "⏰ Скоро в вашем плане\n") + text
        if notice["otherIds"]:
            text += "\n⚠ Возможное пересечение с другими событиями плана."
        if notice["google"]:
            text += "\n⚠ Занято в личном календаре Google."
        extra["notice"] = notice["id"]
        if parse_time(event.start) > bot.now() + timedelta(minutes=10):
            buttons.append(
                ("Отложить на 10 минут", {"op": "snooze", "notice": notice["id"]})
            )
        buttons.append(
            ("Скрыть напоминание", {"op": "dismiss", "notice": notice["id"]})
        )
    if warning:
        text += "\n⚠ Проверьте расписание"
        for c in warning["conflicts"][:5]:
            text += "\n• " + c["otherTitle"][:90] + " · " + c["reason"][:90]
            if c["durationMinutes"]:
                text += f" · {c['durationMinutes']:g} мин"
        if len(warning["conflicts"]) <= 5:
            buttons.append(
                (
                    "Сохранить все встречи",
                    {**base, "op": "going", "token": warning["token"]},
                )
            )
        else:
            text += "\nОткройте сервис для разбора всех пересечений."
    elif decision == "none":
        buttons.append(("Добавить в план", {**base, "op": "saved"}))
    if actor and actor[0] in ("admin", "editor") and not notice and not warning:
        for status, label in team_attendance.LABELS.items():
            buttons.append((label, {
                "op": "team_attendance", "id": event.id, "status": status,
                "teamRevision": attendance["revision"],
            }))
        if attendance["status"] != "none":
            buttons.append(("Снять командный статус", {
                "op": "team_attendance", "id": event.id, "status": "none",
                "teamRevision": attendance["revision"],
            }))
    if decision != "none":
        buttons.append(("Убрать из плана", {**base, "op": "none"}))
    buttons.append(("Мой план", {"op": "my", "page": 0}))
    if not event.isInternal:
        buttons.append(("Создать публикацию", {"op": "post"}))
    queue(bot, uid, chat, key, text, buttons, **extra)


def alert_settings(bot, conn, uid, chat, key, enable):
    minutes = reminders.preferences(conn, uid)
    if enable and not minutes:
        minutes = reminders.DEFAULT
    reminders.configure(
        bot.db,
        uid,
        ConflictReminders(
            channels={"in_app", "telegram"} if enable else {"in_app"},
            minutes_before=set(minutes),
        ),
    )
    text = (
        "Личные напоминания включены. Сроки можно изменить в сервисе."
        if enable
        else "Личные напоминания в Telegram выключены."
    )
    queue(bot, uid, chat, key, text)


def callback(bot, conn, query):
    message = query.get("message", {})
    chat = str(message.get("chat", {}).get("id", ""))
    if (
        not chat
        or message.get("chat", {}).get("type") != "private"
        or str(query.get("from", {}).get("id")) != chat
    ):
        return None
    uid = linked(conn, chat)
    data = query.get("data", "")
    if not uid or not data.startswith("mi:") or not data[3:].isdigit() or len(data) > 6:
        return None
    row = conn.execute(
        "SELECT payload,created_at FROM outbox WHERE chat_id=? AND message_id=? AND status='sent'",
        (chat, message.get("message_id")),
    ).fetchone()
    if not row or parse_time(row["created_at"]) + timedelta(days=7) <= bot.now():
        return None
    payload = json.loads(row["payload"])
    idx = int(data[3:])
    if (
        payload.get("owner") != uid
        or payload.get("binding") != bot.db.get_setting("bot-link:" + uid)
        or idx >= len(payload.get("actions", []))
    ):
        return None
    return uid, chat, payload["actions"][idx]


def apply(bot, conn, selection, key, check):
    uid, chat, action = selection
    op = action["op"]
    if op == "post":
        from .bot_publications import start

        start(bot, uid, chat, key)
        return "Выберите параметры публикации"
    if op == "publication":
        from .bot_publications import apply as publish

        return publish(bot, uid, chat, key, action)
    if op in ("my", "catalog"):
        list_events(bot, uid, chat, key, op, action["page"])
        return "Открываю список"
    if op in ("snooze", "dismiss"):
        current = reminders.inbox(bot.db, uid, at=bot.now(), year=bot.identity.config.catalog_year)
        if not any(n["id"] == action["notice"] for n in current["items"]):
            return "Напоминание уже обработано или устарело"
        reminders.respond(bot.db, uid, action["notice"], op, bot.now())
        return "Напомню через 10 минут" if op == "snooze" else "Напоминание скрыто"
    event = next(
        (e for e in bot.planning.entries(include_undated=True) if e.id == action["id"]),
        None,
    )
    if not event or event.status == "cancelled":
        return "Мероприятие недоступно"
    row = conn.execute(
        "SELECT * FROM plans WHERE user_id=? AND event_id=?", (uid, event.id)
    ).fetchone()
    plan = dict(row) if row else {}
    if op == "open":
        card(bot, uid, chat, key, event, plan)
        return "Карточка мероприятия"
    if op == "team_attendance":
        actor = conn.execute("SELECT id,role FROM users WHERE id=? AND active=1", (uid,)).fetchone()
        if not actor:
            return "Аккаунт недоступен."
        record = bot.db.get_setting(team_attendance.KEY, {}).get(event.id, {})
        team_attendance.update(bot.planning, event.id, dict(actor), team_attendance.AttendanceInput(
            status=action["status"], revision=action["teamRevision"],
            participantIds=[p for p in record.get("participantIds", [])
                            if p in team_attendance.members(conn)],
        ))
        card(bot, uid, chat, key, event, plan)
        return "Командное участие сохранено."
    if action["schedule"] != schedule_key(event) or action["revision"] != plan.get(
        "revision", 0
    ):
        card(bot, uid, chat, key, event, plan)
        return "Данные изменились. Проверьте новую карточку"
    if check and check["status"] == "unavailable":
        return "Не удалось проверить Google. Повторите позже или откройте сервис"
    value = PlanInput(
        decision=op,
        revision=action["revision"],
        note=plan.get("note", ""),
        visibility=plan.get("visibility", "private"),
        conflictToken=action.get("token"),
        resolution="keep" if action.get("token") else None,
    )
    try:
        # Keep the Telegram offset but roll back any rejected plan mutation.
        with conn.raw.begin_nested():
            result = bot.planning.put(uid, event.id, value, check)
    except HTTPException as error:
        if (
            isinstance(error.detail, dict)
            and error.detail.get("code") == "schedule_conflict"
        ):
            card(bot, uid, chat, key, event, plan, warning=error.detail)
            return "Обнаружено пересечение"
        raise
    updated = next(p for p in result["plans"] if p["event_id"] == event.id)
    card(bot, uid, chat, key, event, updated)
    return "План обновлён"


def schedule(bot):
    for sub in bot.db.rows("subscribers"):
        chat = sub["chatId"]
        if not sub["active"] or chat not in bot.allowed:
            continue
        with bot.db.connect() as conn:
            uid = linked(conn, chat)
            if not uid or not reminders.telegram_enabled(conn, uid):
                continue
            current = reminders.inbox(bot.db, uid, at=bot.now(), year=bot.identity.config.catalog_year)
            repeats = bot.db.get_setting("plan-inbox:" + uid, {}).get("repeats", {})
            for n in current["items"]:
                key = "alert:" + digest([uid, chat, n["id"], repeats.get(n["id"])])
                if conn.execute("SELECT 1 FROM outbox WHERE id=?", (key,)).fetchone():
                    continue
                row = conn.execute(
                    "SELECT e.payload,p.revision,p.decision FROM entries e LEFT JOIN plans p ON p.event_id=e.id AND p.user_id=? WHERE e.id=?",
                    (uid, n["eventId"]),
                ).fetchone()
                if row:
                    from backend.app.catalog import Entry

                    card(
                        bot,
                        uid,
                        chat,
                        key,
                        Entry.model_validate_json(row["payload"]),
                        {"decision": row["decision"] or "none", "revision": row["revision"] or 0},
                        notice=n,
                    )
