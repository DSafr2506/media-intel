// Доменные команды: (state, ...args) → Result. Чистые функции; сохранение делает store.
import type { DemoState } from './state';
import { initialState } from './state';
import * as S from '../data/scenario';
import type { AppNotification, DecisionAction, Edition, MarkLevel, Note, RuleRoute, Task, WatchMatch, WatchRule } from '../domain/types';
import { matchRule, validateRule, normalize, type RuleDraft } from '../domain/rules';
import { manualRange } from '../domain/dates';
import { overlaps } from '../domain/calendar';
import { LAST_DAY } from '../domain/time';
import { allEditions, factOf, rangeOf, today, conflicts } from './selectors';

export interface Result {
  state: DemoState;
  error?: string;
  info?: string;
}

const ok = (state: DemoState, info?: string): Result => ({ state, info });
const fail = (state: DemoState, error: string): Result => ({ state, error });

function clone(s: DemoState): DemoState {
  return structuredClone(s);
}

function notify(s: DemoState, n: Omit<AppNotification, 'read' | 'day'> & { day?: number }) {
  if (s.notifications.some((x) => x.id === n.id)) return;
  s.notifications.unshift({ read: false, day: s.day, ...n });
}

function links(s: DemoState) {
  return { people: s.people, participations: s.participations };
}

// ── Правила ─────────────────────────────────────────────────────────────────

export interface RuleOptions {
  autoImportant: boolean;
  route: RuleRoute;
}

export function previewRule(s: DemoState, draft: RuleDraft) {
  const rule: WatchRule = { id: 'preview', ownerId: s.profile.userId, ...draft, autoImportant: false, route: 'matchOnly', isActive: true, createdDay: s.day };
  return allEditions(s)
    .map((e) => ({ e, m: matchRule(rule, e, links(s)) }))
    .filter((x): x is { e: Edition; m: NonNullable<typeof x.m> } => !!x.m);
}

/** Применяет правило к выпускам. historical=true — без уведомлений (уже имевшиеся данные). */
function applyRule(s: DemoState, rule: WatchRule, editions: Edition[], historical: boolean) {
  for (const e of editions) {
    if (s.matches.some((m) => m.ruleId === rule.id && m.editionId === e.id)) continue;
    const m = matchRule(rule, e, links(s));
    if (!m) continue;
    // Для полей, подтверждённых фактом сценария, ссылаемся на его доказательство.
    const evidenceId = m.evidenceId ?? (m.field === 'Организатор' ? factOf(s, e.id, 'organizer')?.evidenceIds[0] : undefined);
    const match: WatchMatch = { ruleId: rule.id, editionId: e.id, ...m, evidenceId, matchedDay: s.day, historical };
    s.matches.push(match);
    if (!historical && rule.route === 'inbox') {
      notify(s, {
        id: `ntf-rule-${rule.id}-${e.id}`,
        kind: 'rule',
        ruleId: rule.id,
        editionId: e.id,
        severity: 'info',
        text: `«${ruleTitle(rule)}»: найдено в «${e.title}» (${m.field})`,
      });
    }
  }
}

export function ruleTitle(r: Pick<WatchRule, 'kind' | 'value'>): string {
  const k = { company: 'Компания', person: 'Человек', keyword: 'Ключевое слово', topic: 'Тема', site: 'Сайт' }[r.kind];
  return `${k}: ${r.value}`;
}

export function addRule(state: DemoState, draft: RuleDraft, opts: RuleOptions): Result {
  const errors = validateRule(draft, state.rules);
  if (errors.length) return fail(state, errors.join('. '));
  const s = clone(state);
  const rule: WatchRule = {
    id: `rule-${s.seq++}`,
    ownerId: s.profile.userId,
    kind: draft.kind,
    value: draft.value.trim(),
    aliases: draft.aliases.map((a) => a.trim()).filter(Boolean),
    personContext: draft.personContext?.trim() || undefined,
    scope: draft.scope,
    autoImportant: opts.autoImportant,
    route: opts.route,
    isActive: true,
    createdDay: s.day,
  };
  s.rules.push(rule);
  applyRule(s, rule, allEditions(s), true);
  const n = s.matches.filter((m) => m.ruleId === rule.id).length;
  return ok(s, n ? `Правило сохранено. Совпадений в имеющихся данных: ${n}` : 'Правило сохранено. Совпадений пока нет — новые записи будут проверяться автоматически');
}

