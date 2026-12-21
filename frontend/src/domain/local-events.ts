import fixtures from '../data/local-events.json';

export const CITY_LABELS = { moscow: 'Москва', spb: 'Санкт-Петербург', online: 'Онлайн' } as const;
export type City = keyof typeof CITY_LABELS;
export type Service = 'conference' | 'local';
export const EVENT_TYPES: Record<string, string> = {
  conference: 'Конференция', summit: 'Саммит', forum: 'Форум', meetup: 'Митап', workshop: 'Воркшоп',
  lecture: 'Лекция', demo_day: 'Демодень', networking: 'Нетворкинг', webinar: 'Вебинар', hackathon: 'Хакатон',
};
export const TOPICS = [
  ['ai', 'ИИ / ML / DS'], ['recsys', 'Рекомендательные системы'], ['it', 'IT'], ['startups', 'Стартапы'],
  ['marketing', 'Маркетинг и PR'], ['media', 'Медиа'], ['business', 'Бизнес'], ['science', 'Наука'],
] as const;

interface CheckedPage {
  url: string;
  observedAt: string;
  approved: boolean;
  values: Record<string, string[]>;
}

export interface Resolution {
  state: 'review' | 'resolved';
  message: string;
  checkedAt: string;
  reasons: string[];
  secondaryReasons?: string[];
  differences?: string[];
  primary?: CheckedPage;
  secondary?: CheckedPage;
}

export interface LocalEntry {
  resolution?: Resolution | null;
  id: string;
  service: Service;
  title: string;
  eventType: string;
  city: City | 'other' | 'unknown';
  cityLabel?: string;
  address: string;
  venue: string;
  topics: string[];
  start: string | null;
  end: string | null;
  allDay?: boolean;
  sourceUrl: string;
  registrationUrl: string;
  sourceOfficial: boolean;
  checkedAt: string | null;
  evidence: Record<string, string>;
  status: 'active' | 'cancelled' | 'disputed' | 'pending';
  price: string;
  description?: string;
  registrationDeadline?: string;
  isDemo: boolean;
  extraction?: {
    status: string;
    error?: string;
    facts: { field: string; value: string; quote: string; method: string; page?: number; path?: string }[];
    rejected: number;
    attempts: { model?: string; cached: boolean }[];
  } | null;
  announcement?: {
    status: string; reason: string; url?: string; checkedAt: string;
    reviewDomains?: string[]; search?: string;
    budget?: number; attempted?: number; depthLimit?: number;
    document?: { kind: string; observedAt: string; changed?: boolean; renderedId?: string };
    lastDocument?: { observedAt: string };
  } | null;
  editionId?: string;
  seriesId?: string;
  registryDate?: string | null;
  verificationStatus?: string;
  verificationIssues?: string[];
  organizer?: string;
  country?: string;
  eventZone?: string;
  attendanceMode?: 'offline' | 'online' | 'hybrid' | '';
  verificationReason?: string;
}

export const DEMO_AS_OF = '2027-05-10T09:00:00+03:00';
export const DEMO_ENTRIES = fixtures as LocalEntry[];

export function verificationOf(e: LocalEntry, now = new Date()): { status: string; reason: string } {
  if (e.status === 'cancelled') return { status: 'cancelled', reason: 'Отменено' };
  if (e.status === 'disputed') return { status: 'disputed', reason: 'Источники расходятся' };
  if (e.status !== 'active') return { status: 'pending', reason: 'Требуется проверка' };
  if (!e.sourceOfficial || !e.sourceUrl.startsWith('https://')) return { status: 'pending', reason: 'Нет первоисточника' };
  if (!e.start || !e.end || !e.evidence.date || !Number.isFinite(Date.parse(e.start)) || !Number.isFinite(Date.parse(e.end)) || Date.parse(e.end) <= Date.parse(e.start)) return { status: 'pending', reason: 'Дата не подтверждена' };
  if (!(e.city in CITY_LABELS)) return { status: 'pending', reason: 'Город не определён' };
  if (e.city !== 'online' && (!e.address || !e.evidence.location)) return { status: 'pending', reason: 'Адрес не подтверждён' };
  if (e.city === 'online' && !e.registrationUrl.startsWith('https://')) return { status: 'pending', reason: 'Нет ссылки участия' };
  const checked = Date.parse(e.checkedAt ?? '');
  if (!Number.isFinite(checked) || checked > now.getTime() + 300_000) return { status: 'pending', reason: 'Проверка не выполнена' };
  if (now.getTime() - checked > 72 * 3600_000) return { status: 'stale', reason: 'Нужна перепроверка' };
  if (!e.evidence.status) return { status: 'pending', reason: 'Проведение не подтверждено' };
  return { status: 'verified', reason: e.isDemo ? 'Проверено в демо' : 'Проверено по первоисточнику' };
}

export function visibleEvents(entries: LocalEntry[], city: City | 'both', topic: string, review: boolean, now: Date) {
  return entries.filter((e) => e.service === 'local'
    && (city === 'both' ? e.city === 'moscow' || e.city === 'spb' : e.city === city)
    && (!topic || e.topics.includes(topic))
    && (review ? verificationOf(e, now).status !== 'verified' : verificationOf(e, now).status === 'verified'))
    .sort((a, b) => (a.start ? Date.parse(a.start) : Infinity) - (b.start ? Date.parse(b.start) : Infinity) || a.title.localeCompare(b.title));
}

export function eventTime(value: string | null, full = true, timeZone = 'Europe/Moscow') {
  if (!value) return 'Дата уточняется';
  return new Date(value).toLocaleString('ru-RU', { timeZone, ...(full ? { day: 'numeric', month: 'long' } as const : {}), hour: '2-digit', minute: '2-digit' });
}

export function cityLabel(e: LocalEntry): string {
  return e.city in CITY_LABELS ? CITY_LABELS[e.city as City] : e.cityLabel || 'Город уточняется';
}

export function entryWhen(e: LocalEntry): string {
  if (!e.start) return e.registryDate ? `По реестру · ${e.registryDate} · дата не подтверждена` : 'Дата уточняется';
  const timeZone = e.eventZone || 'Europe/Moscow';
  if (e.allDay) {
    const format = (value: number) => new Date(value).toLocaleDateString('ru-RU', { timeZone, day: 'numeric', month: 'long' });
    const first = format(Date.parse(e.start));
    const last = e.end ? format(Date.parse(e.end) - 1) : first;
    return first + (first === last ? '' : ' — ' + last) + ' · время не указано';
  }
  const day = (value: string) => new Date(value).toLocaleDateString('sv-SE', { timeZone });
  const until = e.end ? '–' + eventTime(e.end, day(e.start) !== day(e.end), timeZone) : '';
  return eventTime(e.start, true, timeZone) + until + ' ' + (timeZone === 'Europe/Moscow' ? 'МСК' : timeZone);
}
