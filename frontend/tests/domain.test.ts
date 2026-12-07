import { describe, it, expect } from 'vitest';
import { parseRegistryDate } from '../src/domain/dates';
import { overlaps, findConflicts } from '../src/domain/calendar';
import { importance, urgency, autoScore, sortImportant, sortUrgent, type PriorityContext } from '../src/domain/priority';
import { normalize, matchRule, validateRule } from '../src/domain/rules';
import type { Edition, WatchRule, Person, Participation } from '../src/domain/types';

function edition(p: Partial<Edition> & { id: string }): Edition {
  return { origin: 'scenario', title: p.id, year: 2027, dateRaw: '', tags: [], eventStatus: 'active', ...p };
}

const people: Person[] = [
  { id: 'p-irina', name: 'Ирина Демо', organization: 'АО Демо Лаб', weight: 90 },
  { id: 'p-maxim', name: 'Максим Демо', organization: 'Demo Lab', weight: 60 },
];
const parts: Participation[] = [
  { editionId: 'A', personId: 'p-irina', role: 'speaker', status: 'confirmed', evidenceIds: [] },
  { editionId: 'B', personId: 'p-maxim', role: 'host', status: 'confirmed', evidenceIds: [] },
];
const A = edition({ id: 'A', tags: ['ai'], organizer: 'АО Демо Лаб' });
const B = edition({ id: 'B', tags: ['ai'], organizer: 'Demo Lab' });

function ctx(over: Partial<PriorityContext> = {}): PriorityContext {
  return {
    profile: { userId: 'u', name: 'Софро', interests: ['ai'], goals: ['partnership'] },
    people, participations: parts, deadlines: [], tasks: [], matches: [], marks: [], today: '2027-05-11',
    ...over,
  };
}

describe('importance', () => {
  it('даёт 79 для A и 61 для B при интересе AI и цели partnership', () => {
    expect(importance(A, ctx()).value).toBe(79);
    expect(importance(B, ctx()).value).toBe(61);
  });
  it('падает до 37 при весе Ирины 20', () => {
    const c = ctx({ people: [{ ...people[0], weight: 20 }, people[1]] });
    expect(importance(A, c).value).toBe(37);
  });
  it('announced умножает вес на 0.7, unverified обнуляет', () => {
    const ann = ctx({ participations: [{ ...parts[0], status: 'announced' }] });
    expect(importance(A, ann).value).toBe(Math.round(0.6 * 63 + 25));
    const unv = ctx({ participations: [{ ...parts[0], status: 'unverified' }] });
    expect(importance(A, unv).value).toBe(25);
  });
  it('несколько участников не раздувают балл — берётся максимум', () => {
    const many = ctx({ participations: [...parts, { editionId: 'A', personId: 'p-maxim', role: 'speaker', status: 'confirmed', evidenceIds: [] }] });
    expect(importance(A, many).value).toBe(79);
  });
});

describe('autoScore', () => {
  it('со структурным совпадением правила: A 84, B 71; после снижения веса A 53', () => {
    const m = (id: string) => ({ ruleId: 'r', editionId: id, field: 'Организатор', quote: '', strength: 'structured' as const, matchedDay: 1, historical: true });
    const c = ctx({ matches: [m('A'), m('B')] });
    expect(autoScore(A, c).value).toBe(84);
    expect(autoScore(B, c).value).toBe(71);
    const low = { ...c, people: [{ ...people[0], weight: 20 }, people[1]] };
    expect(autoScore(A, low).value).toBe(53);
  });
  it('текстовое совпадение даёт R=50', () => {
    const c = ctx({ matches: [{ ruleId: 'r', editionId: 'A', field: 'Описание', quote: '', strength: 'text', matchedDay: 1, historical: false }] });
    expect(autoScore(A, c).value).toBe(Math.round(0.75 * 79 + 12.5));
  });
});

