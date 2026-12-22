"""Queue private schedule notices for active Telegram subscribers."""

from backend.app.telegram import NotificationQueue


def queue_participant_changes(db, conn, key, messages):
    if not messages:
        return
    subscribers = {sub["chatId"] for sub in db.rows("subscribers") if sub["active"]}
    queue = NotificationQueue(db)
    for row in conn.execute(
        "SELECT t.user_id,t.chat_id FROM telegram_links t JOIN users u ON u.id=t.user_id WHERE u.active=1"
    ):
        uid, chat = row["user_id"], row["chat_id"]
        if uid not in messages or chat not in subscribers:
            continue
        queue.queue(
            f"change:{key}:{chat}", chat, messages[uid],
            context={"owner": uid, "binding": db.get_setting("bot-link:" + uid)},
        )
