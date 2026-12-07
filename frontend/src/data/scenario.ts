// Сценарные (вымышленные) данные недели 10–16 мая 2027. Не относятся к реальным конференциям реестра.
import type { CalendarItem, Deadline, Edition, Evidence, Fact, Participation, Person, Source } from '../domain/types';

export const USER_ID = 'u-sofro';

export const INTEREST_OPTIONS = [
  { value: 'ai', label: 'ИИ' },
  { value: 'media', label: 'Медиа' },
  { value: 'fintech', label: 'Финтех' },
  { value: 'marketing', label: 'Маркетинг' },
];

export const GOAL_OPTIONS = [
  { value: 'partnership', label: 'Партнёрства' },
  { value: 'speaking', label: 'Выступления' },
  { value: 'hiring', label: 'Найм' },
];

export const initialPeople: Person[] = [
  { id: 'p-irina', name: 'Ирина Демо', organization: 'АО Демо Лаб', weight: 50 },
  { id: 'p-maxim', name: 'Максим Демо', organization: 'Demo Lab', weight: 50 },
];

export const initialSources: Source[] = [
  { id: 'src-b', label: 'Страница практикума · демо', url: 'https://practicum.demo-lab.example/2027', kind: 'scenario', health: 'ok' },
];

/** Выпуск B доступен с первого дня. */
export const editionB: Edition = {
  id: 'scn-B',
  origin: 'scenario',
  title: 'Практикум по прикладному ИИ · демо',
  year: 2027,
  dateRaw: '27 мая 2027, 10:00–17:00',
  city: 'Москва',
  geography: 'РФ',
  topic: 'Прикладной ИИ',
  description: 'Однодневный практикум для команд, которые внедряют ИИ в продукты.',
  website: 'https://practicum.demo-lab.example/2027',
  tags: ['ai'],
  organizer: 'Demo Lab',
  eventStatus: 'active',
  arrivedDay: 1,
};

export const initialEvidence: Evidence[] = [
  { id: 'ev-b-org', sourceId: 'src-b', quote: 'Практикум проводит Demo Lab', observedDay: 1 },
  { id: 'ev-b-host', sourceId: 'src-b', quote: 'Ведущий практикума — Максим Демо', observedDay: 1 },
  { id: 'ev-b-date', sourceId: 'src-b', quote: '27 мая 2027 года, с 10:00 до 17:00', observedDay: 1 },
];

export const initialFacts: Fact[] = [
  { id: 'f-b-date', editionId: 'scn-B', field: 'date', value: '2027-05-27', status: 'confirmed', evidenceIds: ['ev-b-date'] },
  { id: 'f-b-time', editionId: 'scn-B', field: 'time', value: '10:00–17:00', status: 'confirmed', evidenceIds: ['ev-b-date'] },
  { id: 'f-b-org', editionId: 'scn-B', field: 'organizer', value: 'Demo Lab', status: 'confirmed', evidenceIds: ['ev-b-org'] },
  { id: 'f-b-city', editionId: 'scn-B', field: 'city', value: 'Москва', status: 'confirmed', evidenceIds: ['ev-b-date'] },
];

export const initialParticipations: Participation[] = [
  { editionId: 'scn-B', personId: 'p-maxim', role: 'host', status: 'confirmed', evidenceIds: ['ev-b-host'] },
];

export const initialCalendar: CalendarItem[] = [
  { id: 'cal-meeting', title: 'Встреча с партнёром', start: '2027-05-13T14:30', end: '2027-05-13T15:30', kind: 'meeting', status: 'active' },
];

export const MEETING_ALT = { start: '2027-05-13T16:00', end: '2027-05-13T17:00' };

// ── Вторник: приходит выпуск A ─────────────────────────────────────────────

export const editionA: Edition = {
  id: 'scn-A',
  origin: 'scenario',
  title: 'Форум прикладного ИИ · демо',
  year: 2027,
  dateRaw: '13 мая 2027',
  city: 'Москва',
  geography: 'РФ',
  topic: 'Прикладной ИИ',
  description: 'Форум о внедрении ИИ в продукты. Программа будет опубликована позже.',
  website: 'https://forum.demo-lab.example/2027',
  tags: ['ai'],
  organizer: 'АО Демо Лаб',
  eventStatus: 'active',
  arrivedDay: 2,
};

export const sourceA1: Source = { id: 'src-a1', label: 'Сайт форума · демо', url: 'https://forum.demo-lab.example/2027', kind: 'scenario', health: 'ok' };
export const sourceA2: Source = { id: 'src-a2', label: 'Партнёрская рассылка · демо', kind: 'scenario', health: 'ok' };

export const evidenceA: Evidence[] = [
  { id: 'ev-a-org', sourceId: 'src-a1', quote: 'Организатор — АО «Демо Лаб»', observedDay: 2 },
  { id: 'ev-a-speaker', sourceId: 'src-a1', quote: 'Спикер: Ирина Демо (АО «Демо Лаб»)', observedDay: 2 },
  { id: 'ev-a-time-v1', sourceId: 'src-a1', quote: 'Форум пройдёт 13 мая 2027 года с 10:00 до 11:00', observedDay: 2 },
  { id: 'ev-a-reg', sourceId: 'src-a1', quote: 'Регистрация открыта до 13 мая включительно', observedDay: 2 },
];

export const factsA: Fact[] = [
  { id: 'f-a-date', editionId: 'scn-A', field: 'date', value: '2027-05-13', status: 'confirmed', evidenceIds: ['ev-a-time-v1'] },
  { id: 'f-a-time', editionId: 'scn-A', field: 'time', value: '10:00–11:00', status: 'confirmed', evidenceIds: ['ev-a-time-v1'] },
  { id: 'f-a-org', editionId: 'scn-A', field: 'organizer', value: 'АО Демо Лаб', status: 'confirmed', evidenceIds: ['ev-a-org'] },
  { id: 'f-a-city', editionId: 'scn-A', field: 'city', value: 'Москва', status: 'confirmed', evidenceIds: ['ev-a-time-v1'] },
];

export const participationA: Participation = { editionId: 'scn-A', personId: 'p-irina', role: 'speaker', status: 'confirmed', evidenceIds: ['ev-a-speaker'] };

export const deadlineA: Deadline = { id: 'dl-a-reg', editionId: 'scn-A', kind: 'registration', dueDate: '2027-05-13', evidenceIds: ['ev-a-reg'] };

// ── Четверг: новое свидетельство первого источника ───────────────────────────
export const evidenceA1v2: Evidence = { id: 'ev-a-time-v2', sourceId: 'src-a1', quote: 'Обновлено: форум начнётся в 14:00 и завершится в 15:00', observedDay: 4 };
export const TIME_V2 = '14:00–15:00';

// ── Пятница: второй источник спорит ──────────────────────────────────────────
export const evidenceA2: Evidence = { id: 'ev-a-time-alt', sourceId: 'src-a2', quote: 'Форум прикладного ИИ — 13 мая, 17:00–18:00', observedDay: 5 };
export const TIME_ALT = '17:00–18:00';