describe('urgency', () => {
  const dl = [{ id: 'd', editionId: 'A', kind: 'registration' as const, dueDate: '2027-05-13', evidenceIds: [] }];
  it('80 за два дня, 100 за день и в день срока', () => {
    expect(urgency(A, ctx({ deadlines: dl, today: '2027-05-11' })).value).toBe(80);
    expect(urgency(A, ctx({ deadlines: dl, today: '2027-05-12' })).value).toBe(100);
    expect(urgency(A, ctx({ deadlines: dl, today: '2027-05-13' })).value).toBe(100);
  });
  it('закрытый срок без просроченной задачи — 0', () => {
    expect(urgency(A, ctx({ deadlines: dl, today: '2027-05-14' })).value).toBe(0);
  });
  it('просроченная открытая задача держит 100 до завершения', () => {
    const task = { id: 't', editionId: 'A', deadlineId: 'd', title: 'x', dueDate: '2027-05-13', status: 'open' as const, createdDay: 3, origin: 'card' as const };
    expect(urgency(A, ctx({ deadlines: dl, tasks: [task], today: '2027-05-14' })).value).toBe(100);
    expect(urgency(A, ctx({ deadlines: dl, tasks: [{ ...task, status: 'done' }], today: '2027-05-14' })).value).toBe(0);
  });
  it('без срока — 0 и пояснение', () => {
    const u = urgency(B, ctx());
    expect(u.value).toBe(0);
    expect(u.reason).toBe('Нет известного срока');
  });
  it('шкала 4–7 → 60, 8–14 → 30, дальше → 10', () => {
    const at = (due: string) => urgency(A, ctx({ deadlines: [{ ...dl[0], dueDate: due }], today: '2027-05-10' })).value;
    expect(at('2027-05-15')).toBe(60);
    expect(at('2027-05-20')).toBe(30);
    expect(at('2027-06-30')).toBe(10);
  });
});

describe('порядок «Важно» и «Срочно»', () => {
  const match = (id: string) => ({ ruleId: 'r', editionId: id, field: 'Организатор', quote: '', strength: 'structured' as const, matchedDay: 1, historical: true });
  const low = ctx({ people: [{ ...people[0], weight: 20 }, people[1]], matches: [match('A'), match('B')] });
  it('закреплённый A выше B при меньшем балле', () => {
    const c = { ...low, marks: [{ editionId: 'A', userId: 'u', level: 'critical' as const, isPinned: true, updatedAt: 1 }] };
    expect(sortImportant([B, A], c).map((e) => e.id)).toEqual(['A', 'B']);
  });
  it('после снятия пометки и закрепления B поднимается', () => {
    expect(sortImportant([A, B], low).map((e) => e.id)).toEqual(['B', 'A']);
  });
  it('ручная пометка выше автоматического балла, уровни по порядку', () => {
    const c = { ...low, marks: [{ editionId: 'A', userId: 'u', level: 'interesting' as const, isPinned: false, updatedAt: 1 }] };
    expect(sortImportant([B, A], c).map((e) => e.id)).toEqual(['A', 'B']);
  });
  it('«Срочно» — по срочности, затем важности', () => {
    const c = ctx({ deadlines: [{ id: 'd', editionId: 'B', kind: 'registration', dueDate: '2027-05-12', evidenceIds: [] }] });
    expect(sortUrgent([A, B], c).map((e) => e.id)).toEqual(['B', 'A']);
  });
});

describe('календарь', () => {
  const it1 = { start: '2027-05-13T14:00', end: '2027-05-13T15:00' };
  it('пересечение полуоткрытых интервалов', () => {
    expect(overlaps(it1, { start: '2027-05-13T14:30', end: '2027-05-13T15:30' })).toBe(true);
  });
  it('стык не конфликт', () => {
    expect(overlaps(it1, { start: '2027-05-13T15:00', end: '2027-05-13T16:00' })).toBe(false);
  });
  it('находит конфликты только между активными блоками', () => {
    const items = [
      { id: 'a', title: 'A', kind: 'event' as const, status: 'active' as const, ...it1 },
      { id: 'm', title: 'M', kind: 'meeting' as const, status: 'active' as const, start: '2027-05-13T14:30', end: '2027-05-13T15:30' },
      { id: 'x', title: 'X', kind: 'event' as const, status: 'removed' as const, ...it1 },
    ];
    expect(findConflicts(items).map((c) => [c.a.id, c.b.id])).toEqual([['a', 'm']]);
  });
});

