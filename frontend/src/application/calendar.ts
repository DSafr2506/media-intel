import type { DemoState } from './state';
import type { CalendarItem, Edition } from '../domain/types';
import { allEditions, confidenceOf, decisionOf, rangeOf } from './selectors';
import { addDays } from '../domain/time';

export interface CatalogEvent extends CalendarItem {
  allDay: boolean;
  edition: Edition;
  certainty: string;
  disputed: boolean;
}

/** Каталог строится из карточек, а не из решений об участии. Один выпуск = одна запись. */
export function catalogEvents(s: DemoState): CatalogEvent[] {
  return allEditions(s).flatMap((e): CatalogEvent[] => {
    const r = rangeOf(s, e);
    if (!r || e.eventStatus === 'cancelled') return [];
    const disputed = s.facts.some((f) => f.editionId === e.id && f.status === 'disputed');
    return [{
      id: `catalog-${e.id}`, editionId: e.id, edition: e, title: e.title,
      start: r.start, end: r.end, allDay: r.allDay, kind: 'event', status: 'active',
      certainty: confidenceOf(s, e).label, disputed,
    }];
  }).sort((a, b) => a.start.localeCompare(b.start) || a.id.localeCompare(b.id));
}

export function undatedEvents(s: DemoState): Edition[] {
  return allEditions(s).filter((e) => e.eventStatus === 'active' && !rangeOf(s, e));
}

export function onDate(event: { start: string; end: string }, date: string): boolean {
  return event.start < `${addDays(date, 1)}T00:00` && event.end > `${date}T00:00`;
}

export function monthDays(month: string): string[] {
  const first = `${month}-01`;
  const weekday = new Date(`${first}T00:00:00Z`).getUTCDay();
  const start = addDays(first, -((weekday + 6) % 7));
  return Array.from({ length: 42 }, (_, i) => addDays(start, i));
}

export function moveMonth(month: string, delta: number): string {
  const [year, number] = month.split('-').map(Number);
  return new Date(Date.UTC(year, number - 1 + delta, 1)).toISOString().slice(0, 7);
}

export function attendanceLabel(s: DemoState, e: Edition): string {
  return decisionOf(s, e.id)?.action === 'planning' ? 'Планирую участие' : 'В общем календаре';
}
