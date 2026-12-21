import hashlib
import json
from datetime import datetime, time, timedelta
import httpx
from .catalog import Entry, MSK, current_time
from .plans import matches, split_message, weekly_plan, week_bounds


class NotificationQueue:
    def __init__(self, db, allowed=(), now=current_time):
        self.db, self.allowed, self.now = db, {str(c) for c in allowed}, now

    def queue(self, key, chat, text, *, context=None):
        with self.db.connect() as conn:
            for i, part in enumerate(split_message(text)):
                conn.execute(
                    "INSERT OR IGNORE INTO outbox(id,chat_id,payload,created_at) VALUES(?,?,?,?)",
                    (
                        f"{key}:{i:04d}",
                        str(chat),
                        json.dumps({**(context or {}), "text": part}, ensure_ascii=False),
                        self.now().isoformat(),
                    ),
                )

    def queue_change(self, old, new):
        if old is None or old.isDemo or new.isDemo or not new.sourceOfficial:
            return
        changed = [
            (label, getattr(old, field), getattr(new, field))
            for field, label in [
                ("start", "Начало"),
                ("end", "Окончание"),
                ("address", "Адрес"),
                ("status", "Статус"),
            ]
        ]
        changed = [(label, a, b) for label, a, b in changed if a != b]
        if not changed:
            return
        # A refreshed observation time is a new revision, even if a time later reverts to an old value.
        revision = hashlib.sha256(
            json.dumps([new.id, changed, new.checkedAt], ensure_ascii=False).encode()
        ).hexdigest()

        def display(label, value):
            if not value:
                return "не указано"
            if label == "Статус":
                return {
                    "active": "проведение подтверждено",
                    "pending": "требуется проверка",
                    "cancelled": "отменено",
                    "disputed": "противоречие",
                }.get(value, value)
            if label in {"Начало", "Окончание"}:
                from .catalog import parse_time

                return parse_time(value).astimezone(MSK).strftime("%d.%m.%Y %H:%M МСК")
            return value

        detail = "\n".join(
            f"{label}: {display(label, a)} → {display(label, b)}"
            for label, a, b in changed
        )
        text = f"Сведения изменились, проверьте актуальность.\nИзменение мероприятия: {new.title}\n{detail}\nИсточник: {new.sourceUrl}\nПроверьте планы участия."
        for sub in self.db.rows("subscribers"):
            if (
                sub["active"]
                and sub["chatId"] in self.allowed
                and (matches(new, sub) or matches(old, sub))
            ):
                self.queue(f"change:{revision}:{sub['chatId']}", sub["chatId"], text)


