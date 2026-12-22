"""Shared catalog and conservative publication gate. No model can set 'verified'."""
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import BaseModel, Field, model_validator

MSK = ZoneInfo('Europe/Moscow')
CITIES = {'moscow': 'Москва', 'spb': 'Санкт-Петербург', 'online': 'Онлайн'}


def current_time():
    return datetime.now(timezone.utc)


def parse_time(value: str):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('У даты и времени должен быть часовой пояс')
    return result


class Entry(BaseModel):
    id: str
    service: Literal['conference', 'local']
    title: str
    eventType: str
    city: Literal['moscow', 'spb', 'online', 'other', 'unknown']
    cityLabel: str = ''
    address: str = ''
    venue: str = ''
    organizer: str = ''
    country: str = ''
    eventZone: str = ''
    attendanceMode: Literal['', 'online', 'offline', 'hybrid'] = ''
    topics: list[str] = Field(default_factory=list)
    start: str | None = None
    end: str | None = None
    allDay: bool = False
    sourceUrl: str = ''
    registrationUrl: str = ''
    sourceOfficial: bool = False
    checkedAt: str | None = None
    evidence: dict[str, str] = Field(default_factory=dict)
    status: Literal['active', 'cancelled', 'disputed', 'pending'] = 'pending'
    price: str = 'Стоимость уточняется'
    description: str = ''
    registrationDeadline: str | None = None
    isDemo: bool = False
    isInternal: bool = False

    @model_validator(mode='after')
    def dates_valid(self):
        if self.eventZone:
            try:
                ZoneInfo(self.eventZone)
            except ZoneInfoNotFoundError as exc:
                raise ValueError('Неизвестный часовой пояс') from exc
        if self.start:
            start = parse_time(self.start)
            if self.end and parse_time(self.end) <= start:
                raise ValueError('Конец должен быть позже начала')
        if self.checkedAt:
            parse_time(self.checkedAt)
        if self.registrationDeadline:
            if len(self.registrationDeadline) == 10:
                date.fromisoformat(self.registrationDeadline)
            else:
                parse_time(self.registrationDeadline)
        return self


def verification(entry: Entry, now: datetime | None = None):
    now = now or current_time()
    if entry.status == 'cancelled':
        return 'cancelled', 'Мероприятие отменено'
    if entry.status == 'disputed':
        return 'disputed', entry.evidence.get('reason') or 'Источники расходятся'
    if entry.isInternal:
        return 'pending', 'Внутренний документ'
    if entry.status != 'active':
        return 'pending', entry.evidence.get('reason') or 'Требуется проверка'
    if not entry.sourceOfficial or not entry.sourceUrl.startswith('https://'):
        return 'pending', 'Нет подтверждённого первоисточника'
    if not entry.start or not entry.end or not entry.evidence.get('date'):
        return 'pending', 'Дата не подтверждена источником'
    international = (
        entry.service == 'conference' and entry.city == 'other'
        and entry.cityLabel and entry.country and entry.organizer and entry.eventZone
        and entry.attendanceMode in ('offline', 'hybrid')
        and entry.evidence.get('verifiedBy') and entry.evidence.get('organizer') == entry.organizer
    )
    if entry.city not in CITIES and not international:
        return 'pending', 'Город не определён'
    if entry.city != 'online' and (not entry.address or not entry.evidence.get('location')):
        return 'pending', 'Адрес не подтверждён источником'
    if entry.city == 'online' and not entry.registrationUrl.startswith('https://'):
        return 'pending', 'Не опубликована ссылка онлайн-участия'
    if not entry.checkedAt:
        return 'pending', 'Проверка ещё не выполнялась'
    age = now - parse_time(entry.checkedAt)
    if age < -timedelta(minutes=5):
        return 'pending', 'Некорректное время проверки'
    if age > timedelta(hours=72):
        return 'stale', 'Проверка старше 72 часов'
    if not entry.evidence.get('status'):
        return 'pending', 'Проведение не подтверждено'
    return 'verified', 'Проверено в демо' if entry.isDemo else 'Проверено по первоисточнику'


def public_entry(entry, now=None):
    status, reason = verification(entry, now)
    return {**entry.model_dump(), 'verificationStatus': status, 'verificationReason': reason}