describe('даты реестра', () => {
  it('простой день и диапазон с валидацией', () => {
    expect(parseRegistryDate('15', 'май', 2027)).toEqual({ start: '2027-05-15T00:00', end: '2027-05-16T00:00', allDay: true });
    expect(parseRegistryDate('15-17', 'Май', 2027)).toEqual({ start: '2027-05-15T00:00', end: '2027-05-18T00:00', allDay: true });
  });
  it('tbd, предварительные, переходы и невалидные даты — без интервала', () => {
    expect(parseRegistryDate('tbd', 'май', 2027)).toBeUndefined();
    expect(parseRegistryDate('15-17 (предв.)', 'май', 2027)).toBeUndefined();
    expect(parseRegistryDate('30 мая - 2 июня', 'май', 2027)).toBeUndefined();
    expect(parseRegistryDate('31', 'июнь', 2027)).toBeUndefined();
    expect(parseRegistryDate('17-15', 'май', 2027)).toBeUndefined();
  });
});

describe('правила «Слежу за…»', () => {
  const rule = (p: Partial<WatchRule>): WatchRule => ({
    id: 'r', ownerId: 'u', kind: 'company', value: 'Демо Лаб', aliases: ['Demo Lab'], scope: { kind: 'all' },
    autoImportant: true, route: 'inbox', isActive: true, createdDay: 1, ...p,
  });
  const links = { people, participations: parts };
  it('нормализация: регистр, ё, кавычки, формы ООО/АО', () => {
    expect(normalize('АО «Демо Лаб»')).toBe('демо лаб');
    expect(normalize('ООО "Ёлка"')).toBe('елка');
  });
  it('компания находит организатора по алиасу и по основному значению', () => {
    expect(matchRule(rule({}), B, links)).toMatchObject({ field: 'Организатор', quote: 'Demo Lab', strength: 'structured' });
    expect(matchRule(rule({}), A, links)).toMatchObject({ field: 'Организатор', strength: 'structured' });
  });
  it('совпадение только по границам слов', () => {
    const e = edition({ id: 'X', description: 'Демолабораторная работа' });
    expect(matchRule(rule({ aliases: [] }), e, links)).toBeNull();
  });
  it('упоминание компании в тексте — текстовое совпадение с цитатой', () => {
    const e = edition({ id: 'Y', description: 'Партнёр секции — компания Демо Лаб и другие.' });
    const m = matchRule(rule({ aliases: [] }), e, links);
    expect(m).toMatchObject({ field: 'Описание', strength: 'text' });
    expect(m?.quote).toContain('Демо Лаб');
  });
  it('человек требует контекст и публичную роль', () => {
    expect(validateRule({ kind: 'person', value: 'Ирина Демо', aliases: [], scope: { kind: 'all' } }, [])).toContain('Для правила по человеку укажите компанию или тему');
    const r = rule({ kind: 'person', value: 'Ирина Демо', aliases: [], personContext: 'Демо Лаб' });
    expect(matchRule(r, A, links)).toMatchObject({ field: 'Спикер', strength: 'structured' });
    const onlyName = edition({ id: 'Z', description: 'Ирина Демо' });
    expect(matchRule(r, onlyName, links)).toBeNull();
  });
  it('сайт сравнивает точный домен локально', () => {
    const e = edition({ id: 'S', website: 'https://www.quantum-forum.ru/2027' });
    expect(matchRule(rule({ kind: 'site', value: 'quantum-forum.ru', aliases: [] }), e, links)).toMatchObject({ strength: 'structured', field: 'Официальный сайт' });
    expect(matchRule(rule({ kind: 'site', value: 'forum.ru', aliases: [] }), e, links)).toBeNull();
  });
  it('область «Домен» отсекает записи с другого сайта', () => {
    const e = edition({ id: 'D', website: 'https://other.ru', organizer: 'Demo Lab' });
    expect(matchRule(rule({ scope: { kind: 'domain', value: 'demo-lab.example' } }), e, links)).toBeNull();
  });
  it('валидация: пустое значение, плохой домен, дубль активной конфигурации', () => {
    expect(validateRule({ kind: 'company', value: '  ', aliases: [], scope: { kind: 'all' } }, [])).toContain('Укажите, за чем следить');
    expect(validateRule({ kind: 'site', value: 'не сайт', aliases: [], scope: { kind: 'all' } }, [])).toContain('Укажите домен или адрес страницы, например example.ru');
    const existing = rule({});
    expect(validateRule({ kind: 'company', value: 'демо лаб', aliases: ['Demo Lab'], scope: { kind: 'all' } }, [existing])).toContain('Такое правило уже включено');
  });
});