class BotWorker(NotificationQueue):
    def __init__(self, db, token="", allowed=(), public_url="", now=current_time):
        super().__init__(db, allowed, now)
        self.token = token
        self.public_url, self.now = public_url.rstrip("/"), now
        self.username, self.error = "", ""
        self.client = httpx.AsyncClient(timeout=15, trust_env=False)
        # A process interrupted after sending might have delivered the message. Do not retry blindly.
        with db.connect() as conn:
            conn.execute(
                "UPDATE outbox SET status='uncertain', error='Процесс прерван во время отправки; проверьте доставку' WHERE status='sending'"
            )

    async def close(self):
        await self.client.aclose()

    def entries(self):
        return [
            Entry.model_validate(x)
            for x in self.db.rows("entries")
            if not x.get("isDemo")
        ]

    async def api(self, method, payload):
        response = await self.client.post(
            f"https://api.telegram.org/bot{self.token}/{method}", json=payload
        )
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Некорректный ответ Telegram")
        return data

    async def poll(self):
        if not self.token:
            return
        offset = self.db.get_setting("telegram_offset", 0)
        result = await self.api(
            "getUpdates",
            {"offset": offset, "timeout": 0, "allowed_updates": ["message"]},
        )
        if not result.get("ok"):
            self.error = "Telegram не принимает запросы. Проверьте токен и отсутствие другого обработчика бота."
            return
        self.error = ""
        for update in result.get("result", []):
            message = update.get("message", {})
            chat = str(message.get("chat", {}).get("id", ""))
            raw = message.get("text", "").strip().split()
            command = raw[0].split("@")[0] if raw else ""
            uid = update["update_id"]
            sub = next(
                (x for x in self.db.rows("subscribers") if x["chatId"] == chat),
                {
                    "chatId": chat,
                    "cities": ["moscow"],
                    "services": ["conference", "local"],
                    "topics": [],
                    "active": False,
                },
            )
            text = ""
            if command == "/id":
                text = f"Ваш chat_id: {chat}. Передайте его администратору для подключения."
            elif chat not in self.allowed:
                if command.startswith("/"):
                    text = "Доступ к рабочему боту ограничен. Команда /id покажет ID для подключения администратором."
            elif command == "/stop":
                sub["active"] = False
                self.db.put("subscribers", chat, sub)
                text = "Рассылка отключена. /start — подключить снова."
            elif command in {
                "/start",
                "/moscow",
                "/spb",
                "/both",
                "/conferences",
                "/events",
                "/all",
            }:
                if command == "/start":
                    sub["active"] = True
                if command in {"/moscow", "/spb", "/both"}:
                    sub["cities"] = {
                        "/moscow": ["moscow"],
                        "/spb": ["spb"],
                        "/both": ["moscow", "spb"],
                    }[command]
                if command in {"/conferences", "/events", "/all"}:
                    sub["services"] = {
                        "/conferences": ["conference"],
                        "/events": ["local"],
                        "/all": ["conference", "local"],
                    }[command]
                self.db.put("subscribers", chat, sub)
                schedule = self.db.get_setting("schedule", {"hour": 9, "minute": 0})
                text = (
                    f"План по понедельникам в {schedule['hour']:02}:{schedule['minute']:02} МСК. "
                    "/moscow — Москва; /spb — Петербург; /both — оба города. "
                    "/conferences — конференции; /events — ивенты; /all — оба раздела. "
                    "/plan — план сейчас; /stop — отписка. "
                    + (
                        "Подписка включена."
                        if sub["active"]
                        else "Подписка отключена; /start — включить."
                    )
                )
            elif command == "/plan":
                if sub["active"]:
                    now = self.now()
                    text = weekly_plan(
                        self.entries(),
                        sub,
                        now.astimezone(MSK).date(),
                        now,
                        self.public_url,
                    )["text"]
                else:
                    text = "Сначала подключитесь: /start."
            if text:
                self.queue(f"command:{uid}", chat, text)
            self.db.setting("telegram_offset", uid + 1)

    def schedule_weekly(self):
        now = self.now()
        local = now.astimezone(MSK)
        monday, _ = week_bounds(local.date())
        schedule = self.db.get_setting("schedule", {"hour": 9, "minute": 0})
        due = datetime.combine(monday, time(schedule["hour"], schedule["minute"]), MSK)
        # Catch up this week's Monday plan after a restart; the persistent key prevents repeats.
        if local < due:
            return
        for sub in self.db.rows("subscribers"):
            if sub["active"] and sub["chatId"] in self.allowed:
                plan = weekly_plan(self.weekly_entries(), sub, monday, now, self.public_url)
                text = plan["text"]
                if local.weekday() > 0:
                    text = (
                        "План текущей недели · доставка после планового времени\n"
                        + text
                    )
                self.queue(f"weekly:{monday}:{sub['chatId']}", sub["chatId"], text)

    def weekly_entries(self):
        return self.entries()

    def can_deliver(self, row, payload):
        return True

    async def deliver(self):
        if not self.token:
            return
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM outbox WHERE status='pending' AND (retry_at IS NULL OR retry_at<=?) ORDER BY created_at,id LIMIT 10",
                (self.now().isoformat(),),
            ).fetchall()
        for row in rows:
            payload = json.loads(row["payload"])
            if not self.can_deliver(row, payload):
                with self.db.connect() as conn:
                    conn.execute("UPDATE outbox SET status='cancelled' WHERE id=? AND status='pending'",(row["id"],))
                continue
            # Re-check /stop and administrator access immediately before sending scheduled messages.
            if row["id"].startswith(("weekly:", "change:")):
                sub = next(
                    (
                        s
                        for s in self.db.rows("subscribers")
                        if s["chatId"] == row["chat_id"]
                    ),
                    None,
                )
                if not sub or not sub["active"] or row["chat_id"] not in self.allowed:
                    with self.db.connect() as conn:
                        conn.execute(
                            "UPDATE outbox SET status='cancelled' WHERE id=?",
                            (row["id"],),
                        )
                    continue
            with self.db.connect() as conn:
                claimed = conn.execute(
                    "UPDATE outbox SET status='sending',attempts=attempts+1 WHERE id=? AND status='pending'",
                    (row["id"],),
                ).rowcount
            if not claimed:
                continue
            state, message_id, error, retry = "uncertain", None, "", None
            try:
                result = await self.api(
                    "sendMessage",
                    {
                        "chat_id": row["chat_id"],
                        "text": payload["text"],
                        **({"reply_markup": payload["reply_markup"]} if "reply_markup" in payload else {}),
                        "link_preview_options": {"is_disabled": True},
                    },
                )
                if result.get("ok"):
                    state, message_id = "sent", result["result"]["message_id"]
                elif result.get("error_code") == 429:
                    state = "pending"
                    seconds = max(
                        1,
                        min(
                            int(result.get("parameters", {}).get("retry_after", 60)),
                            86400,
                        ),
                    )
                    retry = (self.now() + timedelta(seconds=seconds)).isoformat()
                    error = "Лимит Telegram, ожидается повтор"
                else:
                    state, error = (
                        "failed",
                        f"Ошибка Telegram {result.get('error_code', 'unknown')}",
                    )
            except Exception:
                error = "Исход отправки неизвестен. Автоповтор отключён, чтобы не создать дубликат."
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE outbox SET status=?,message_id=?,error=?,retry_at=? WHERE id=?",
                    (state, message_id, error, retry, row["id"]),
                )

    async def tick(self):
        if not self.token:
            return
        try:
            if not self.username:
                info = await self.api("getMe", {})
                if not info.get("ok"):
                    self.error = "Токен Telegram не принят"
                    return
                self.username = info["result"]["username"]
            await self.poll()
            self.schedule_weekly()
            await self.deliver()
        except Exception:
            # Do not log request URLs: they contain the bot token.
            self.error = (
                "Telegram временно недоступен. Проверьте соединение и настройки."
            )

    def status(self):
        with self.db.connect() as conn:
            counts = {
                r["status"]: r["n"]
                for r in conn.execute(
                    "SELECT status,COUNT(*) n FROM outbox GROUP BY status"
                )
            }
            recent = [
                dict(r)
                for r in conn.execute(
                    "SELECT status,attempts,error,created_at FROM outbox ORDER BY created_at DESC LIMIT 10"
                )
            ]
        return {
            "configured": bool(self.token),
            "connected": bool(self.username),
            "username": self.username,
            "error": self.error,
            "subscribers": sum(
                s["active"] and s["chatId"] in self.allowed
                for s in self.db.rows("subscribers")
            ),
            "allowedChats": len(self.allowed),
            "deliveries": counts,
            "recent": recent,
            "schedule": self.db.get_setting("schedule", {"hour": 9, "minute": 0}),
            "timezone": "Europe/Moscow",
        }