export function toggleRule(state: DemoState, ruleId: string): Result {
  const s = clone(state);
  const r = s.rules.find((x) => x.id === ruleId);
  if (!r) return fail(state, 'Правило не найдено');
  if (!r.isActive) {
    const errors = validateRule(r, s.rules.filter((x) => x.id !== r.id));
    if (errors.length) return fail(state, errors.join('. '));
  }
  r.isActive = !r.isActive;
  if (r.isActive) applyRule(s, r, allEditions(s), true);
  return ok(s, r.isActive ? 'Правило включено' : 'Правило выключено. История совпадений сохранена');
}

export function setRuleRoute(state: DemoState, ruleId: string, route: RuleRoute): Result {
  const s = clone(state);
  const r = s.rules.find((x) => x.id === ruleId);
  if (!r) return fail(state, 'Правило не найдено');
  r.route = route;
  return ok(s);
}

// ── Профиль и люди ────────────────────────────────────────────────────────────

export function toggleInterest(state: DemoState, kind: 'interests' | 'goals', value: string): Result {
  const s = clone(state);
  const list = s.profile[kind];
  s.profile[kind] = list.includes(value) ? list.filter((x) => x !== value) : [...list, value];
  return ok(s);
}

export function setPersonWeight(state: DemoState, personId: string, weight: number): Result {
  if (!Number.isFinite(weight) || weight < 0 || weight > 100) return fail(state, 'Вес — число от 0 до 100');
  const s = clone(state);
  const p = s.people.find((x) => x.id === personId);
  if (!p) return fail(state, 'Человек не найден');
  p.weight = Math.round(weight);
  return ok(s);
}

// ── Пометки и заметки ─────────────────────────────────────────────────────────

export function setMark(state: DemoState, editionId: string, level: MarkLevel | undefined, now: number): Result {
  const s = clone(state);
  const m = s.marks.find((x) => x.editionId === editionId && x.userId === s.profile.userId);
  if (m) {
    m.level = level;
    m.updatedAt = now;
    if (!m.level && !m.isPinned) s.marks = s.marks.filter((x) => x !== m);
  } else if (level) {
    s.marks.push({ editionId, userId: s.profile.userId, level, isPinned: false, updatedAt: now });
  }
  return ok(s);
}

export function togglePin(state: DemoState, editionId: string, now: number): Result {
  const s = clone(state);
  const m = s.marks.find((x) => x.editionId === editionId && x.userId === s.profile.userId);
  if (m) {
    m.isPinned = !m.isPinned;
    m.updatedAt = now;
    if (!m.level && !m.isPinned) s.marks = s.marks.filter((x) => x !== m);
  } else {
    s.marks.push({ editionId, userId: s.profile.userId, isPinned: true, updatedAt: now });
  }
  return ok(s);
}

export function saveNote(state: DemoState, editionId: string, body: string, visibility: Note['visibility'], now: number): Result {
  const s = clone(state);
  const n = s.notes.find((x) => x.editionId === editionId);
  if (!body.trim()) {
    s.notes = s.notes.filter((x) => x.editionId !== editionId);
    return ok(s, 'Заметка удалена');
  }
  if (n) Object.assign(n, { body, visibility, updatedAt: now });
  else s.notes.push({ id: `note-${editionId}`, editionId, authorId: s.profile.userId, body, visibility, createdAt: now, updatedAt: now });
  return ok(s, 'Заметка сохранена');
}

// ── Решения и календарь ───────────────────────────────────────────────────────

