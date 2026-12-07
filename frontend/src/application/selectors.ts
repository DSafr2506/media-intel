import type { DemoState } from './state';
import type { CalendarItem, Edition, Evidence, Fact, WatchMatch } from '../domain/types';
import { registryEditions, registryEvidence } from '../data/registry';
import { dayDate, addDays, formatDate } from '../domain/time';
import { findConflicts, type Conflict } from '../domain/calendar';
import { autoScore, importance, sortImportant, sortUrgent, urgency, type PriorityContext } from '../domain/priority';

export function allEditions(s: DemoState): Edition[] {
  return [...s.editions, ...registryEditions];
}

export function today(s: DemoState): string {
  return dayDate(s.day);
}

export function activeMatches(s: DemoState): WatchMatch[] {
  const active = new Set(s.rules.filter((r) => r.isActive).map((r) => r.id));
  return s.matches.filter((m) => active.has(m.ruleId));
}

export function priorityContext(s: DemoState): PriorityContext {
  return {
    profile: s.profile,
    people: s.people,
    participations: s.participations,
    deadlines: s.deadlines,
    tasks: s.tasks,
    matches: activeMatches(s),
    marks: s.marks,
    today: today(s),
  };
}

export function factOf(s: DemoState, editionId: string, field: Fact['field']): Fact | undefined {
  return s.facts.find((f) => f.editionId === editionId && f.field === field);
}

/** Рабочий интервал выпуска: сценарий — из фактов даты и времени, реестр/ручной — из простой даты. */
export function rangeOf(s: DemoState, e: Edition): { start: string; end: string; allDay: boolean } | undefined {
  if (e.origin === 'scenario') {
    const date = factOf(s, e.id, 'date')?.value;
    const time = factOf(s, e.id, 'time')?.value;
    if (!date || !time) return undefined;
    const [a, b] = time.split('–');
    return { start: `${date}T${a}`, end: `${date}T${b}`, allDay: false };
  }
  return e.range;
}

export function evidenceById(s: DemoState, id: string): Evidence | undefined {
  return s.evidence.find((e) => e.id === id);
}

export function evidenceFor(s: DemoState, e: Edition): Evidence[] {
  const reg = registryEvidence(e);
  if (reg) return [reg];
  const ids = new Set([
    ...s.facts.filter((f) => f.editionId === e.id).flatMap((f) => [...f.evidenceIds, ...(f.alt?.evidenceIds ?? [])]),
    ...s.participations.filter((p) => p.editionId === e.id).flatMap((p) => p.evidenceIds),
    ...s.deadlines.filter((d) => d.editionId === e.id).flatMap((d) => d.evidenceIds),
  ]);
  return s.evidence.filter((x) => ids.has(x.id));
}

export function sourceLabel(s: DemoState, sourceId: string): string {
  if (sourceId === 'src-registry') return 'Реестр XLSX';
  return s.sources.find((x) => x.id === sourceId)?.label ?? sourceId;
}

export type Confidence = { label: string; tone: 'ok' | 'warn' | 'bad' | 'neutral' };

/** Достоверность отдельно от важности: метка реестра или худшее состояние критичных фактов. */
export function confidenceOf(s: DemoState, e: Edition): Confidence {
  if (e.origin === 'registry') {
    const l = e.reliabilityLabel ?? 'Нет метки';
    return { label: l, tone: /официальн/i.test(l) ? 'ok' : /уточн/i.test(l) ? 'bad' : 'warn' };
  }
  if (e.origin === 'manual') return { label: 'Добавлено вручную', tone: 'neutral' };
  const facts = s.facts.filter((f) => f.editionId === e.id);
  if (facts.some((f) => f.status === 'disputed')) return { label: 'Противоречие', tone: 'bad' };
  const down = evidenceFor(s, e).some((ev) => s.sources.find((x) => x.id === ev.sourceId)?.health === 'down');
  if (down) return { label: 'Источник недоступен', tone: 'warn' };
  return { label: 'Подтверждено в сценарии', tone: 'ok' };
}

