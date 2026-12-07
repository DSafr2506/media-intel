import type { DateRange } from './types';
import { addDays } from './time';

const MONTHS: Record<string, number> = {
  январь: 1, февраль: 2, март: 3, апрель: 4, май: 5, июнь: 6,
  июль: 7, август: 8, сентябрь: 9, октябрь: 10, ноябрь: 11, декабрь: 12,
};

function pad(n: number): string {
  return String(n).padStart(2, '0');
}

function isRealDate(y: number, m: number, d: number): boolean {
  const t = new Date(Date.UTC(y, m - 1, d));
  return t.getUTCFullYear() === y && t.getUTCMonth() === m - 1 && t.getUTCDate() === d;
}

/** Только «D» или «D-D» с русским месяцем. Всё остальное — без интервала, показывается исходным текстом. */
export function parseRegistryDate(dateRaw: string, monthRaw: string | undefined, year: number): DateRange | undefined {
  const m = MONTHS[(monthRaw ?? '').trim().toLowerCase()];
  const match = /^\s*(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\s*$/.exec(dateRaw ?? '');
  if (!m || !match || !year) return undefined;
  const d1 = Number(match[1]);
  const d2 = match[2] ? Number(match[2]) : d1;
  if (d2 < d1 || !isRealDate(year, m, d1) || !isRealDate(year, m, d2)) return undefined;
  const start = `${year}-${pad(m)}-${pad(d1)}`;
  const endExclusive = addDays(`${year}-${pad(m)}-${pad(d2)}`, 1);
  return { start: `${start}T00:00`, end: `${endExclusive}T00:00`, allDay: true };
}

/** Ручной ввод: даты включительно в форме → полуоткрытый интервал. */
export function manualRange(startDate: string, endDate: string): { range?: DateRange; error?: string } {
  if (!startDate && !endDate) return {};
  if (!startDate) return { error: 'Укажите дату начала' };
  const end = endDate || startDate;
  if (end < startDate) return { error: 'Дата окончания раньше даты начала' };
  return { range: { start: `${startDate}T00:00`, end: `${addDays(end, 1)}T00:00`, allDay: true } };
}
