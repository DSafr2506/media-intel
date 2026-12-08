// Хранилище: одна версия состояния в localStorage. Команда → валидное новое состояние → запись → публикация.
import { useSyncExternalStore } from 'react';
import { initialState, validateState, type DemoState } from './state';
import type { Result } from './commands';

export const STORAGE_KEY = 'aei-demo:v1';

export interface StoreStatus {
  /** Сообщение последней команды для живой области */
  message?: { text: string; tone: 'info' | 'error' };
  /** Ошибка записи: состояние не изменено, можно повторить */
  saveError?: string;
  /** Сохранённое состояние не подошло; работаем со стартом, исходная строка не тронута до сброса */
  invalidSaved?: string;
  /** Другая вкладка изменила данные — изменения заблокированы */
  lockedByOtherTab: boolean;
}

interface Snapshot {
  state: DemoState;
  status: StoreStatus;
}

type Storage = Pick<globalThis.Storage, 'getItem' | 'setItem'>;

export function createStore(storage: Storage | null) {
  let snap: Snapshot = load();
  let pending: (() => Result) | null = null;
  const listeners = new Set<() => void>();

  function load(): Snapshot {
    const status: StoreStatus = { lockedByOtherTab: false };
    try {
      const raw = storage?.getItem(STORAGE_KEY);
      if (!raw) return { state: initialState(), status };
      const parsed = JSON.parse(raw);
      const reason = validateState(parsed);
      if (reason) return { state: initialState(), status: { ...status, invalidSaved: `Сохранённое демо не открыто: ${reason}. Показан первый день. Изменения не сохраняются, пока вы не сбросите прежние данные` } };
      // Удалённые отслеживания не восстанавливаем из старого сохранения.
      const state = parsed as DemoState;
      return { state: { ...state, rules: [], matches: [], notifications: state.notifications.filter((n) => n.kind !== 'rule') }, status };
    } catch {
      return { state: initialState(), status: { ...status, invalidSaved: 'Сохранённое демо повреждено. Показан первый день. Изменения не сохраняются, пока вы не сбросите прежние данные' } };
    }
  }

  function publish(next: Snapshot) {
    snap = next;
    listeners.forEach((l) => l());
  }

  function persist(state: DemoState) {
    if (snap.status.invalidSaved) return; // не перезаписываем исходную строку до подтверждённого сброса
    storage?.setItem(STORAGE_KEY, JSON.stringify(state));
  }

  function dispatch(command: (s: DemoState) => Result): Result {
    if (snap.status.lockedByOtherTab) {
      const r = { state: snap.state, error: 'Демо изменено в другой вкладке. Перезагрузите страницу, чтобы продолжить' };
      publish({ ...snap, status: { ...snap.status, message: { text: r.error, tone: 'error' } } });
      return r;
    }
    const r = command(snap.state);
    if (r.error) {
      publish({ ...snap, status: { ...snap.status, message: { text: r.error, tone: 'error' } } });
      return r;
    }
    if (r.state === snap.state) {
      if (r.info) publish({ ...snap, status: { ...snap.status, message: { text: r.info, tone: 'info' } } });
      return r;
    }
    try {
      persist(r.state);
    } catch {
      pending = () => command(snap.state);
      publish({ ...snap, status: { ...snap.status, saveError: 'Не удалось сохранить изменение. Данные остались прежними', message: undefined } });
      return { state: snap.state, error: 'save' };
    }
    pending = null;
    publish({ state: r.state, status: { ...snap.status, saveError: undefined, message: r.info ? { text: r.info, tone: 'info' } : undefined } });
    return r;
  }

  return {
    get: () => snap,
    subscribe(l: () => void) {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    dispatch,
    retrySave() {
      if (pending) dispatch(pending);
    },
    dismissSaveError() {
      pending = null;
      publish({ ...snap, status: { ...snap.status, saveError: undefined } });
    },
    clearMessage() {
      if (snap.status.message) publish({ ...snap, status: { ...snap.status, message: undefined } });
    },
    /** Подтверждённый сброс: очищает только ключ этого демо. */
    reset(fresh: DemoState) {
      try {
        storage?.setItem(STORAGE_KEY, JSON.stringify(fresh));
      } catch {
        publish({ ...snap, status: { ...snap.status, saveError: 'Не удалось сбросить демо. Попробуйте ещё раз' } });
        return;
      }
      publish({ state: fresh, status: { lockedByOtherTab: false, message: { text: 'Демо сброшено к первому дню', tone: 'info' } } });
    },
    lock() {
      publish({ ...snap, status: { ...snap.status, lockedByOtherTab: true } });
    },
  };
}

export type Store = ReturnType<typeof createStore>;

/** Хранилище браузера, если оно действительно пишет. Иначе — работа без сохранения. */
function browserStorage(): Storage | null {
  try {
    if (typeof window === 'undefined') return null;
    const ls = window.localStorage;
    ls.setItem(`${STORAGE_KEY}:probe`, '1');
    ls.removeItem(`${STORAGE_KEY}:probe`);
    return ls;
  } catch {
    return null;
  }
}

const storageAvailable = typeof window === 'undefined' || browserStorage() !== null;
export const storageWarning = storageAvailable ? null : 'Браузер не даёт сохранять данные в этом окне. Демо работает, но после перезагрузки начнётся с первого дня';

export const store = createStore(browserStorage());

if (typeof window !== 'undefined') {
  window.addEventListener('storage', (e) => {
    if (e.key === STORAGE_KEY) store.lock();
  });
}

export function useStore(): Snapshot {
  return useSyncExternalStore(store.subscribe, store.get);
}