export function setDecision(state: DemoState, editionId: string, action: DecisionAction): Result {
  const s = clone(state);
  const e = allEditions(s).find((x) => x.id === editionId);
  if (!e) return fail(state, 'Мероприятие не найдено');
  const d = s.decisions.find((x) => x.editionId === editionId);
  if (d) {
    if (d.action !== action) d.history.push({ action, day: s.day });
    Object.assign(d, { action, day: s.day });
  } else {
    s.decisions.push({ editionId, action, day: s.day, history: [{ action, day: s.day }] });
  }
  const calId = `cal-${editionId}`;
  const item = s.calendar.find((x) => x.id === calId);
  const r = rangeOf(s, e);
  if (action === 'planning') {
    if (!r) return ok(s, 'Решение сохранено. Точная дата неизвестна — в календарь не добавлено');
    if (item) Object.assign(item, { start: r.start, end: r.end, status: 'active' });
    else s.calendar.push({ id: calId, editionId, title: e.title, start: r.start, end: r.end, kind: 'event', status: 'active' });
    return ok(s, 'Добавлено в календарь');
  }
  if (item) item.status = 'removed';
  return ok(s, action === 'skipping' ? 'Мероприятие снято с плана' : 'Решение сохранено');
}

export type ConflictChoice = 'keep' | 'moveMeeting' | 'unplan';

export function resolveConflict(state: DemoState, conflictId: string, choice: ConflictChoice): Result {
  const c = conflicts(state).find((x) => x.id === conflictId);
  if (!c) return fail(state, 'Конфликт уже снят');
  const s = clone(state);
  if (choice === 'keep') {
    s.ackConflicts.push(conflictId);
    return ok(s, 'Оставлено с конфликтом');
  }
  if (choice === 'moveMeeting') {
    const meeting = [c.a, c.b].find((x) => x.kind === 'meeting');
    if (!meeting) return fail(state, 'В конфликте нет встречи для переноса');
    const date = meeting.start.slice(0, 10);
    const slot = { start: `${date}T${S.MEETING_ALT.start.slice(11)}`, end: `${date}T${S.MEETING_ALT.end.slice(11)}` };
    const busy = s.calendar.find((x) => x.status === 'active' && x.id !== meeting.id && overlaps(x, slot));
    if (busy) return fail(state, `Слот 16:00–17:00 занят: «${busy.title}». Встреча осталась на месте`);
    Object.assign(s.calendar.find((x) => x.id === meeting.id)!, slot);
    return ok(s, 'Встреча перенесена на 16:00–17:00');
  }
  const ev = [c.a, c.b].find((x) => x.kind === 'event' && x.editionId);
  if (!ev?.editionId) return fail(state, 'В конфликте нет мероприятия');
  return setDecision(state, ev.editionId, 'considering');
}

// ── Задачи ─────────────────────────────────────────────────────────────────────

export function createTask(state: DemoState, t: Omit<Task, 'status' | 'createdDay'>): Result {
  if (!t.title.trim()) return fail(state, 'Укажите название задачи');
  if (state.tasks.some((x) => x.id === t.id)) return ok(state, 'Такая задача уже есть');
  const s = clone(state);
  s.tasks.push({ ...t, status: 'open', createdDay: s.day });
  return ok(s, 'Задача создана');
}

export function completeTask(state: DemoState, taskId: string): Result {
  const s = clone(state);
  const t = s.tasks.find((x) => x.id === taskId);
  if (!t) return fail(state, 'Задача не найдена');
  if (t.status === 'done') return ok(state);
  Object.assign(t, { status: 'done', doneDay: s.day });
  return ok(s, 'Задача завершена');
}

// ── Уведомления ─────────────────────────────────────────────────────────────────

export function markRead(state: DemoState, id?: string): Result {
  const s = clone(state);
  for (const n of s.notifications) if (!id || n.id === id) n.read = true;
  return ok(s);
}

// ── Ручное добавление ──────────────────────────────────────────────────────────

export interface ManualInput {
  title: string;
  startDate: string;
  endDate: string;
  city: string;
  topic: string;
}

export function duplicateOf(state: DemoState, title: string, year: number): Edition | undefined {
  const key = normalize(title);
  return allEditions(state).find((e) => e.year === year && normalize(e.title) === key);
}

