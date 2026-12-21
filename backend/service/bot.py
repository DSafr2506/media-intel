"""Existing delivery guarantees, with account linking and shared subscriptions."""

import asyncio
import secrets
from fastapi import HTTPException
from . import bot_plan, reminders, bot_publications
from .planning import Planning
from .google_busy import availability
from .google_calendar import GoogleCalendar
from .overview import Overview
from backend.app.telegram import BotWorker
from backend.app.plans import weekly_plan
from backend.app.catalog import MSK


class TeamBot(BotWorker):
    def __init__(self, storage, token, identity, public_url):
        self.identity = identity
        self.planning = Planning(storage, identity)
        self.google = GoogleCalendar(
            storage, identity.config, self.planning, Overview(storage, self.planning)
        )
        super().__init__(storage, token, (), public_url)
        self.refresh_allowed()

    def refresh_allowed(self):
        with self.db.connect() as conn:
            self.allowed = {
                row["chat_id"]
                for row in conn.execute(
                    "SELECT t.chat_id FROM telegram_links t JOIN users u ON u.id=t.user_id WHERE u.active=1"
                )
            }

    def weekly_entries(self):
        return self.planning.entries()

    async def poll(self):
        if not self.token:
            return
        offset = self.db.get_setting("telegram_offset", 0)
        result = await self.api(
            "getUpdates",
            {
                "offset": offset,
                "timeout": 0,
                "allowed_updates": ["message", "callback_query"],
            },
        )
        if not result.get("ok"):
            self.error = "Telegram не принимает обновления"
            return
        self.error = ""
        for update in result.get("result", []):
            if "callback_query" in update:
                await self.handle_callback(update)
                continue
            message = update.get("message", {})
            chat = str(message.get("chat", {}).get("id", ""))
            sender = str(message.get("from", {}).get("id", ""))
            words = message.get("text", "").strip().split()
            command = words[0].split("@")[0] if words else ""
            with self.db.connect() as conn:
                self.db.lock(conn)
                if update["update_id"] < self.db.get_setting("telegram_offset", 0):
                    continue
                self.refresh_allowed()
                text = ""
                if (
                    not chat
                    or message.get("chat", {}).get("type") != "private"
                    or sender != chat
                ):
                    self.db.setting("telegram_offset", update["update_id"] + 1)
                    continue
                elif command == "/start" and len(words) == 2:
                    try:
                        user_id = self.identity.consume_pairing(
                            words[1], "telegram", conn
                        )
                        linked = conn.execute(
                            "SELECT user_id FROM telegram_links WHERE chat_id=?",
                            (chat,),
                        ).fetchone()
                        if linked and linked["user_id"] != user_id:
                            text = "Этот Telegram уже связан с другим аккаунтом. Сначала отключите прежнюю связь."
                        else:
                            previous = conn.execute(
                                "SELECT chat_id FROM telegram_links WHERE user_id=?",
                                (user_id,),
                            ).fetchone()
                            if previous and previous["chat_id"] != chat:
                                conn.execute(
                                    "DELETE FROM subscribers WHERE chat_id=?",
                                    (previous["chat_id"],),
                                )
                            conn.execute(
                                "INSERT INTO telegram_links(user_id,chat_id) VALUES(?,?) "
                                "ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id",
                                (user_id, chat),
                            )
                            previous_settings = next(
                                (
                                    s
                                    for s in self.db.rows("subscribers")
                                    if s["chatId"] == chat
                                ),
                                {
                                    "cities": ["moscow"],
                                    "services": ["conference", "local"],
                                    "topics": [],
                                },
                            )
                            self.db.put(
                                "subscribers",
                                chat,
                                {**previous_settings, "chatId": chat, "active": True},
                            )
                            self.db.setting(
                                "bot-link:" + user_id, secrets.token_hex(16)
                            )
                            if previous and previous["chat_id"] != chat:
                                conn.execute(
                                    "UPDATE notification_preferences SET channels=? WHERE user_id=?",
                                    ('["in_app"]', user_id),
                                )
                            self.identity.audit(user_id, "telegram.link", user_id)
                            text = "Аккаунт подключён.\n" + bot_plan.HELP
                    except HTTPException:
                        text = "Ссылка истекла. Создайте новую в настройках сервиса."
                elif chat not in self.allowed:
                    text = (
                        "Откройте настройки Media Intel и нажмите «Подключить Telegram»."
                        if command.startswith("/")
                        else ""
                    )
                else:
                    sub = next(
                        (s for s in self.db.rows("subscribers") if s["chatId"] == chat),
                        {
                            "chatId": chat,
                            "cities": ["moscow"],
                            "services": ["conference", "local"],
                            "topics": [],
                            "active": False,
                        },
                    )
                    uid = bot_plan.linked(conn, chat)
                    key = f"command:{update['update_id']}"
                    if command in ("/post", "/publish"):
                        bot_publications.start(self, uid, chat, key)
                    elif command in ("/my", "/catalog"):
                        bot_plan.list_events(self, uid, chat, key, command[1:])
                    elif command in ("/alerts", "/quiet"):
                        if command == "/alerts" and not sub["active"]:
                            text = "Сначала возобновите подписку командой /start."
                        else:
                            bot_plan.alert_settings(
                                self, conn, uid, chat, key, command == "/alerts"
                            )
                    elif command in ("/stop", "/start"):
                        sub["active"] = command == "/start"
                        text = (
                            "Подписка включена."
                            if sub["active"]
                            else "Дайджест и личные уведомления в Telegram на паузе. "
                            "/start — возобновить. Разовый просмотр доступен через /plan."
                        )
                    elif command in ("/moscow", "/spb", "/both"):
                        sub["cities"] = {
                            "/moscow": ["moscow"],
                            "/spb": ["spb"],
                            "/both": ["moscow", "spb"],
                        }[command]
                        text = "Город обновлён. Настройки синхронизированы с сервисом."
                    elif command in ("/conferences", "/events", "/all"):
                        sub["services"] = {
                            "/conferences": ["conference"],
                            "/events": ["local"],
                            "/all": ["conference", "local"],
                        }[command]
                        text = "Разделы обновлены."
                    elif command == "/plan":
                        text = (
                            weekly_plan(
                                self.weekly_entries(),
                                sub,
                                self.now().astimezone(MSK).date(),
                                self.now(),
                                self.public_url,
                            )["text"]
                        )
                    elif command == "/test":
                        status = (
                            "Автоматическая рассылка включена."
                            if sub["active"]
                            else "Автоматическая рассылка на паузе."
                        )
                        bot_plan.queue(
                            self,
                            uid,
                            chat,
                            key,
                            f"🔔 Проверка доставки · Media Intel\nСвязь работает. {status}",
                            [("Мой план", {"op": "my", "page": 0})],
                        )
                    elif command == "/id":
                        text = f"Ваш chat_id: {chat}"
                    elif command.startswith("/"):
                        text = bot_plan.HELP
                    self.db.put("subscribers", chat, sub)
                if text:
                    linked_uid = bot_plan.linked(conn, chat)
                    if linked_uid and command == "/start":
                        bot_plan.queue(
                            self,
                            linked_uid,
                            chat,
                            f"command:{update['update_id']}",
                            text,
                            [
                                ("Создать публикацию", {"op": "post"}),
                                ("Мой план", {"op": "my", "page": 0}),
                            ],
                        )
                    else:
                        self.queue(f"command:{update['update_id']}", chat, text)
                self.db.setting("telegram_offset", update["update_id"] + 1)
        self.refresh_allowed()

    async def handle_callback(self, update):
        query = update["callback_query"]
        index = update["update_id"]
        with self.db.connect() as conn:
            if index < self.db.get_setting("telegram_offset", 0):
                return
            selection = bot_plan.callback(self, conn, query)
        check = None
        if selection and selection[2]["op"] == "going":
            try:
                check = await asyncio.to_thread(
                    availability, self.google, selection[0], selection[2]["id"]
                )
            except HTTPException:
                selection = None
        answer = "Кнопка устарела. Откройте /my или /catalog"
        with self.db.connect() as conn:
            self.db.lock(conn)
            if index < self.db.get_setting("telegram_offset", 0):
                return
            if selection and selection == bot_plan.callback(self, conn, query):
                try:
                    answer = bot_plan.apply(
                        self, conn, selection, f"action:{index}", check
                    )
                except HTTPException as error:
                    answer = str(error.detail)[:180]
            self.db.setting("telegram_offset", index + 1)
        await self.api(
            "answerCallbackQuery", {"callback_query_id": query["id"], "text": answer}
        )

    def can_deliver(self, row, payload):
        if "owner" not in payload:
            return True
        with self.db.connect() as conn:
            uid = bot_plan.linked(conn, row["chat_id"])
            if (
                not uid
                or uid != payload["owner"]
                or payload.get("binding") != self.db.get_setting("bot-link:" + uid)
            ):
                return False
            if "notice" not in payload:
                return True
            if not reminders.telegram_enabled(conn, uid) or not any(
                s["chatId"] == row["chat_id"] and s["active"]
                for s in self.db.rows("subscribers")
            ):
                return False
            current = reminders.inbox(self.db, uid, at=self.now(), year=self.identity.config.catalog_year)
            repeat = (
                self.db.get_setting("plan-inbox:" + uid, {})
                .get("repeats", {})
                .get(payload["notice"])
            )
            return row["id"] == "alert:" + bot_plan.digest(
                [uid, row["chat_id"], payload["notice"], repeat]
            ) and any(n["id"] == payload["notice"] for n in current["items"])

    async def deliver(self):
        if self.token:
            bot_plan.schedule(self)
        await super().deliver()

    async def tick(self):
        self.refresh_allowed()
        await super().tick()
