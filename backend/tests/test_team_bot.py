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
