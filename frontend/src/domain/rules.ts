import type { Edition, Participation, Person, RuleKind, RuleScope, WatchRule } from './types';

const LEGAL_FORMS = new Set(['ооо', 'ао', 'пао', 'зао', 'оао', 'ип', 'llc', 'inc', 'ltd', 'gmbh']);

function tokens(text: string): string[] {
  return text
    .toLowerCase()
    .replace(/ё/g, 'е')
    .replace(/[«»"“”„'’`]/g, ' ')
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
}

/** Регистр, ё/е, кавычки, пробелы и формы ООО/АО. */
export function normalize(text: string): string {
  return tokens(text).filter((t) => !LEGAL_FORMS.has(t)).join(' ');
}

/** Ищет фразу по границам слов. Возвращает индекс токена или -1. */
function findPhrase(hay: string, phrase: string): boolean {
  const h = normalize(hay).split(' ');
  const p = normalize(phrase).split(' ').filter(Boolean);
  if (!p.length) return false;
  for (let i = 0; i + p.length <= h.length; i++) {
    if (p.every((t, j) => h[i + j] === t)) return true;
  }
  return false;
}

/** Короткая исходная цитата вокруг совпадения. */
function quoteAround(text: string, phrase: string): string {
  const lower = text.toLowerCase().replace(/ё/g, 'е');
  const first = normalize(phrase).split(' ')[0] ?? '';
  const idx = lower.indexOf(first);
  if (idx < 0) return text.length > 120 ? `${text.slice(0, 117)}…` : text;
  const from = Math.max(0, idx - 40);
  const to = Math.min(text.length, idx + phrase.length + 50);
  return `${from > 0 ? '…' : ''}${text.slice(from, to).trim()}${to < text.length ? '…' : ''}`;
}

export function hostOf(url: string): string | null {
  try {
    const u = new URL(/^https?:\/\//i.test(url) ? url : `https://${url}`);
    if (!u.hostname.includes('.')) return null;
    return u.hostname.toLowerCase().replace(/^www\./, '');
  } catch {
    return null;
  }
}

export function normalizeUrl(url: string): string | null {
  const host = hostOf(url);
  if (!host) return null;
  const u = new URL(/^https?:\/\//i.test(url) ? url : `https://${url}`);
  const path = u.pathname.replace(/\/+$/, '');
  return `${host}${path}`;
}

function inScope(scope: RuleScope, e: Edition): boolean {
  if (scope.kind === 'all') return true;
  if (!e.website || !scope.value) return false;
  if (scope.kind === 'domain') return hostOf(e.website) === hostOf(scope.value);
  return normalizeUrl(e.website) === normalizeUrl(scope.value);
}

export interface MatchResult {
  field: string;
  quote: string;
  strength: 'structured' | 'text';
  evidenceId?: string;
}

export interface Links {
  people: Person[];
  participations: Participation[];
}

const ROLE_LABEL = { speaker: 'Спикер', organizer: 'Организатор', host: 'Ведущий' } as const;

function textFields(e: Edition): [string, string | undefined][] {
  return [
    ['Название', e.title],
    ['Тематика', e.topic],
    ['Описание', e.description],
    ['Исходный аудит', e.auditRaw],
  ];
}

/** Лучшее доказательство для пары «правило, выпуск». Без доказательства — null. */
export function matchRule(rule: WatchRule, e: Edition, links: Links): MatchResult | null {
  if (!inScope(rule.scope, e)) return null;
  const phrases = [rule.value, ...rule.aliases].map((p) => p.trim()).filter(Boolean);
  const hit = (text?: string) => (text ? phrases.find((p) => findPhrase(text, p)) : undefined);
  const roles = links.participations.filter((p) => p.editionId === e.id && p.status !== 'withdrawn');

  switch (rule.kind) {
    case 'site': {
      if (!e.website) return null;
      const want = normalizeUrl(rule.value);
      const byPage = want && want.includes('/') ? normalizeUrl(e.website) === want : hostOf(e.website) === hostOf(rule.value);
      return byPage ? { field: 'Официальный сайт', quote: e.website, strength: 'structured' } : null;
    }
    case 'person': {
      if (!rule.personContext) return null;
      for (const p of roles) {
        const person = links.people.find((x) => x.id === p.personId);
        if (!person || !hit(person.name)) continue;
        const ctx = rule.personContext;
        const ctxOk = findPhrase(person.organization ?? '', ctx) || findPhrase(e.topic ?? '', ctx) || e.tags.some((t) => findPhrase(t, ctx));
        if (!ctxOk) continue;
        return {
          field: ROLE_LABEL[p.role],
          quote: `${person.name}${person.organization ? `, ${person.organization}` : ''}`,
          strength: 'structured',
          evidenceId: p.evidenceIds[0],
        };
      }
      return null;
    }
    case 'company': {
      const org = hit(e.organizer);
      if (org) return { field: 'Организатор', quote: e.organizer!, strength: 'structured' };
      for (const p of roles) {
        const person = links.people.find((x) => x.id === p.personId);
        if (person && hit(person.organization)) {
          return { field: `${ROLE_LABEL[p.role]} от компании`, quote: `${person.name}, ${person.organization}`, strength: 'structured', evidenceId: p.evidenceIds[0] };
        }
      }
      return textMatch(e, hit);
    }
    case 'topic': {
      const tag = e.tags.find((t) => hit(t));
      if (tag) return { field: 'Тег', quote: tag, strength: 'structured' };
      if (hit(e.topic)) return { field: 'Тематика', quote: e.topic!, strength: 'structured' };
      return textMatch(e, hit);
    }
    case 'keyword':
      return textMatch(e, hit);
  }
}

function textMatch(e: Edition, hit: (t?: string) => string | undefined): MatchResult | null {
  for (const [field, text] of textFields(e)) {
    const p = hit(text);
    if (p && text) return { field, quote: quoteAround(text, p), strength: 'text' };
  }
  return null;
}

export interface RuleDraft {
  kind: RuleKind;
  value: string;
  aliases: string[];
  personContext?: string;
  scope: RuleScope;
}

export function validateRule(d: RuleDraft, existing: WatchRule[]): string[] {
  const errors: string[] = [];
  if (!d.value.trim()) errors.push('Укажите, за чем следить');
  if (d.kind === 'site' && d.value.trim() && !hostOf(d.value.trim())) errors.push('Укажите домен или адрес страницы, например example.ru');
  if (d.kind === 'person' && !d.personContext?.trim()) errors.push('Для правила по человеку укажите компанию или тему');
  if (d.scope.kind !== 'all' && !hostOf(d.scope.value ?? '')) errors.push('Укажите домен или страницу для области поиска');
  const sig = (r: RuleDraft) =>
    [r.kind, normalize(r.value), [...r.aliases.map(normalize)].sort().join(','), normalize(r.personContext ?? ''), r.scope.kind, r.scope.value ?? ''].join('|');
  if (existing.some((r) => r.isActive && sig(r) === sig(d))) errors.push('Такое правило уже включено');
  return errors;
}
