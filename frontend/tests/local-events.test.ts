import { describe, expect, it } from 'vitest';
import { entryWhen, DEMO_AS_OF, DEMO_ENTRIES, verificationOf, visibleEvents } from '../src/domain/local-events';
const now = new Date(DEMO_AS_OF);

describe('проверенные профессиональные ивенты', () => {
  it('Москва по умолчанию содержит только проверенные локальные форматы', () => {
    const list = visibleEvents(DEMO_ENTRIES, 'moscow', '', false, now);
    expect(list).toHaveLength(3);
    expect(list.every((e) => e.service === 'local' && e.city === 'moscow')).toBe(true);
    expect(list.some((e) => e.eventType === 'summit')).toBe(false);
  });
  it('Петербург и онлайн разделены', () => {
    expect(visibleEvents(DEMO_ENTRIES, 'spb', '', false, now)).toHaveLength(1);
    expect(visibleEvents(DEMO_ENTRIES, 'both', '', false, now)).toHaveLength(4);
    expect(visibleEvents(DEMO_ENTRIES, 'online', '', false, now)).toHaveLength(1);
  });
  it('неточные, спорные, отменённые и устаревшие сведения не попадают в афишу', () => {
    const review = visibleEvents(DEMO_ENTRIES, 'moscow', '', true, now);
    expect(new Set(review.map((e) => verificationOf(e, now).status))).toEqual(new Set(['pending', 'disputed', 'cancelled', 'stale']));
  });
  it('проверка и тема работают независимо от географии', () => {
    expect(visibleEvents(DEMO_ENTRIES, 'both', 'media', false, now).map((e) => e.id)).toEqual(['local-demo-media']);
    const sample = DEMO_ENTRIES[0];
    expect(verificationOf({ ...sample, address: '' }, now).status).toBe('pending');
    expect(verificationOf({ ...sample, sourceOfficial: false }, now).status).toBe('pending');
  });
});

it('сохраняет местные даты конференции по обе стороны полуночи', () => {
  const item = { ...DEMO_ENTRIES[0], eventZone: 'Asia/Singapore',
    start: '2027-05-26T00:00:00+08:00', end: '2027-05-29T00:00:00+08:00' };
  expect(entryWhen({ ...item, allDay: true })).toBe('26 мая — 28 мая · время не указано');
  expect(entryWhen({ ...item, allDay: false })).toMatch(/29 мая.*00:00 Asia\/Singapore/);
});
