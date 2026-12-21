import asyncio
import pytest
from backend.service.storage import Storage
from backend.service.config import Config
from backend.service.identity import Identity
from backend.service.bot import TeamBot
from backend.service.cli import migrate


@pytest.fixture
def bot(tmp_path):
    storage = Storage("sqlite:///" + str(tmp_path / "bot.db"))
    migrate(storage)
    identity = Identity(storage, Config(environment="test"))
    owner = identity.create_admin("bot@example.org", "bot-test-password-2026", "Owner")
    worker = TeamBot(storage, "fake-token", identity, "https://example.org")
    yield worker, identity, owner
    asyncio.run(worker.close())
    storage.close()


def test_link_existing_subscription_and_replay_are_transactional(bot):
    worker, identity, owner = bot
    worker.db.put(
        "subscribers",
        "42",
        {
            "chatId": "42",
            "cities": ["spb"],
            "services": ["local"],
            "topics": ["ai"],
            "active": False,
        },
    )
    token = identity.pairing(owner, "telegram")
    result = {
        "ok": True,
        "result": [
            {
                "update_id": 5,
                "message": {
                    "chat": {"id": 42, "type": "private"},
                    "from": {"id": 42},
                    "text": "/start " + token,
                },
            }
        ],
    }

    async def api(method, payload):
        return result

    worker.api = api
    asyncio.run(worker.poll())
    asyncio.run(worker.poll())
    sub = worker.db.rows("subscribers")[0]
    assert sub["cities"] == ["spb"] and sub["topics"] == ["ai"] and sub["active"]
    with worker.db.connect() as conn:
        assert (
            conn.execute("SELECT COUNT(*) n FROM telegram_links").fetchone()["n"] == 1
        )
        assert conn.execute("SELECT COUNT(*) n FROM outbox").fetchone()["n"] == 1
    assert worker.db.get_setting("telegram_offset") == 6


def test_unlinked_chats_and_disabled_users_cannot_receive_plan(bot):
    worker, identity, owner = bot
    worker.db.put(
        "subscribers",
        "42",
        {
            "chatId": "42",
            "cities": ["moscow"],
            "services": ["local"],
            "topics": [],
            "active": True,
        },
    )
    worker.schedule_weekly()
    with worker.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM outbox").fetchone()["n"] == 0
        conn.execute(
            "INSERT INTO telegram_links(user_id,chat_id) VALUES(?,?)", (owner, "42")
        )
        conn.execute("UPDATE users SET active=0 WHERE id=?", (owner,))
    worker.refresh_allowed()
    assert not worker.allowed


class Chat:
    def __init__(self, bot):
        self.bot, self.identity, self.uid = bot
        self.updates = []
        self.messages = {}
        self.answers = []
        self.bot.api = self.api
        self.seq = 0
        self.command("/start " + self.identity.pairing(self.uid, "telegram"))

    async def api(self, method, payload):
        if method == "getUpdates":
            assert "callback_query" in payload["allowed_updates"]
            return {"ok": True, "result": self.updates}
        if method == "answerCallbackQuery":
            self.answers.append(payload["text"])
            return {"ok": True}
        assert method == "sendMessage"
        assert payload["chat_id"] == "42" and "PRIVATE" not in str(payload)
        key = len(self.messages) + 1
        self.messages[key] = payload
        return {"ok": True, "result": {"message_id": key}}

    def update(self, **kwargs):
        self.seq += 1
        self.updates = [{"update_id": self.seq, **kwargs}]
        asyncio.run(self.bot.poll())
        self.send()

    def send(self):
        asyncio.run(self.bot.deliver())

    def command(self, text):
        self.update(
            message={
                "chat": {"type": "private", "id": 42},
                "from": {"id": 42},
                "text": text,
            }
        )

    def click(self, key, label, sender=42):
        data = next(
            btn["callback_data"]
            for row in self.messages[key]["reply_markup"]["inline_keyboard"]
            for btn in row
            if label in btn["text"]
        )
        self.update(
            callback_query={
                "id": str(self.seq),
                "message": {"chat": {"type": "private", "id": 42}, "message_id": key},
                "from": {"id": sender},
                "data": data,
            }
        )

    def find(self, text):
        return max(i for i, msg in self.messages.items() if text in msg["text"])


@pytest.fixture
def chat(bot):
    from datetime import timedelta
    from backend.app.catalog import Entry
    from backend.service.planning import PlanInput

    c = Chat(bot)
    start = c.bot.now() + timedelta(minutes=45)
    c.bot.identity.config = c.bot.identity.config.model_copy(
        update={"catalog_year": start.year}
    )
    for i in [1, 2]:
        e = Entry(
            id=str(i),
            service="conference",
            title="Test " + str(i),
            eventType="meetup",
            city="moscow",
            start=start.isoformat(),
            end=(start + timedelta(hours=1)).isoformat(),
            status="active",
        )
        if i == 1:
            e = e.model_copy(update={
                "sourceOfficial": True, "sourceUrl": "https://example.org/event",
                "address": "Москва", "checkedAt": c.bot.now().isoformat(),
                "evidence": {"date": "Дата", "location": "Москва", "status": "Открыто"},
            })
        c.bot.db.put("entries", e.id, e.model_dump())
    c.bot.planning.put(c.uid, "1", PlanInput(decision="going", note="PRIVATE"))
    return c