export function markOf(s: DemoState, editionId: string) {
  return s.marks.find((m) => m.editionId === editionId && m.userId === s.profile.userId);
}

export function decisionOf(s: DemoState, editionId: string) {
  return s.decisions.find((d) => d.editionId === editionId);
}

export function noteOf(s: DemoState, editionId: string) {
  return s.notes.find((n) => n.editionId === editionId);
}

export function scoresOf(s: DemoState, e: Edition) {
  const c = priorityContext(s);
  return { importance: importance(e, c), auto: autoScore(e, c), urgency: urgency(e, c), confidence: confidenceOf(s, e) };
}

/** Кандидаты для «Важно»: всё, что имеет пометку, совпадение или ненулевой балл. */
export function importantList(s: DemoState, limit = 8): Edition[] {
  const c = priorityContext(s);
  const list = allEditions(s).filter(
    (e) => e.eventStatus === 'active' && (markOf(s, e.id) || c.matches.some((m) => m.editionId === e.id) || autoScore(e, c).value > 0),
  );
  return sortImportant(list, c).slice(0, limit);
}

export function urgentList(s: DemoState, limit = 6): Edition[] {
  const c = priorityContext(s);
  return sortUrgent(allEditions(s).filter((e) => urgency(e, c).value > 0), c).slice(0, limit);
}

export function conflicts(s: DemoState): Conflict[] {
  return findConflicts(s.calendar);
}

export function openConflicts(s: DemoState): Conflict[] {
  return conflicts(s).filter((c) => !s.ackConflicts.includes(c.id));
}

/** Потенциальное пересечение для незапланированного выпуска. */
export function potentialConflicts(s: DemoState, e: Edition): CalendarItem[] {
  const r = rangeOf(s, e);
  if (!r) return [];
  const probe: CalendarItem = { id: `probe-${e.id}`, title: e.title, start: r.start, end: r.end, kind: 'event', status: 'active' };
  return findConflicts([probe, ...s.calendar.filter((i) => i.editionId !== e.id)])
    .filter((c) => c.a.id === probe.id || c.b.id === probe.id)
    .map((c) => (c.a.id === probe.id ? c.b : c.a));
}

export function isRegistrationOpen(s: DemoState, editionId: string): boolean {
  return s.deadlines.some((d) => d.editionId === editionId && d.dueDate >= today(s));
}

export interface TaskSuggestion {
  id: string;
  editionId: string;
  deadlineId?: string;
  title: string;
  dueDate: string;
  reason: string;
}

export function taskSuggestions(s: DemoState): TaskSuggestion[] {
  const out: TaskSuggestion[] = [];
  for (const d of s.deadlines) {
    if (d.dueDate < today(s)) continue;
    if (decisionOf(s, d.editionId)?.action === 'skipping') continue;
    const id = `task-reg-${d.id}`;
    if (s.tasks.some((t) => t.id === id)) continue;
    const e = allEditions(s).find((x) => x.id === d.editionId);
    if (!e) continue;
    out.push({ id, editionId: e.id, deadlineId: d.id, title: `Зарегистрироваться: ${e.title}`, dueDate: d.dueDate, reason: `Регистрация открыта до ${formatDate(d.dueDate)}` });
  }
  for (const f of s.facts.filter((x) => x.status === 'disputed')) {
    const id = `task-clarify-${f.id}`;
    if (s.tasks.some((t) => t.id === id)) continue;
    const e = allEditions(s).find((x) => x.id === f.editionId);
    if (!e) continue;
    out.push({ id, editionId: e.id, title: `Уточнить время: ${e.title}`, dueDate: addDays(today(s), 1), reason: 'Источники расходятся во времени' });
  }
  return out;
}

export function unreadCount(s: DemoState): number {
  return s.notifications.filter((n) => !n.read).length;
}

export function personEditions(s: DemoState, personId: string) {
  return s.participations
    .filter((p) => p.personId === personId)
    .map((p) => ({ p, e: allEditions(s).find((x) => x.id === p.editionId) }))
    .filter((x): x is { p: typeof x.p; e: Edition } => !!x.e);
}
