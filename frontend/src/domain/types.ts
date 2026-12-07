// Доменные типы демо AI Event Intelligence.
// Даты — 'YYYY-MM-DD', время — 'YYYY-MM-DDTHH:mm' в Europe/Moscow (без учёта пояса машины).

export type Origin = 'registry' | 'scenario' | 'manual';

export interface SourceRef {
  sheet: string;
  row: number;
}

export interface DateRange {
  /** Начало, включительно: 'YYYY-MM-DDTHH:mm' */
  start: string;
  /** Конец, не включительно: 'YYYY-MM-DDTHH:mm' */
  end: string;
  allDay: boolean;
}

export interface Edition {
  id: string;
  origin: Origin;
  title: string;
  year: number;
  quarter?: string;
  month?: string;
  dateRaw: string;
  geography?: string;
  country?: string;
  city?: string;
  topic?: string;
  description?: string;
  website?: string;
  priceRaw?: string;
  reliabilityLabel?: string;
  stage?: string;
  comment?: string;
  auditRaw?: string;
  sourceRef?: SourceRef;
  tags: string[];
  organizer?: string;
  /** Интервал из простой даты реестра или ручного ввода. Для сценария считается из фактов. */
  range?: DateRange;
  eventStatus: 'active' | 'cancelled';
  arrivedDay?: number;
}

export type ParticipationStatus = 'confirmed' | 'announced' | 'unverified' | 'withdrawn';

export interface Person {
  id: string;
  name: string;
  organization?: string;
  weight: number;
}

export interface Participation {
  editionId: string;
  personId: string;
  role: 'speaker' | 'organizer' | 'host';
  status: ParticipationStatus;
  evidenceIds: string[];
}

export interface Source {
  id: string;
  label: string;
  url?: string;
  kind: 'registry' | 'scenario';
  health: 'ok' | 'down';
}

export interface Evidence {
  id: string;
  sourceId: string;
  quote: string;
  sheet?: string;
  row?: number;
  column?: string;
  observedDay?: number;
}

export type FactField = 'date' | 'time' | 'city' | 'organizer' | 'format';

export interface Fact {
  id: string;
  editionId: string;
  field: FactField;
  value: string;
  status: 'confirmed' | 'disputed';
  evidenceIds: string[];
  /** Альтернативное утверждение при споре. Рабочее значение не заменяет. */
  alt?: { value: string; evidenceIds: string[] };
}

export interface Deadline {
  id: string;
  editionId: string;
  kind: 'registration' | 'cfp';
  dueDate: string;
  evidenceIds: string[];
}

export interface Task {
  id: string;
  editionId?: string;
  deadlineId?: string;
  title: string;
  dueDate?: string;
  status: 'open' | 'done';
  createdDay: number;
  doneDay?: number;
  origin: 'assistant' | 'card' | 'manual';
}

export interface CalendarItem {
  id: string;
  editionId?: string;
  title: string;
  start: string;
  end: string;
  kind: 'event' | 'meeting';
  status: 'active' | 'removed';
}

export type DecisionAction = 'considering' | 'planning' | 'skipping';

export interface Decision {
  editionId: string;
  action: DecisionAction;
  day: number;
  history: { action: DecisionAction; day: number }[];
}

export interface ChangeLogEntry {
  id: string;
  editionId?: string;
  field: string;
  old: string;
  new: string;
  day: number;
  evidenceIds: string[];
  origin: Origin;
}

export type NotificationKind = 'rule' | 'change' | 'dispute' | 'deadline' | 'source' | 'system';

export interface AppNotification {
  id: string;
  kind: NotificationKind;
  editionId?: string;
  ruleId?: string;
  day: number;
  text: string;
  severity: 'info' | 'warning' | 'critical';
  read: boolean;
}

export type MarkLevel = 'critical' | 'important' | 'interesting';

export interface UserMark {
  editionId: string;
  userId: string;
  level?: MarkLevel;
  isPinned: boolean;
  updatedAt: number;
}

export interface Note {
  id: string;
  editionId: string;
  authorId: string;
  body: string;
  visibility: 'private' | 'team';
  createdAt: number;
  updatedAt: number;
}

export type RuleKind = 'company' | 'person' | 'keyword' | 'topic' | 'site';
export type RuleRoute = 'inbox' | 'digest' | 'matchOnly';

export interface RuleScope {
  kind: 'all' | 'domain' | 'page';
  value?: string;
}

export interface WatchRule {
  id: string;
  ownerId: string;
  kind: RuleKind;
  value: string;
  aliases: string[];
  personContext?: string;
  scope: RuleScope;
  autoImportant: boolean;
  route: RuleRoute;
  isActive: boolean;
  createdDay: number;
}

export interface WatchMatch {
  ruleId: string;
  editionId: string;
  field: string;
  quote: string;
  evidenceId?: string;
  strength: 'structured' | 'text';
  matchedDay: number;
  /** true — найдено при сохранении правила в уже имеющихся данных, без уведомления */
  historical: boolean;
}

export interface Profile {
  userId: string;
  name: string;
  interests: string[];
  goals: string[];
}
