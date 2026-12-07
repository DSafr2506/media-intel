import { describe, it, expect } from 'vitest';
import { initialState, type DemoState } from '../src/application/state';
import * as C from '../src/application/commands';
import * as Sel from '../src/application/selectors';
import { buildDigest, buildDraft } from '../src/application/digest';
import { registryEditions, registryInfo } from '../src/data/registry';

const run = (_s: DemoState, r: C.Result) => {
  expect(r.error).toBeUndefined();
  return r.state;
};
const rule = { kind: 'company' as const, value: 'Демо Лаб', aliases: ['Demo Lab'], scope: { kind: 'all' as const } };
const ed = (s: DemoState, id: string) => Sel.allEditions(s).find((e) => e.id === id)!;

function day1(): DemoState {
  let s = initialState();
  s = run(s, C.toggleInterest(s, 'interests', 'ai'));
  s = run(s, C.toggleInterest(s, 'goals', 'partnership'));
  s = run(s, C.setPersonWeight(s, 'p-irina', 90));
  s = run(s, C.setPersonWeight(s, 'p-maxim', 60));
  s = run(s, C.addRule(s, rule, { autoImportant: true, route: 'inbox' }));
  return s;
}

describe('реестр', () => {
  it('снимок загружен: 186 записей, лист «Китай» не добавляет строк', () => {
    expect(registryInfo.loaded).toBe(true);
    expect(registryEditions).toHaveLength(186);
    expect(registryInfo.summary?.china.matched).toBe(28);
  });
  it('«Форум КВАНТ 2027» — строка 8, дата без интервала', () => {
    const k = registryEditions.find((e) => e.title === 'Форум КВАНТ 2027')!;
    expect(k.sourceRef).toEqual({ sheet: 'Все конференции', row: 8 });
    expect(k.dateRaw).toBe('tbd');
    expect(k.range).toBeUndefined();
  });
});

describe('правила', () => {
  it('предпросмотр показывает B с цитатой и ничего не сохраняет', () => {
    const s = initialState();
    const p = C.previewRule(s, rule);
    expect(p.map((x) => x.e.id)).toContain('scn-B');
    expect(p.find((x) => x.e.id === 'scn-B')!.m).toMatchObject({ field: 'Организатор', quote: 'Demo Lab' });
    expect(s.rules).toHaveLength(0);
    expect(s.matches).toHaveLength(0);
  });
  it('сохранение подсвечивает B без уведомлений, во вторник A даёт ровно одно', () => {
    let s = day1();
    expect(s.matches.map((m) => m.editionId)).toEqual(['scn-B']);
    expect(s.notifications.filter((n) => n.kind === 'rule')).toHaveLength(0);
    s = run(s, C.advanceDay(s));
    s = run(s, C.replayDay(s));
    expect(s.notifications.filter((n) => n.kind === 'rule')).toHaveLength(1);
    expect(s.editions.filter((e) => e.id === 'scn-A')).toHaveLength(1);
    expect(s.matches.filter((m) => m.editionId === 'scn-A')).toHaveLength(1);
  });
  it('выключение убирает активные совпадения, история сохраняется, повторное включение не дублирует', () => {
    let s = day1();
    s = run(s, C.advanceDay(s));
    const id = s.rules[0].id;
    s = run(s, C.toggleRule(s, id));
    expect(Sel.activeMatches(s)).toHaveLength(0);
    expect(s.matches).toHaveLength(2);
    s = run(s, C.toggleRule(s, id));
    expect(s.matches).toHaveLength(2);
    expect(s.notifications.filter((n) => n.kind === 'rule')).toHaveLength(1);
  });
  it('маршрут «в дайджест» не создаёт уведомление, но попадает в итоги', () => {
    let s = initialState();
    s = run(s, C.addRule(s, rule, { autoImportant: false, route: 'digest' }));
    s = run(s, C.advanceDay(s));
    expect(s.notifications.filter((n) => n.kind === 'rule')).toHaveLength(0);
    const sec = buildDigest(s).sections.find((x) => x.title === 'Совпадения правил')!;
    expect(sec.items.some((i) => i.editionId === 'scn-A')).toBe(true);
  });
  it('правило «Человек» без контекста отклоняется', () => {
    const r = C.addRule(initialState(), { kind: 'person', value: 'Ирина Демо', aliases: [], scope: { kind: 'all' } }, { autoImportant: false, route: 'inbox' });
    expect(r.error).toMatch(/компанию или тему/);
  });
});