def test_alert_snooze_and_dismiss(chat):
    from datetime import timedelta

    c = chat
    c.command("/alerts")
    msg = c.find("Скоро")
    c.send()
    assert len(c.messages) == msg
    c.click(msg, "Отложить", sender=77)
    assert "устарела" in c.answers[-1]
    c.click(msg, "Отложить")
    assert "10 минут" in c.answers[-1]
    c.send()
    assert len(c.messages) == msg
    at = c.bot.now()
    c.bot.now = lambda: at + timedelta(minutes=11)
    c.send()
    assert c.find("Скоро") == msg + 1
    c.click(msg + 1, "Скрыть")
    c.send()
    assert len(c.messages) == msg + 1


def legacy_going_button(c):
    from backend.service.bot_plan import queue
    from backend.service.conflicts import schedule_key

    event = next(e for e in c.bot.entries() if e.id == "2")
    queue(c.bot, c.uid, "42", "old-button", "Ранее открытая карточка",
          [("Пойду", {"op": "going", "id": event.id, "revision": 0, "schedule": schedule_key(event)})])
    c.send()
    return c.find("Ранее открытая карточка")


def test_manage_with_conflict_and_replay(chat):
    c = chat
    c.command("/catalog")
    c.click(c.find("Каталог"), "Test 2")
    card = legacy_going_button(c)
    c.click(card, "Пойду")
    assert "пересечение" in c.answers[-1]
    assert len(c.bot.planning.state(c.uid)["plans"]) == 1
    c.click(c.find("Проверьте расписание"), "Сохранить все")
    asyncio.run(c.bot.poll())
    state = c.bot.planning.state(c.uid)
    assert len(state["plans"]) == 2 and state["conflicts"][0]["status"] == "accepted"
    c.click(card, "Пойду")
    assert "изменились" in c.answers[-1]
    c.command("/my")
    c.click(c.find("Мой план"), "Test 1")
    c.click(c.find("Test 1"), "Убрать")
    first = next(
        p for p in c.bot.planning.state(c.uid)["plans"] if p["event_id"] == "1"
    )
    assert first["decision"] == "none" and first["note"] == "PRIVATE"


def test_recheck_before_delivery(chat):
    from backend.service import bot_plan
    from backend.service.contracts import ConflictReminders
    from backend.service.reminders import configure

    c = chat
    configure(
        c.bot.db,
        c.uid,
        ConflictReminders(channels={"in_app", "telegram"}, minutes_before={60}),
    )
    bot_plan.schedule(c.bot)
    c.command("/stop")
    assert all("Скоро" not in p["text"] for p in c.messages.values())
    with c.bot.db.connect() as conn:
        assert (
            conn.execute(
                "SELECT status FROM outbox WHERE id LIKE 'alert:%'"
            ).fetchone()[0]
            == "cancelled"
        )
    c.command("/my")
    key = c.find("Мой план")
    with c.bot.db.connect() as conn:
        conn.execute("DELETE FROM telegram_links")
    c.click(key, "Test 1")
    assert "устарела" in c.answers[-1]


def test_test_command_and_alert_opt_out(chat):
    c = chat
    before = c.bot.planning.state(c.uid)["plans"]
    c.command("/test")
    c.click(c.find("Проверка доставки"), "Мой план")
    assert c.find("Мой план") and c.bot.planning.state(c.uid)["plans"] == before
    c.command("/alerts")
    c.command("/quiet")
    from backend.service.reminders import inbox

    state = inbox(c.bot.db, c.uid)
    assert not state["telegram"] and state["items"]


def test_google_conflict_and_failure(chat, monkeypatch):
    from backend.service.conflicts import schedule_key

    c = chat
    c.command("/catalog")
    c.click(c.find("Каталог"), "Test 2")
    card = legacy_going_button(c)
    monkeypatch.setattr(
        "backend.service.bot.availability", lambda *_: {"status": "unavailable"}
    )
    c.click(card, "Пойду")
    assert "Google" in c.answers[-1] and len(c.bot.planning.state(c.uid)["plans"]) == 1
    event = next(e for e in c.bot.entries() if e.id == "2")
    signature = schedule_key(event)
    external = {
        "conflictId": "external",
        "type": "external_busy",
        "status": "open",
        "eventA": "2",
        "eventB": None,
        "otherTitle": "Личный календарь Google",
        "otherRevision": 0,
        "schedule": signature,
        "reason": "Занято",
        "durationMinutes": 20,
    }
    monkeypatch.setattr(
        "backend.service.bot.availability",
        lambda *_: {
            "status": "checked",
            "schedule": signature,
            "conflicts": [external],
        },
    )
    c.click(card, "Пойду")
    prompt = c.find("Личный календарь Google")
    assert "20 мин" in c.messages[prompt]["text"]
    c.click(prompt, "Сохранить все")
    assert len(c.bot.planning.state(c.uid)["plans"]) == 2


