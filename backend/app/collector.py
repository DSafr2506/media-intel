"""Opt-in official event pages: bounded HTTPS fetch, JSON-LD, no invented facts."""
import hashlib
import http.client
import ipaddress
import json
import socket
import ssl
import time
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from pydantic import BaseModel, Field
from typing import Literal
from .catalog import Entry, MSK, parse_time

USER_AGENT = 'MediaIntel/0.1 (internal event organizer)'
MAX_BYTES = 5_000_000


class SourceSpec(BaseModel):
    url: str = Field(max_length=2000)
    service: Literal['conference', 'local'] = 'local'
    eventType: Literal['conference', 'summit', 'forum', 'meetup', 'workshop', 'lecture', 'demo_day', 'networking', 'webinar', 'hackathon'] = 'meetup'
    topics: list[str] = Field(default_factory=list, max_length=20)
    official: bool = False


def public_host(url):
    p = urlsplit(url)
    if p.scheme != 'https' or not p.hostname or p.username or p.password or p.port not in (None, 443):
        raise ValueError('Нужен публичный HTTPS-адрес без логина и нестандартного порта')
    addresses = {info[4][0] for info in socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise ValueError('Локальные и служебные адреса недопустимы')
    return p, sorted(addresses, key=lambda a: (ipaddress.ip_address(a).version, a))[0]


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, ip):
        super().__init__(host, timeout=15, context=ssl.create_default_context())
        self.ip = ip

    def connect(self):
        raw = socket.create_connection((self.ip, 443), timeout=self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class SourceHTTPError(ValueError):
    def __init__(self, response):
        super().__init__(f'Источник вернул HTTP {response.status}')
        self.status = response.status
        self.retry_after = response.getheader('Retry-After')


def fetch_bytes(url, redirects=0, *, guard=None, timeout=15):
    """Retry a transient failure once. Never retry access denials or TLS errors."""
    for attempt in range(2):
        try:
            return _download(url, redirects, guard, timeout)
        except SourceHTTPError as exc:
            if attempt or exc.status not in (408, 429, 500, 502, 503, 504):
                raise
            delay = exc.retry_after or '1'
            if not delay.isdigit() or int(delay) > 5:
                raise
            time.sleep(max(1, int(delay)))
        except (TimeoutError, ConnectionError, http.client.IncompleteRead):
            if attempt:
                raise
            time.sleep(1)


def fetch_page(url, redirects=0, *, guard=None):
    data, final = fetch_bytes(url, redirects, guard=guard)
    return data.decode('utf-8', errors='replace'), final


def _download(url, redirects, guard, timeout):
    if guard:
        guard(url)
    if redirects > 4:
        raise ValueError('Слишком много перенаправлений')
    parsed, ip = public_host(url)
    conn = PinnedHTTPS(parsed.hostname, ip)
    conn.timeout = timeout
    try:
        path = parsed.path or '/'
        if parsed.query:
            path += '?' + parsed.query
        conn.request('GET', path, headers={'User-Agent': USER_AGENT, 'Accept-Encoding': 'identity'})
        response = conn.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            target = urljoin(url, response.getheader('Location', ''))
            return _download(target, redirects + 1, guard, timeout)
        if response.status != 200:
            raise SourceHTTPError(response)
        payload = response.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError('Страница больше 5 МБ')
        return payload, url
    finally:
        conn.close()


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside, self.current, self.scripts = False, '', []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == 'script' and dict(attrs).get('type', '').lower() == 'application/ld+json':
            self.inside, self.current = True, ''

    def handle_data(self, data):
        if self.inside:
            self.current += data

    def handle_endtag(self, tag):
        if tag.lower() == 'script' and self.inside:
            self.scripts.append(self.current)
            self.inside = False


def structured_events(value):
    if isinstance(value, list):
        for item in value:
            yield from structured_events(item)
    elif isinstance(value, dict):
        kind = value.get('@type', [])
        kinds = [kind] if isinstance(kind, str) else kind
        if any(str(k).split('/')[-1] in {'Event', 'BusinessEvent', 'EducationEvent', 'Hackathon', 'ConferenceEvent'} for k in kinds):
            yield value
        else:
            for key in ('@graph', 'itemListElement', 'item', 'mainEntity'):
                if key in value:
                    yield from structured_events(value[key])


def iso_time(value):
    if not isinstance(value, str):
        return None
    if len(value) == 10:
        return datetime.fromisoformat(value).replace(tzinfo=MSK).isoformat()
    return parse_time(value).isoformat()


def extract(html, source, checked_at):
    parser = Scripts()
    parser.feed(html)
    result = []
    for script in parser.scripts:
        try:
            objects = list(structured_events(json.loads(script)))
        except (ValueError, TypeError):
            continue
        for obj in objects:
            title = obj.get('name')
            if not isinstance(title, str) or not title.strip():
                continue
            location = obj.get('location') or {}
            if isinstance(location, list):
                location = next((x for x in location if isinstance(x, dict)), {})
            if not isinstance(location, dict):
                location = {}
            address = location.get('address') or {}
            if not isinstance(address, dict):
                address = {}
            city_raw = str(address.get('addressLocality', '')).strip()
            city = {'москва': 'moscow', 'moscow': 'moscow', 'санкт-петербург': 'spb', 'saint petersburg': 'spb', 'st. petersburg': 'spb'}.get(city_raw.lower(), 'other' if city_raw else 'unknown')
            if location.get('@type') == 'VirtualLocation' or str(obj.get('eventAttendanceMode', '')).endswith('/OnlineEventAttendanceMode'):
                city = 'online'
            full_address = ', '.join(str(v) for v in [city_raw, address.get('streetAddress')] if v) if address.get('streetAddress') else ''
            raw_start, raw_end = obj.get('startDate'), obj.get('endDate')
            all_day = isinstance(raw_start, str) and len(raw_start) == 10
            try:
                start, end = iso_time(raw_start), iso_time(raw_end)
                if all_day and start:
                    if isinstance(raw_end, str) and len(raw_end) == 10:
                        end = (parse_time(end) + timedelta(days=1)).isoformat()
                    elif not end:
                        end = (parse_time(start) + timedelta(days=1)).isoformat()
            except (ValueError, TypeError):
                start, end = None, None
            event_url = obj.get('url') if isinstance(obj.get('url'), str) else source.url
            event_url = urljoin(source.url, event_url)
            if not event_url.startswith('https://'):
                event_url = source.url
            offer = obj.get('offers') or {}
            if isinstance(offer, list):
                offer = next((x for x in offer if isinstance(x, dict)), {})
            if not isinstance(offer, dict):
                offer = {}
            reg = offer.get('url') or location.get('url') or event_url
            if not isinstance(reg, str) or not reg.startswith('https://'):
                reg = ''
            status_raw = str(obj.get('eventStatus') or offer.get('availability') or '')
            cancelled = source.official and status_raw.endswith('/EventCancelled')
            explicit_active = status_raw.endswith((
                '/EventScheduled', '/EventRescheduled', '/InStock', '/LimitedAvailability',
            ))
            evidence = {'date': str(raw_start or ''), 'location': json.dumps(location, ensure_ascii=False), 'status': status_raw}
            identity = str(obj.get('@id') or event_url) + '|' + (start[:4] if start else 'undated')
            if sum(1 for x in objects if (x.get('url') or source.url) == event_url) > 1 and not obj.get('@id'):
                identity += '|' + title
            key = hashlib.sha256((source.url + '|' + identity).encode()).hexdigest()[:24]
            price = 'Стоимость уточняется'
            if 'price' in offer:
                price = f"{offer['price']} {offer.get('priceCurrency', '')}".strip()
            try:
                result.append(Entry(id='live-' + key, service=source.service, title=title.strip(), eventType=source.eventType,
                    city=city, cityLabel=city_raw, address=full_address, venue=str(location.get('name', '')),
                    topics=source.topics, start=start, end=end, allDay=all_day, sourceUrl=event_url,
                    registrationUrl=reg, sourceOfficial=source.official, checkedAt=checked_at.isoformat(), evidence=evidence,
                    description=str(obj.get('description') or '')[:4000],
                    status='cancelled' if cancelled else 'active' if explicit_active else 'pending', price=price))
            except ValueError:
                continue
    return result


def collect(source, now):
    robots_url = urljoin(source.url, '/robots.txt')
    try:
        robots, _ = fetch_page(robots_url)
    except ValueError as exc:
        if 'HTTP 404' not in str(exc):
            raise
    else:
        policy = RobotFileParser()
        policy.parse(robots.splitlines())
        if not policy.can_fetch(USER_AGENT, source.url):
            raise ValueError('Источник запрещает сбор в robots.txt')
    html, final_url = fetch_page(source.url)
    # Redirects to another host require explicitly registering the new official source.
    if urlsplit(final_url).hostname != urlsplit(source.url).hostname:
        raise ValueError('Источник перенаправил на другой домен; подтвердите новый первоисточник')
    return extract(html, source, now)