describe('неделя 1→7', () => {
  it('основной путь показа', () => {
    let s = day1();
    // Вт
    s = run(s, C.advanceDay(s));
    expect(Sel.scoresOf(s, ed(s, 'scn-A')).urgency.value).toBe(80);
    expect(Sel.scoresOf(s, ed(s, 'scn-A')).auto.value).toBe(84);
    s = run(s, C.setMark(s, 'scn-A', 'critical', 1));
    s = run(s, C.togglePin(s, 'scn-A', 2));
    s = run(s, C.saveNote(s, 'scn-A', 'Уточнить окно для встречи', 'team', 3));
    s = run(s, C.setDecision(s, 'scn-A', 'planning'));
    expect(s.calendar.find((c) => c.id === 'cal-scn-A')).toMatchObject({ start: '2027-05-13T10:00', end: '2027-05-13T11:00' });
    expect(Sel.openConflicts(s)).toHaveLength(0);
    // Ср
    s = run(s, C.advanceDay(s));
    expect(Sel.scoresOf(s, ed(s, 'scn-A')).urgency.value).toBe(100);
    const sug = Sel.taskSuggestions(s)[0];
    s = run(s, C.createTask(s, { id: sug.id, editionId: sug.editionId, deadlineId: sug.deadlineId, title: sug.title, dueDate: sug.dueDate, origin: 'assistant' }));
    s = run(s, C.createTask(s, { id: sug.id, editionId: sug.editionId, deadlineId: sug.deadlineId, title: sug.title, dueDate: sug.dueDate, origin: 'card' }));
    expect(s.tasks).toHaveLength(1);
    // Чт
    s = run(s, C.advanceDay(s));
    const chk = C.checkNow(s, 'scn-A');
    expect(chk.status).toBe('changed');
    s = chk.state;
    expect(C.checkNow(s, 'scn-A').status).toBe('already');
    expect(s.calendar.find((c) => c.id === 'cal-scn-A')).toMatchObject({ start: '2027-05-13T14:00' });
    const conf = Sel.openConflicts(s);
    expect(conf).toHaveLength(1);
    expect(Sel.markOf(s, 'scn-A')?.level).toBe('critical');
    expect(Sel.noteOf(s, 'scn-A')?.body).toBe('Уточнить окно для встречи');
    s = run(s, C.resolveConflict(s, conf[0].id, 'moveMeeting'));
    expect(Sel.openConflicts(s)).toHaveLength(0);
    // Пт
    s = run(s, C.advanceDay(s));
    expect(Sel.factOf(s, 'scn-A', 'time')).toMatchObject({ value: '14:00–15:00', status: 'disputed', alt: { value: '17:00–18:00' } });
    expect(s.sources.find((x) => x.id === 'src-a1')?.health).toBe('down');
    expect(s.assistantDown).toBe(true);
    expect(Sel.isRegistrationOpen(s, 'scn-A')).toBe(false);
    expect(Sel.scoresOf(s, ed(s, 'scn-A')).urgency.value).toBe(100); // просроченная задача
    s = C.checkNow(s, 'scn-A').state;
    expect(s.sources.find((x) => x.id === 'src-a1')?.health).toBe('ok');
    expect(Sel.factOf(s, 'scn-A', 'time')?.status).toBe('disputed');
    s = run(s, C.completeTask(s, s.tasks[0].id));
    expect(Sel.scoresOf(s, ed(s, 'scn-A')).urgency.value).toBe(0);
    // Сб
    s = run(s, C.advanceDay(s));
    expect(s.assistantDown).toBe(false);
    s = run(s, C.setPersonWeight(s, 'p-irina', 20));
    expect(Sel.scoresOf(s, ed(s, 'scn-A')).importance.value).toBe(37);
    expect(Sel.scoresOf(s, ed(s, 'scn-A')).auto.value).toBe(53);
    expect(Sel.importantList(s)[0].id).toBe('scn-A');
    s = run(s, C.togglePin(s, 'scn-A', 4));
    s = run(s, C.setMark(s, 'scn-A', undefined, 5));
    const order = Sel.importantList(s).map((e) => e.id);
    expect(order.indexOf('scn-B')).toBeLessThan(order.indexOf('scn-A'));
    // Вс
    s = run(s, C.advanceDay(s));
    const draft = buildDraft(s, ed(s, 'scn-A'));
    expect(draft.text).toBeDefined();
    expect(draft.text).not.toMatch(/14:00|17:00/);
    expect(draft.text).not.toMatch(/Уточнить окно/);
    expect(draft.text).not.toMatch(/Программа/);
    expect(draft.omitted.join(' ')).toMatch(/Время — источники расходятся/);
    const digestText = JSON.stringify(buildDigest(s));
    expect(digestText).not.toMatch(/Уточнить окно/);
    expect(C.advanceDay(s).error).toBeDefined();
  });

  it('если «Проверить сейчас» пропущено, четверговый вход применяется перед пятничным спором один раз', () => {
    let s = day1();
    for (let i = 0; i < 4; i++) s = run(s, C.advanceDay(s));
    expect(s.day).toBe(5);
    expect(s.changes.filter((c) => c.id === 'chg-a-time-4')).toHaveLength(1);
    expect(Sel.factOf(s, 'scn-A', 'time')?.value).toBe('14:00–15:00');
    s = run(s, C.replayDay(s));
    expect(s.changes).toHaveLength(2);
  });

  it('итоги отличаются при разных решениях', () => {
    let a = day1();
    let b = day1();
    a = run(a, C.advanceDay(a));
    b = run(b, C.advanceDay(b));
    a = run(a, C.setDecision(a, 'scn-A', 'planning'));
    b = run(b, C.setDecision(b, 'scn-A', 'skipping'));
    for (let i = 0; i < 5; i++) {
      a = run(a, C.advanceDay(a));
      b = run(b, C.advanceDay(b));
    }
    expect(JSON.stringify(buildDigest(a))).not.toEqual(JSON.stringify(buildDigest(b)));
  });

  it('альтернативный слот занят — встреча остаётся на месте', () => {
    let s = day1();
    s.calendar.push({ id: 'cal-busy', title: 'Созвон', start: '2027-05-13T16:30', end: '2027-05-13T17:30', kind: 'meeting', status: 'active' });
    for (let i = 0; i < 2; i++) s = run(s, C.advanceDay(s));
    s = run(s, C.setDecision(s, 'scn-A', 'planning'));
    s = run(s, C.advanceDay(s));
    s = C.checkNow(s, 'scn-A').state;
    const c = Sel.openConflicts(s).find((x) => x.id.includes('cal-scn-A'))!;
    const r = C.resolveConflict(s, c.id, 'moveMeeting');
    expect(r.error).toMatch(/занят/);
    expect(r.state.calendar.find((x) => x.id === 'cal-meeting')?.start).toBe('2027-05-13T14:30');
  });

  it('черновик для записи реестра — сообщение о нехватке фактов', () => {
    const s = initialState();
    expect(buildDraft(s, registryEditions[0]).error).toMatch(/Недостаточно подтверждённых фактов/);
  });

  it('ручной ввод: пустое название, порядок дат, дубль', () => {
    const s = initialState();
    expect(C.addManualEdition(s, { title: ' ', startDate: '', endDate: '', city: '', topic: '' }, false).field).toBe('title');
    expect(C.addManualEdition(s, { title: 'X', startDate: '2027-05-10', endDate: '2027-05-09', city: '', topic: '' }, false).error).toMatch(/раньше/);
    const dup = C.addManualEdition(s, { title: 'форум  КВАНТ 2027', startDate: '2027-01-20', endDate: '', city: '', topic: '' }, false);
    expect(dup.duplicate?.title).toBe('Форум КВАНТ 2027');
    expect(C.addManualEdition(s, { title: 'форум  КВАНТ 2027', startDate: '2027-01-20', endDate: '', city: '', topic: '' }, true).state.editions[0].origin).toBe('manual');
  });
});