export function addManualEdition(state: DemoState, input: ManualInput, force: boolean): Result & { duplicate?: Edition; field?: string } {
  if (!input.title.trim()) return { ...fail(state, 'Укажите название'), field: 'title' };
  const { range, error } = manualRange(input.startDate, input.endDate);
  if (error) return { ...fail(state, error), field: input.startDate ? 'endDate' : 'startDate' };
  const year = Number((input.startDate || '2027').slice(0, 4));
  const dup = duplicateOf(state, input.title, year);
  if (dup && !force) return { ...fail(state, `Похоже на «${dup.title}». Добавить всё равно?`), duplicate: dup };
  const s = clone(state);
  const e: Edition = {
    id: `manual-${s.seq++}`,
    origin: 'manual',
    title: input.title.trim(),
    year,
    dateRaw: input.startDate ? (input.endDate && input.endDate !== input.startDate ? `${input.startDate} — ${input.endDate}` : input.startDate) : 'Дата не указана',
    city: input.city.trim() || undefined,
    topic: input.topic.trim() || undefined,
    tags: input.topic.split(/[,;/]/).map((t) => t.trim().toLowerCase()).filter(Boolean),
    range,
    eventStatus: 'active',
    arrivedDay: s.day,
  };
  s.editions.unshift(e);
  for (const r of s.rules.filter((x) => x.isActive)) applyRule(s, r, [e], false);
  return ok(s, 'Мероприятие добавлено');
}

// ── Проверка источников ────────────────────────────────────────────────────────

/** Четвергово свидетельство первого источника: A переносится на 14:00–15:00. Один раз. */
function applyThursdayRecheck(s: DemoState) {
  if (s.appliedInputs.includes('in-4-recheck')) return;
  s.appliedInputs.push('in-4-recheck');
  const fact = factOf(s, 'scn-A', 'time');
  if (!fact) return;
  const old = fact.value;
  s.evidence.push(structuredClone(S.evidenceA1v2));
  fact.value = S.TIME_V2;
  fact.evidenceIds = [S.evidenceA1v2.id];
  s.changes.push({ id: 'chg-a-time-4', editionId: 'scn-A', field: 'Время', old, new: S.TIME_V2, day: s.day, evidenceIds: ['ev-a-time-v1', S.evidenceA1v2.id], origin: 'scenario' });
  const item = s.calendar.find((x) => x.id === 'cal-scn-A' && x.status === 'active');
  const e = s.editions.find((x) => x.id === 'scn-A')!;
  const r = rangeOf(s, e)!;
  if (item) Object.assign(item, { start: r.start, end: r.end });
  notify(s, { id: 'ntf-change-a-time', kind: 'change', editionId: 'scn-A', severity: 'warning', text: `«${e.title}»: время изменилось с ${old} на ${S.TIME_V2}` });
}

export interface CheckOutcome {
  status: 'changed' | 'already' | 'unchanged' | 'registry' | 'restored' | 'down';
}

export function checkNow(state: DemoState, editionId: string): Result & CheckOutcome {
  const e = allEditions(state).find((x) => x.id === editionId);
  if (!e) return { ...fail(state, 'Мероприятие не найдено'), status: 'unchanged' };
  if (e.origin === 'registry') return { ...ok(state, 'Запись из снимка реестра. Живая проверка сайтов в демо не выполняется'), status: 'registry' };
  if (e.origin === 'manual') return { ...ok(state, 'Ручная запись — проверять нечего'), status: 'unchanged' };
  const s = clone(state);
  if (editionId === 'scn-A') {
    const src = s.sources.find((x) => x.id === 'src-a1');
    if (src?.health === 'down') {
      src.health = 'ok';
      notify(s, { id: 'ntf-source-restored', kind: 'source', editionId, severity: 'info', text: 'Сайт форума снова отвечает. Расхождение со второй публикацией сохраняется' });
      return { ...ok(s, 'Источник снова доступен. Спор остаётся открытым'), status: 'restored' };
    }
    if (s.day >= 4) {
      if (s.appliedInputs.includes('in-4-recheck')) return { ...ok(state, 'Новых изменений нет. Показан последний diff'), status: 'already' };
      applyThursdayRecheck(s);
      return { ...ok(s, 'Найдено изменение времени'), status: 'changed' };
    }
  }
  for (const ev of s.evidence) {
    if (s.facts.some((f) => f.editionId === editionId && f.evidenceIds.includes(ev.id))) ev.observedDay = s.day;
  }
  return { ...ok(s, 'Источник проверен. Изменений нет'), status: 'unchanged' };
}

