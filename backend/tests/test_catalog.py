from datetime import datetime, timedelta
from dataclasses import replace
import json
from pathlib import Path
import pytest
from backend.app.catalog import Entry, MSK, verification
from backend.app.collector import SourceSpec, extract, public_host
from backend.app.plans import weekly_plan, split_message, week_bounds

NOW = datetime(2027, 5, 10, 9, tzinfo=MSK)
FIXTURE = Path(__file__).resolve().parents[2] / 'frontend/src/data/local-events.json'


def entries():
    return [Entry.model_validate(x) for x in json.loads(FIXTURE.read_text())]


def sample(**updates):
    return Entry.model_validate({**entries()[0].model_dump(), 'isDemo': False, **updates})


@pytest.mark.parametrize('updates,expected', [
    ({}, 'verified'), ({'sourceOfficial': False}, 'pending'), ({'address': ''}, 'pending'),
    ({'start': None}, 'pending'), ({'status': 'disputed'}, 'disputed'), ({'status': 'cancelled'}, 'cancelled'),
    ({'checkedAt': '2027-05-01T08:00:00+03:00'}, 'stale'),
    ({'checkedAt': '2027-05-11T08:00:00+03:00'}, 'pending'),
    ({'evidence': {'date': 'x', 'location': 'y'}}, 'pending'),
])
def test_verification_gate(updates, expected):
    assert verification(sample(**updates), NOW)[0] == expected


def test_online_requires_registration_but_not_street():
    assert verification(sample(city='online', address=''), NOW)[0] == 'verified'
    assert verification(sample(city='online', address='', registrationUrl=''), NOW)[0] == 'pending'


def test_timezone_and_order_are_required():
    with pytest.raises(ValueError):
        sample(start='2027-05-10T09:00')
    with pytest.raises(ValueError):
        sample(end='2027-05-01T09:00:00+03:00')


def test_weekly_plan_filters_city_service_and_excludes_unverified():
    settings = {'cities': ['moscow'], 'services': ['local'], 'topics': []}
    plan = weekly_plan(entries(), settings, NOW.date(), NOW)
    assert plan['eventCount'] == 3
    assert plan['deadlineCount'] == 1
    assert 'рекомендательные системы' not in plan['text']
    assert 'противоречивое' not in plan['text']
    assert 'дата уточняется' not in plan['text']
    assert 'Саммит' not in plan['text']
    assert 'ДЕМО' in plan['text']
    settings['cities'] = ['spb']
    assert weekly_plan(entries(), settings, NOW.date(), NOW)['eventCount'] == 1


def test_week_boundaries_include_overlapping_multiday_and_deadlines():
    sunday = sample(registrationDeadline=None, id='sunday', start='2027-05-16T23:00:00+03:00', end='2027-05-17T01:00:00+03:00')
    next_week = sample(id='next', start='2027-05-17T00:00:00+03:00', end='2027-05-17T01:00:00+03:00', registrationDeadline='2027-05-14T09:00:00+03:00')
    previous = sample(registrationDeadline=None, id='previous', start='2027-05-09T23:00:00+03:00', end='2027-05-10T00:00:00+03:00')
    sub = {'cities': ['moscow'], 'services': ['local'], 'topics': []}
    p = weekly_plan([sunday, next_week, previous], sub, NOW.date()+timedelta(days=6), NOW)
    assert p['weekStart'] == '2027-05-10'
    assert p['eventCount'] == 1 and p['deadlineCount'] == 1


def test_chunks_fit_utf16_and_keep_all_text():
    text = 'Ивенты 🚀\n' * 2000
    parts = split_message(text)
    assert ''.join(parts) == text
    assert all(len(s.encode('utf-16-le')) // 2 <= 3500 for s in parts)


def test_jsonld_requires_real_fields_and_preserves_quotes():
    item = {'@type': 'Event', 'name': 'Митап', 'startDate': '2027-05-11T19:00:00+03:00', 'endDate': '2027-05-11T21:00:00+03:00',
            'eventStatus': 'https://schema.org/EventScheduled', 'location': {'@type': 'Place', 'address': {'addressLocality': 'Москва', 'streetAddress': 'ул. Тестовая, 1'}}}
    source = SourceSpec(url='https://organizer.example/meetup', official=True, topics=['ai'])
    html = '<script type="application/ld+json">' + json.dumps(item) + '</script>'
    found = extract(html, source, NOW)
    assert len(found) == 1
    assert found[0].city == 'moscow'
    assert found[0].evidence['date'] == item['startDate']
    assert verification(found[0], NOW)[0] == 'verified'
    del item['location']['address']['streetAddress']
    found = extract('<script type="application/ld+json">'+json.dumps(item)+'</script>', source, NOW)
    assert verification(found[0], NOW)[0] == 'pending'


def test_no_invented_end_time():
    item = {'@type': 'Event', 'name': 'Только начало', 'startDate': '2027-05-11T19:00:00+03:00'}
    result = extract('<script type="application/ld+json">'+json.dumps(item)+'</script>', SourceSpec(url='https://organizer.example/event', official=True), NOW)
    assert result[0].end is None
    assert verification(result[0], NOW)[0] == 'pending'


def test_private_dns_and_redirect_targets_rejected(monkeypatch):
    monkeypatch.setattr('socket.getaddrinfo', lambda *args, **kw: [(2, 1, 6, '', ('127.0.0.1', 443))])
    with pytest.raises(ValueError):
        public_host('https://localhost/event')
    with pytest.raises(ValueError):
        public_host('http://example.org/event')


def test_calendar_date_only_range_includes_last_day():
    obj = {'@type': 'Event', 'name': 'Многодневный форум', 'startDate': '2027-05-11', 'endDate': '2027-05-12'}
    result = extract('<script type="application/ld+json">'+json.dumps(obj)+'</script>', SourceSpec(url='https://organizer.example/forum', official=True), NOW)
    assert result[0].allDay
    assert result[0].end == '2027-05-13T00:00:00+03:00'


def test_title_change_preserves_identity_on_single_event_page():
    src = SourceSpec(url='https://organizer.example/forum', official=True)
    obj = {'@type': 'Event', 'name': 'Старое название'}
    old = extract('<script type="application/ld+json">'+json.dumps(obj)+'</script>', src, NOW)[0]
    obj['name'] = 'Новое название'
    new = extract('<script type="application/ld+json">'+json.dumps(obj)+'</script>', src, NOW)[0]
    assert old.id == new.id


def test_public_fetch_prefers_ipv4_when_ipv6_has_no_local_route(monkeypatch):
    monkeypatch.setattr('socket.getaddrinfo',lambda *args,**kwargs:[(10,1,6,'',('2a02:6b8::339',443,0,0)),(2,1,6,'',('87.250.250.108',443))])
    assert public_host('https://yandex.cloud/ru/events')[1]=='87.250.250.108'
