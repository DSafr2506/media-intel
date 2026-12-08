import type { Deadline, Edition, MarkLevel, Participation, Person, Profile, Task, UserMark, WatchMatch } from './types';
import { daysBetween } from './time';

export interface PriorityContext {
  profile: Profile;
  people: Person[];
  participations: Participation[];
  deadlines: Deadline[];
  tasks: Task[];
  /** Только совпадения активных правил */
  matches: WatchMatch[];
  marks: UserMark[];
  today: string;
}


function norm(tags: string[]): Set<string> {
  return new Set(tags.map((t) => t.trim().toLowerCase()).filter(Boolean));
}

function intersects(a: string[], b: string[]): boolean {
  const s = norm(b);
  return [...norm(a)].some((t) => s.has(t));
}

export interface Score {
  value: number;
  reasons: string[];
}

/** Приоритет задают темы и цели, без отслеживания конкретных людей. */
export function importance(e: Edition, c: PriorityContext): Score & { T: number; G: number } {
  const T = intersects(e.tags, c.profile.interests) ? 100 : 0;
  const G = intersects(e.tags, c.profile.goals) ? 100 : 0;
  const reasons: string[] = [];
  if (T) reasons.push('Совпадает с темами');
  if (G) reasons.push('Совпадает с целями');
  return { value: Math.round(0.7 * T + 0.3 * G), T, G, reasons };
}

function scale(days: number): number {
  if (days <= 1) return 100;
  if (days <= 3) return 80;
  if (days <= 7) return 60;
  if (days <= 14) return 30;
  return 10;
}

export function urgency(e: Edition, c: PriorityContext): { value: number; reason: string } {
  const overdue = c.tasks.find((t) => t.editionId === e.id && t.status === 'open' && t.dueDate && t.dueDate < c.today);
  if (overdue) return { value: 100, reason: `Просрочена задача «${overdue.title}»` };
  const open = c.deadlines
    .filter((d) => d.editionId === e.id && d.dueDate >= c.today)
    .sort((a, b) => a.dueDate.localeCompare(b.dueDate))[0];
  if (open) {
    const days = daysBetween(c.today, open.dueDate);
    const label = days === 0 ? 'сегодня' : days === 1 ? 'завтра' : `через ${days} дн.`;
    return { value: scale(days), reason: `Регистрация до ${open.dueDate.slice(8, 10)}.${open.dueDate.slice(5, 7)} — ${label}` };
  }
  if (c.deadlines.some((d) => d.editionId === e.id)) return { value: 0, reason: 'Срок прошёл' };
  return { value: 0, reason: 'Нет известного срока' };
}

export function autoScore(e: Edition, c: PriorityContext): Score & { I: number } {
  const imp = importance(e, c);
  return { value: imp.value, I: imp.value, reasons: imp.reasons };
}

const LEVEL_RANK: Record<MarkLevel, number> = { critical: 3, important: 2, interesting: 1 };

function markOf(e: Edition, c: PriorityContext): UserMark | undefined {
  return c.marks.find((m) => m.editionId === e.id && m.userId === c.profile.userId);
}

/** Закреплённые → ручные пометки (Критично → Важно → Интересно) → остальные. Внутри: уровень, балл, срочность, ID. */
export function sortImportant(list: Edition[], c: PriorityContext): Edition[] {
  const key = (e: Edition) => {
    const m = markOf(e, c);
    const group = m?.isPinned ? 2 : m?.level ? 1 : 0;
    return { group, level: m?.level ? LEVEL_RANK[m.level] : 0, auto: autoScore(e, c).value, u: urgency(e, c).value };
  };
  const keyed = list.map((e) => ({ e, k: key(e) }));
  keyed.sort((x, y) =>
    y.k.group - x.k.group || y.k.level - x.k.level || y.k.auto - x.k.auto || y.k.u - x.k.u || x.e.id.localeCompare(y.e.id),
  );
  return keyed.map((x) => x.e);
}

export function sortUrgent(list: Edition[], c: PriorityContext): Edition[] {
  const keyed = list.map((e) => ({ e, u: urgency(e, c).value, i: importance(e, c).value }));
  keyed.sort((x, y) => y.u - x.u || y.i - x.i || x.e.id.localeCompare(y.e.id));
  return keyed.map((x) => x.e);
}