// ── Смена дня ─────────────────────────────────────────────────────────────────

function applyDayInputs(s: DemoState) {
  const once = (id: string, fn: () => void) => {
    if (s.appliedInputs.includes(id)) return;
    s.appliedInputs.push(id);
    fn();
  };
  if (s.day >= 2) {
    once('in-2-forum-a', () => {
      s.editions.unshift(structuredClone(S.editionA));
      s.sources.push(structuredClone(S.sourceA1), structuredClone(S.sourceA2));
      s.evidence.push(...structuredClone(S.evidenceA));
      s.facts.push(...structuredClone(S.factsA));
      s.participations.push(structuredClone(S.participationA));
      s.deadlines.push(structuredClone(S.deadlineA));
      const a = s.editions.find((x) => x.id === 'scn-A')!;
      for (const r of s.rules.filter((x) => x.isActive)) applyRule(s, r, [a], false);
      notify(s, { id: 'ntf-new-a', kind: 'system', editionId: 'scn-A', severity: 'info', text: `Новое мероприятие: «${a.title}», 13 мая` });
    });
  }
  if (s.day >= 3) {
    once('in-3-deadline', () => {
      if (s.deadlines.some((d) => d.dueDate >= today(s)))
        notify(s, { id: 'ntf-deadline-a', kind: 'deadline', editionId: 'scn-A', severity: 'warning', text: 'Регистрация на «Форум прикладного ИИ · демо» закрывается завтра' });
    });
  }
  if (s.day >= 5) {
    // Если «Проверить сейчас» пропустили, четверговый вход применяется перед пятничным пакетом.
    applyThursdayRecheck(s);
    once('in-5-dispute', () => {
      s.evidence.push(structuredClone(S.evidenceA2));
      const fact = factOf(s, 'scn-A', 'time');
      if (fact) {
        fact.status = 'disputed';
        fact.alt = { value: S.TIME_ALT, evidenceIds: [S.evidenceA2.id] };
      }
      const src = s.sources.find((x) => x.id === 'src-a1');
      if (src) src.health = 'down';
      s.assistantDown = true;
      s.changes.push({ id: 'chg-a-dispute-5', editionId: 'scn-A', field: 'Время (спор)', old: fact?.value ?? '', new: S.TIME_ALT, day: s.day, evidenceIds: [S.evidenceA2.id], origin: 'scenario' });
      notify(s, { id: 'ntf-dispute-a', kind: 'dispute', editionId: 'scn-A', severity: 'critical', text: `Источники расходятся: ${fact?.value} или ${S.TIME_ALT}. Рабочее значение не изменено` });
      notify(s, { id: 'ntf-source-down', kind: 'source', editionId: 'scn-A', severity: 'warning', text: 'Сайт форума не отвечает. Показано последнее известное значение' });
    });
  }
  if (s.day >= 6) {
    once('in-6-assistant', () => {
      s.assistantDown = false;
      notify(s, { id: 'ntf-assistant-ok', kind: 'system', severity: 'info', text: 'Помощник снова доступен' });
    });
  }
  if (s.day >= 7) {
    once('in-7-summary', () => notify(s, { id: 'ntf-week-summary', kind: 'system', severity: 'info', text: 'Итоги недели готовы' }));
  }
}

export function advanceDay(state: DemoState): Result {
  if (state.day >= LAST_DAY) return fail(state, 'Неделя завершена. Сбросьте демо, чтобы начать заново');
  const s = clone(state);
  s.day += 1;
  applyDayInputs(s);
  return ok(s);
}

/** Повторная доставка пакетов текущего дня — для проверки идемпотентности. */
export function replayDay(state: DemoState): Result {
  const s = clone(state);
  applyDayInputs(s);
  return ok(s);
}

export function resetDemo(): Result {
  return ok(initialState(), 'Демо сброшено к первому дню');
}
