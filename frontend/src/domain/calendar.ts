import type { CalendarItem } from './types';
import { toMinutes } from './time';

export function overlaps(a: { start: string; end: string }, b: { start: string; end: string }): boolean {
  return toMinutes(a.start) < toMinutes(b.end) && toMinutes(b.start) < toMinutes(a.end);
}

export interface Conflict {
  id: string;
  a: CalendarItem;
  b: CalendarItem;
}

export function findConflicts(items: CalendarItem[]): Conflict[] {
  const active = items.filter((i) => i.status === 'active');
  const out: Conflict[] = [];
  for (let i = 0; i < active.length; i++) {
    for (let j = i + 1; j < active.length; j++) {
      if (overlaps(active[i], active[j])) {
        const [a, b] = [active[i], active[j]];
        out.push({ id: `${a.id}|${a.start}|${a.end}|${b.id}|${b.start}|${b.end}`, a, b });
      }
    }
  }
  return out;
}