def test_cancel_before_send(chat):
    from backend.service import bot_plan

    c = chat
    with c.bot.db.connect() as conn:
        bot_plan.alert_settings(c.bot, conn, c.uid, "42", "enable", True)
    bot_plan.schedule(c.bot)
    e = next(e for e in c.bot.entries() if e.id == "1")
    e.status = "cancelled"
    c.bot.db.put("entries", "1", e.model_dump())
    c.send()
    assert not any("Скоро" in m["text"] for m in c.messages.values())


def test_publication_wizard_selection_descriptions_and_replay(chat):
    c = chat
    for e in c.bot.entries():
        e.description = "Описание программы " + e.id
        c.bot.db.put("entries", e.id, e.model_dump())
    c.command("/post")
    c.click(c.find("Создать публикацию"), "Выбрать мероприятия")
    selected = c.find("Выберите мероприятия")
    c.click(selected, "Test 1")
    c.click(selected, "Test 2")
    assert "изменился" in c.answers[-1]
    c.click(c.find("Выберите мероприятия"), "Test 2")
    c.click(c.find("Выберите мероприятия"), "Сформировать")
    text = "\n".join(p["text"] for p in c.messages.values())
    assert "Описание программы 1" in text and "Описание программы 2" in text
    assert "Сведения требуют подтверждения" in text
    assert "Готово · 2 мероприятий" in text
    count = len(c.messages)
    asyncio.run(c.bot.poll())
    c.send()
    assert len(c.messages) == count
    state = c.bot.planning.state(c.uid)
    assert len(state["plans"]) == 1 and state["plans"][0]["note"] == "PRIVATE"


def test_publication_empty_and_changed_selection(chat):
    c = chat
    c.command("/post")
    c.click(c.find("Создать публикацию"), "Выбрать мероприятия")
    c.click(c.find("Выберите мероприятия"), "Сформировать")
    assert "Сначала" in c.answers[-1]
    c.click(c.find("Выберите мероприятия"), "Test 1")
    e = next(e for e in c.bot.entries() if e.id == "1")
    e.status = "cancelled"
    c.bot.db.put("entries", "1", e.model_dump())
    c.click(c.find("Выберите мероприятия"), "Сформировать")
    assert "изменился" in c.answers[-1]
    assert not any("Готово ·" in m["text"] for m in c.messages.values())


def test_publication_keeps_selection_and_long_registration_link(chat):
    from backend.service.confirmations import fingerprint

    c = chat
    url = "https://example.org/register/" + "a" * 1900
    event = next(e for e in c.bot.entries() if e.id == "1")
    event.registrationUrl = url
    event.description = "Описание программы"
    c.bot.db.put("entries", event.id, event.model_dump())
    c.bot.db.setting(
        "event-confirmations",
        {event.id: {"fingerprint": fingerprint(event), "name": "Редактор", "at": c.bot.now().isoformat()}},
    )
    c.command("/post")
    c.click(c.find("Создать публикацию"), "Выбрать мероприятия")
    c.click(c.find("Выберите мероприятия"), "Test 1")
    c.click(c.find("Отмечено 1"), "Изменить параметры")
    c.click(c.find("Создать публикацию"), "Короткие описания")
    c.click(c.find("Создать публикацию"), "Выбрать мероприятия")
    c.click(c.find("Отмечено 1"), "Сформировать")
    assert url in c.messages[c.find("Регистрация —")]["text"]
    assert "Подтверждено вручную" in c.messages[c.find("Регистрация —")]["text"]
    assert c.find("Готово ·") > c.find("Регистрация —")


def test_weekly_preview_checks_catalog_even_when_paused(chat, monkeypatch):
    from datetime import timedelta

    c = chat
    entries = c.bot.planning.entries()
    off_week = entries[0].model_copy(update={
        "start": (c.bot.now() + timedelta(days=14)).isoformat(),
        "end": (c.bot.now() + timedelta(days=15)).isoformat(),
    })
    monkeypatch.setattr(c.bot.planning, "entries", lambda: [off_week])
    c.command("/stop")
    c.command("/plan")
    text = c.messages[c.find("План мероприятий")]["text"]
    assert "проверенных мероприятий не найдено" in text
    assert "Не включено записей" not in text

def test_new_bot_actions_separate_personal_and_team_status(chat):
    c = chat
    c.command("/catalog")
    c.click(c.find("Каталог"), "Test 2")
    message = c.find("Test 2")
    c.click(message, "Добавить в план")
    assert c.bot.planning.state(c.uid)["plans"][-1]["decision"] == "saved"
    c.click(c.find("Test 2"), "На согласовании")
    assert "На согласовании" in c.messages[c.find("Test 2")]["text"]
    c.click(c.find("Test 2"), "Участвуем")
    assert "Участвуем" in c.messages[c.find("Test 2")]["text"]
    with c.bot.db.connect() as conn:
        conn.execute("UPDATE users SET role='member' WHERE id=?", (c.uid,))
    c.click(c.find("Test 2"), "Снять командный статус")
    assert "редактор" in c.answers[-1]
