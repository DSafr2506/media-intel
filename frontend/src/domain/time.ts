// Сценарное время. Все вычисления по строкам 'YYYY-MM-DD[THH:mm]' без часового пояса машины.

export const SCENARIO_START = '2027-05-10';
export const LAST_DAY = 7;

function parts(iso: string): number[] {
  const [d, t = '00:00'] = iso.split('T');
  const [y, m, dd] = d.split('-').map(Number);
  const [h, mi] = t.split(':').map(Number);
  return [y, m, dd, h, mi];
}

/** Минуты от эпохи для наивного времени Europe/Moscow — только для сравнения. */
export function toMinutes(iso: string): number {
  const [y, m, d, h, mi] = parts(iso);
  return Date.UTC(y, m - 1, d, h, mi) / 60000;
}

export function addDays(date: string, n: number): string {
  const [y, m, d] = parts(date);
  const t = new Date(Date.UTC(y, m - 1, d + n));
  return t.toISOString().slice(0, 10);
}

export function daysBetween(from: string, to: string): number {
  return Math.round((toMinutes(to.slice(0, 10)) - toMinutes(from.slice(0, 10))) / 1440);
}

export function dayDate(day: number): string {
  return addDays(SCENARIO_START, day - 1);
}

const WEEKDAYS = ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];
const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];

export function weekday(date: string): string {
  const [y, m, d] = parts(date);
  return WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
}

export function formatDate(date: string): string {
  const [y, m, d] = parts(date);
  return `${d} ${MONTHS_GEN[m - 1]} ${y}`;
}

export function formatShort(date: string): string {
  const [, m, d] = parts(date);
  return `${String(d).padStart(2, '0')}.${String(m).padStart(2, '0')}`;
}

export function hhmm(iso: string): string {
  return iso.slice(11, 16);
}

export function formatRange(start: string, end: string, allDay: boolean): string {
  if (allDay) {
    const last = addDays(end.slice(0, 10), -1);
    return last === start.slice(0, 10)
      ? formatDate(start.slice(0, 10))
      : `${formatDate(start.slice(0, 10))} — ${formatDate(last)}`;
  }
  return `${formatDate(start.slice(0, 10))}, ${hhmm(start)}–${hhmm(end)}`;
}
