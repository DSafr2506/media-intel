import asyncio
import json
from datetime import datetime, timedelta
import pytest
from backend.app.database import Database
from backend.app.telegram import BotWorker
from backend.app.catalog import MSK
from backend.tests.test_catalog import sample


@pytest.fixture
def worker(tmp_path):
    db = Database(tmp_path / 'bot.db')
    now = datetime(2027, 5, 10, 9, tzinfo=MSK)
    bot = BotWorker(db, token='test-token', allowed=['42'], now=lambda: now)
    db.put('subscribers', '42', {'chatId': '42', 'cities': ['moscow'], 'services': ['local'], 'topics': [], 'active': True})
    yield bot
    asyncio.run(bot.close())


def outbox(bot):
    with bot.db.connect() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM outbox')]


def test_weekly_delivery_is_persistent_and_idempotent(worker):
    worker.db.put('entries', 'test', sample(id='test').model_dump())
    worker.schedule_weekly()
    worker.schedule_weekly()
    assert len(outbox(worker)) == 1
    async def api(method, payload):
        assert method == 'sendMessage'
        return {'ok': True, 'result': {'message_id': 123}}
    worker.api = api
    asyncio.run(worker.deliver())
    worker.schedule_weekly()
    assert len(outbox(worker)) == 1
    assert outbox(worker)[0]['message_id'] == 123
    assert outbox(worker)[0]['status'] == 'sent'


def test_before_monday_time_nothing_queued(worker):
    worker.now = lambda: datetime(2027, 5, 10, 8, 59, tzinfo=MSK)
    worker.schedule_weekly()
    assert outbox(worker) == []


def test_stop_and_allowlist_block_queued_broadcast(worker):
    worker.schedule_weekly()
    sub = worker.db.rows('subscribers')[0]
    sub['active'] = False
    worker.db.put('subscribers', '42', sub)
    async def no_call(*args):
        raise AssertionError('No send after /stop')
    worker.api = no_call
    asyncio.run(worker.deliver())
    assert outbox(worker)[0]['status'] == 'cancelled'


def test_unknown_network_outcome_is_not_retried(worker):
    worker.schedule_weekly()
    calls = []
    async def broken(*args):
        calls.append(1)
        raise TimeoutError()
    worker.api = broken
    asyncio.run(worker.deliver())
    asyncio.run(worker.deliver())
    assert len(calls) == 1
    assert outbox(worker)[0]['status'] == 'uncertain'


def test_rate_limit_respects_retry_after(worker):
    worker.schedule_weekly()
    async def limited(*args):
        return {'ok': False, 'error_code': 429, 'parameters': {'retry_after': 120}}
    worker.api = limited
    asyncio.run(worker.deliver())
    row = outbox(worker)[0]
    assert row['status'] == 'pending'
    assert datetime.fromisoformat(row['retry_at']) == worker.now() + timedelta(seconds=120)


def test_demo_entries_are_never_sent(worker):
    worker.db.put('entries', 'demo', sample(id='demo', isDemo=True).model_dump())
    worker.schedule_weekly()
    assert 'ДЕМО' not in json.loads(outbox(worker)[0]['payload'])['text']
    assert 'не найдено' in json.loads(outbox(worker)[0]['payload'])['text']


def test_change_and_cancellation_deduplicate(worker):
    old = sample()
    new = sample(status='cancelled', checkedAt='2027-05-10T09:01:00+03:00')
    worker.queue_change(old, new)
    worker.queue_change(old, new)
    assert len(outbox(worker)) == 1
    assert 'отменено' in json.loads(outbox(worker)[0]['payload'])['text']


def test_poll_updates_subscription_without_duplicate_reply(worker):
    async def api(method, payload):
        return {'ok': True, 'result': [{'update_id': 9, 'message': {'chat': {'id': 42}, 'text': '/spb'}}]}
    worker.api = api
    asyncio.run(worker.poll())
    asyncio.run(worker.poll())
    assert worker.db.rows('subscribers')[0]['cities'] == ['spb']
    assert worker.db.get_setting('telegram_offset') == 10
    assert len(outbox(worker)) == 1


def test_unapproved_subscriber_does_not_get_plan(worker):
    worker.allowed = set()
    worker.schedule_weekly()
    assert outbox(worker) == []
