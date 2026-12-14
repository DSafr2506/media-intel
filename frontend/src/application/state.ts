import type {
  AppNotification, CalendarItem, ChangeLogEntry, Deadline, Decision, Edition, Evidence, Fact,
  Note, Participation, Person, Profile, Source, Task, UserMark, WatchMatch, WatchRule,
} from '../domain/types';
import * as S from '../data/scenario';
import { registryInfo } from '../data/registry';

export const SCHEMA_VERSION = 1;

export interface DemoState {
  schemaVersion: number;
  snapshotId: string | null;
  day: number;
  appliedInputs: string[];
  profile: Profile;
  people: Person[];
  /** Сценарные и ручные выпуски. Записи реестра неизменны и живут в registry.json. */
  editions: Edition[];
  participations: Participation[];
  sources: Source[];
  evidence: Evidence[];
  facts: Fact[];
  deadlines: Deadline[];
  tasks: Task[];
  calendar: CalendarItem[];
  decisions: Decision[];
  changes: ChangeLogEntry[];
  notifications: AppNotification[];
  marks: UserMark[];
  notes: Note[];
  rules: WatchRule[];
  matches: WatchMatch[];
  ackConflicts: string[];
  assistantDown: boolean;
  seq: number;
}

export function initialState(): DemoState {
  return {
    schemaVersion: SCHEMA_VERSION,
    snapshotId: registryInfo.snapshotId,
    day: 1,
    appliedInputs: ['in-1-start'],
    profile: { userId: S.USER_ID, name: 'Софро', interests: [], goals: [] },
    people: structuredClone(S.initialPeople),
    editions: [structuredClone(S.editionB)],
    participations: structuredClone(S.initialParticipations),
    sources: structuredClone(S.initialSources),
    evidence: structuredClone(S.initialEvidence),
    facts: structuredClone(S.initialFacts),
    deadlines: [],
    tasks: [],
    calendar: structuredClone(S.initialCalendar),
    decisions: [],
    changes: [],
    notifications: [],
    marks: [],
    notes: [],
    rules: [],
    matches: [],
    ackConflicts: [],
    assistantDown: false,
    seq: 1,
  };
}

const ARRAY_KEYS: (keyof DemoState)[] = [
  'appliedInputs', 'people', 'editions', 'participations', 'sources', 'evidence', 'facts', 'deadlines', 'tasks',
  'calendar', 'decisions', 'changes', 'notifications', 'marks', 'notes', 'rules', 'matches', 'ackConflicts',
];

/** Проверка сохранённого состояния. Возвращает причину отказа или null. */
export function validateState(x: unknown): string | null {
  if (!x || typeof x !== 'object') return 'сохранённое состояние повреждено';
  const s = x as DemoState;
  if (s.schemaVersion !== SCHEMA_VERSION) return 'сохранено другой версией демо';
  // В этих двух снимках проверено совпадение всех 186 пар ID и названия.
  const sameEditions = s.snapshotId === '3EB57A2D11951DB904517EF6FB619D848AC560449EB5E453A3B8F2EBF15442FD'
    && registryInfo.snapshotId === '9D23C5DEA300C02CFC7048F535614C959614FD7900E60B83AC64564207AF381F';
  if (!sameEditions && s.snapshotId !== registryInfo.snapshotId) return 'сохранено для другого снимка реестра';
  if (typeof s.day !== 'number' || s.day < 1 || s.day > 7) return 'неверный день сценария';
  if (ARRAY_KEYS.some((k) => !Array.isArray(s[k]))) return 'не хватает данных в сохранённом состоянии';
  return null;
}
