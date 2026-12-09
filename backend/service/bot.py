"""Existing delivery guarantees, with account linking and shared subscriptions."""

from fastapi import HTTPException
from backend.app.telegram import BotWorker
from backend.app.plans import weekly_plan
from backend.app.catalog import MSK


class TeamBot(BotWorker):
    def __init__(self, storage, token, identity, public_url):
        self.identity = identity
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

    async def poll(self):
        if not self.token:
            return
        offset = self.db.get_setting("telegram_offset", 0)
        result = await self.api(
            "getUpdates",
            {"offset": offset, "timeout": 0, "allowed_updates": ["message"]},
        )
        if not result.get("ok"):
            self.error = "Telegram не принимает обновления"
            return
        self.error = ""
        for update in result.get("result", []):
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
                if message.get("chat", {}).get("type") != "private" or sender != chat:
                    text = "Подключение доступно только в личном чате с ботом."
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
                            self.identity.audit(user_id, "telegram.link", user_id)
                            text = "Аккаунт подключён. /plan — план недели; /stop — остановить рассылку. Настройки доступны в сервисе."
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
                    if command in ("/stop", "/start"):
                        sub["active"] = command == "/start"
                        text = (
                            "Подписка включена."
                            if sub["active"]
                            else "Рассылка остановлена. /start — включить."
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
                                self.entries(),
                                sub,
                                self.now().astimezone(MSK).date(),
                                self.now(),
                                self.public_url,
                            )["text"]
                            if sub["active"]
                            else "Сначала включите подписку: /start."
                        )
                    elif command == "/id":
                        text = f"Ваш chat_id: {chat}"
                    elif command.startswith("/"):
                        text = "/plan — план; /moscow, /spb, /both — города; /conferences, /events, /all — разделы; /stop — остановить."
                    self.db.put("subscribers", chat, sub)
                if text:
                    self.queue(f"command:{update['update_id']}", chat, text)
                self.db.setting("telegram_offset", update["update_id"] + 1)
        self.refresh_allowed()

    async def tick(self):
        self.refresh_allowed()
        await super().tick()
