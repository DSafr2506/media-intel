from datetime import datetime, time, timedelta
from .deadlines import deadline_label, due_at
from .catalog import CITIES, MSK, Entry, parse_time, verification

WEEKDAYS = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']
SERVICE_LABELS = {'conference': 'Конференции', 'local': 'Ивенты'}


def week_bounds(day):
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=7)


def matches(entry, sub):
    return (entry.city in sub['cities'] and entry.service in sub['services']
            and (not sub.get('topics') or bool(set(entry.topics) & set(sub['topics']))))


def weekly_plan(entries, sub, day, now, public_url=''):
    monday, until = week_bounds(day)
    begin = datetime.combine(monday, time.min, MSK)
    end = datetime.combine(until, time.min, MSK)
    eligible = [e for e in entries if verification(e, now)[0] == 'verified' and matches(e, sub)]
    selected = sorted((e for e in eligible if parse_time(e.start) < end and parse_time(e.end) > max(begin, now)), key=lambda e: (parse_time(e.start), e.title))
    deadlines = sorted((e for e in eligible if e.registrationDeadline and due_at(e) > now
                        and (monday <= datetime.fromisoformat(e.registrationDeadline).date() < until
                             if len(e.registrationDeadline) == 10 else begin <= due_at(e) < end)), key=due_at)
    lines = [f'План мероприятий · {monday:%d.%m}–{until - timedelta(days=1):%d.%m.%Y}',
             'Города: ' + ', '.join(CITIES[c] for c in sub['cities']), 'Время: Москва (UTC+3)', '']
    if not selected:
        lines.append('На этой неделе проверенных мероприятий не найдено.')
    last = None
    for e in selected:
        start, finish = parse_time(e.start).astimezone(MSK), parse_time(e.end).astimezone(MSK)
        display_day = max(start.date(), monday)
        if display_day != last:
            lines += ['', f'{WEEKDAYS[display_day.weekday()]}, {display_day:%d.%m}']
            last = display_day
        hours = 'весь день, время не указано' if e.allDay else f'{start:%H:%M}–{finish:%H:%M}'
        if start.date() != (finish - timedelta(microseconds=1)).date():
            hours = f'{start:%d.%m}–{finish - timedelta(microseconds=1):%d.%m}, {hours}'
        lines += [f'{e.title} · {SERVICE_LABELS[e.service]}', f'{CITIES[e.city]} · {hours}',
                  e.address or 'Онлайн', e.price, f'Источник: {e.sourceUrl}']
        if e.registrationUrl:
            lines.append(f'Регистрация: {e.registrationUrl}')
    if deadlines:
        lines += ['', 'Дедлайны регистрации на этой неделе']
        for e in deadlines:
            lines.append(f'{deadline_label(e)} · {e.title}\n{e.registrationUrl or e.sourceUrl}')
    held = sum(
        1 for e in entries
        if e.start and e.end and parse_time(e.start) < end
        and parse_time(e.end) > max(begin, now) and matches(e, sub)
        and verification(e, now)[0] in {'pending', 'disputed', 'stale'}
    )
    if held:
        lines += ['', f'Не включено записей, требующих проверки: {held}. План может быть неполным.']
    lines += ['', 'Только сведения, прошедшие проверку.']
    if any(e.isDemo for e in entries):
        lines.insert(0, 'ДЕМО · Вымышленные примеры, не реальные анонсы')
    return {'weekStart': monday.isoformat(), 'weekEnd': (until-timedelta(days=1)).isoformat(),
            'eventCount': len(selected), 'deadlineCount': len(deadlines), 'text': '\n'.join(lines)}


def split_message(text, limit=3500):
    # UTF-16 budget also fits Telegram's 4096-character limit for astral symbols.
    chunks, current = [], ''
    for char in text:
        if len((current + char).encode('utf-16-le')) // 2 > limit:
            chunks.append(current)
            current = ''
        current += char
    if current:
        chunks.append(current)
    return chunks
