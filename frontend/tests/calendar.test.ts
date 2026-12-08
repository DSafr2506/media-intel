import { describe, expect, it } from 'vitest';
import { initialState } from '../src/application/state';
import { advanceDay, replayDay, setDecision, resolveConflict } from '../src/application/commands';
import { openConflicts } from '../src/application/selectors';
import { catalogEvents, monthDays, onDate, undatedEvents } from '../src/application/calendar';

describe('автоматический календарь каталога', () => {
  it('включает известные даты без решения об участии, не выдумывает даты tbd', () => {
    const s = initialState();
    expect(s.decisions).toHaveLength(0);
    expect(catalogEvents(s).some((e) => e.editionId === 'scn-B')).toBe(true);
    expect(undatedEvents(s).some((e) => e.title === 'Форум КВАНТ 2027')).toBe(true);
    expect(catalogEvents(s).some((e) => e.title === 'Форум КВАНТ 2027')).toBe(false);
  });
  it('обновляет запись автоматически при переносе и не создаёт дубликат', () => {
    let s = advanceDay(initialState()).state;
    const before = catalogEvents(s).find((e) => e.editionId === 'scn-A')!;
    expect(before.start).toBe('2027-05-13T10:00');
    s = advanceDay(advanceDay(s).state).state;
    const after = catalogEvents(s).find((e) => e.editionId === 'scn-A')!;
    expect(after.id).toBe(before.id);
    expect(after.start).toBe('2027-05-13T14:00');
    s = replayDay(s).state;
    expect(catalogEvents(s).filter((e) => e.editionId === 'scn-A')).toHaveLength(1);
    expect(s.changes.filter((c) => c.id === 'chg-a-time-4')).toHaveLength(1);
  });
  it('при споре сохраняет рабочее время и явно помечает противоречие', () => {
    let s = initialState();
    for (let i = 0; i < 4; i++) s = advanceDay(s).state;
    expect(catalogEvents(s).find((e) => e.editionId === 'scn-A')).toMatchObject({ start: '2027-05-13T14:00', disputed: true });
  });
  it('отказ от участия не удаляет событие из общего каталога; отмена удаляет', () => {
    let s = advanceDay(initialState()).state;
    s = setDecision(s, 'scn-A', 'skipping').state;
    expect(catalogEvents(s).some((e) => e.editionId === 'scn-A')).toBe(true);
    s.editions.find((e) => e.id === 'scn-A')!.eventStatus = 'cancelled';
    expect(catalogEvents(s).some((e) => e.editionId === 'scn-A')).toBe(false);
  });
  it('сохраняет многодневный полуоткрытый интервал и не включает следующий день', () => {
    const event = { start: '2027-05-13T00:00', end: '2027-05-16T00:00' };
    expect(onDate(event, '2027-05-13')).toBe(true);
    expect(onDate(event, '2027-05-15')).toBe(true);
    expect(onDate(event, '2027-05-16')).toBe(false);
  });
  it('сетка начинается с понедельника и включает все дни месяца', () => {
    const dates = monthDays('2027-05');
    expect(dates).toHaveLength(42);
    expect(new Date(`${dates[0]}T00:00:00Z`).getUTCDay()).toBe(1);
    expect(dates).toContain('2027-05-01');
    expect(dates).toContain('2027-05-31');
  });
  it('принятый конфликт показывается заново, если время пересечения изменилось', () => {
    let s = initialState();
    for (let i = 0; i < 3; i++) s = advanceDay(s).state;
    s = setDecision(s, 'scn-A', 'planning').state;
    const c = openConflicts(s)[0];
    s = resolveConflict(s, c.id, 'keep').state;
    expect(openConflicts(s)).toHaveLength(0);
    s.calendar.find((i) => i.id === 'cal-meeting')!.start = '2027-05-13T14:45';
    expect(openConflicts(s)).toHaveLength(1);
  });
});
