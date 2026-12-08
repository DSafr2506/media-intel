import { useEffect, useRef, useState } from 'react';
import { store, storageWarning, useStore } from '../application/store';
import { initialState } from '../application/state';
import * as C from '../application/commands';
import { allEditions, openConflicts, unreadCount } from '../application/selectors';
import { registryInfo } from '../data/registry';
import { dayDate, formatDate, LAST_DAY, weekday } from '../domain/time';
import { ConfirmButton, UiContext, type View } from './common';
import { Today } from './Today';
import { CatalogProvider, useCatalog } from '../application/catalog-api';
import { LocalEvents, SourceEventCard } from './LocalEvents';
import { TelegramPlan } from './TelegramPlan';
import { Events } from './Events';
import { EditionCard } from './EditionCard';
import { CollectionSettings } from './CollectionSettings';
import { CalendarTasks } from './CalendarTasks';
import { Inbox } from './Inbox';
import { Assistant, DigestView } from './Assistant';

const NAV: [View, string][] = [
  ['today', 'Сегодня'],
  ['events', 'Конференции'],
  ['local', 'Ивенты рядом'],
  ['calendar', 'Календарь конференций'],
  ['telegram', 'Telegram-план'],
  ['inbox', 'Уведомления'],
  ['summary', 'Итоги недели'],
  ['settings', 'Сбор и интеграции'],
];

export function App() {
  return <CatalogProvider><Workspace /></CatalogProvider>;
}

function Workspace() {
  const { entries: remoteEntries } = useCatalog();
  const { state: s, status } = useStore();
  const [view, setView] = useState<View>(() => { const hash = window.location.hash.slice(1); return NAV.some(([v]) => v === hash) ? hash as View : 'today'; });
  const [panel, setPanel] = useState<{ mode: 'card'; id: string } | { mode: 'assistant' } | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const inspectorRef = useRef<HTMLElement>(null);
  const mainRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const navigate = () => {
      const hash = window.location.hash.slice(1);
      if (NAV.some(([v]) => v === hash)) { setView(hash as View); setPanel(null); }
    };
    window.addEventListener('hashchange', navigate);
    return () => window.removeEventListener('hashchange', navigate);
  }, []);

  const open = (p: NonNullable<typeof panel>) => {
    opener.current = document.activeElement as HTMLElement;
    setPanel(p);
    requestAnimationFrame(() => inspectorRef.current?.querySelector<HTMLElement>('h2')?.focus());
  };
  const close = () => {
    setPanel(null);
    opener.current?.focus();
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && panel && close();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  useEffect(() => {
    if (!status.message) return;
    const t = setTimeout(() => store.clearMessage(), 5000);
    return () => clearTimeout(t);
  }, [status.message]);

  const selected = panel?.mode === 'card' ? allEditions(s).find((e) => e.id === panel.id) : undefined;
  const selectedRemote = panel?.mode === 'card' ? remoteEntries.find((e) => e.id === panel.id) : undefined;
  const unread = unreadCount(s);
  const conflictsN = openConflicts(s).length;

  const ui = {
    view,
    setView: (v: View) => {
      setView(v);
      if (v === 'local' || v === 'telegram') setPanel(null);
      window.history.replaceState(null, '', `#${v}`);
      mainRef.current?.focus();
    },
    openEdition: (id: string) => open({ mode: 'card', id }),
    openAssistant: () => open({ mode: 'assistant' }),
    selectedId: panel?.mode === 'card' ? panel.id : null,
  };

  return (
    <UiContext.Provider value={ui}>
      <div className="app">
        <div className="demo-strip">
          <strong>Локальный прототип · сценарная неделя — демо</strong>
          <span>
            {registryInfo.loaded ? `Реестр: снимок ${registryInfo.snapshotId?.slice(0, 8)}…, ${registryInfo.summary?.total} записей` : 'Снимок не загружен'} · Данные хранятся только в этом браузере
          </span>
        </div>
        <div className="topbar">
          <div className="brand">
            <h1 style={{ fontSize: '1.05rem' }}>AI Event Intelligence</h1>
            <p>Конференции · Ивенты · Telegram</p>
          </div>
          <ol className="week" aria-label="Неделя сценария">
            {Array.from({ length: LAST_DAY }, (_, i) => {
              const d = i + 1;
              const date = dayDate(d);
              const busy = s.calendar.some((c) => c.status === 'active' && c.kind === 'event' && c.start.startsWith(date));
              return (
                <li key={d} className={d < s.day ? 'past' : d === s.day ? 'current' : 'future'} aria-current={d === s.day ? 'date' : undefined}>
                  <div className="dname">{weekday(date)}</div>
                  <div className="dnum">{Number(date.slice(8))}</div>
                  {busy && <span className="event-dot" title="В плане есть мероприятие" aria-label="В плане есть мероприятие" />}
                </li>
              );
            })}
          </ol>
          <div className="day-controls">
            <span className="today-label">
              День {s.day} из {LAST_DAY} · {formatDate(dayDate(s.day))}
            </span>
            <button type="button" className="btn" onClick={() => open({ mode: 'assistant' })}>
              Помощник
            </button>
            <button type="button" className="btn primary" disabled={s.day >= LAST_DAY} onClick={() => store.dispatch(C.advanceDay)}>
              {s.day >= LAST_DAY ? 'Неделя завершена' : 'Следующий день'}
            </button>
            <ConfirmButton label="Сбросить демо" confirmLabel="Сбросить к первому дню" warning="Пометки, заметки и решения удалятся." onConfirm={() => { store.reset(initialState()); setPanel(null); setView('today'); }} />
          </div>
        </div>
        <div className={`body ${view === 'local' || view === 'telegram' ? 'service-wide' : ''}`}>
          <nav className="nav" aria-label="Разделы">
            {NAV.map(([v, label]) => (
              <button key={v} type="button" aria-current={view === v ? 'page' : undefined} onClick={() => ui.setView(v)}>
                <span>{label}</span>
                {v === 'inbox' && unread > 0 && <span className="count" aria-label={`непрочитанных ${unread}`}>{unread}</span>}
                {v === 'calendar' && conflictsN > 0 && <span className="count" aria-label={`конфликтов ${conflictsN}`}>{conflictsN}</span>}
              </button>
            ))}
            <div className="nav-profile">
              Один локальный профиль. Пометки и заметки видны только в этом браузере.
            </div>
          </nav>
          <main className="main" ref={mainRef} tabIndex={-1} aria-label="Содержимое раздела">
            <Banners />
            {view === 'today' && <Today s={s} />}
            {view === 'events' && <Events s={s} />}
            {view === 'local' && <LocalEvents />}
            {view === 'telegram' && <TelegramPlan />}
            {view === 'settings' && <CollectionSettings s={s} />}
            {view === 'calendar' && <CalendarTasks s={s} />}
            {view === 'inbox' && <Inbox s={s} />}
            {view === 'summary' && (
              <>
                <header>
                  <div>
                    <h1>Итоги недели</h1>
                    <p>Собраны из текущего состояния: решения, задачи, изменения, пометки. Текст заметок не включается</p>
                  </div>
                </header>
                <div className="panel" style={{ padding: '0 0.9rem' }}>
                  <DigestView s={s} />
                </div>
              </>
            )}
          </main>
          <aside
            ref={inspectorRef}
            className={`inspector ${panel ? '' : 'closed'}`}
            aria-label={panel?.mode === 'assistant' ? 'Помощник' : 'Карточка мероприятия'}
          >
            {panel && (
              <div className="inspector-head">
                {panel.mode === 'assistant' ? <h2 tabIndex={-1}>Помощник</h2> : <span />}
                <button type="button" className="btn close" onClick={close}>
                  Закрыть
                </button>
              </div>
            )}
            {panel?.mode === 'assistant' && <Assistant s={s} />}
            {panel?.mode === 'card' && (selected ? <EditionCard s={s} e={selected} /> : selectedRemote ? <SourceEventCard entry={selectedRemote} /> : <p className="inspector-empty">Мероприятие не найдено. Возможно, демо было сброшено.</p>)}
            {!panel && <p className="inspector-empty">Выберите мероприятие, чтобы увидеть источники, причины приоритета и действия.</p>}
          </aside>
        </div>
        {status.message && (
          <div className={`toast ${status.message.tone === 'error' ? 'error' : ''}`} role={status.message.tone === 'error' ? 'alert' : 'status'}>
            <span>{status.message.text}</span>
            <button type="button" className="btn" onClick={() => store.clearMessage()}>
              Скрыть
            </button>
          </div>
        )}
      </div>
    </UiContext.Provider>
  );
}

function Banners() {
  const { status } = useStore();
  const items = [];
  if (!registryInfo.loaded)
    items.push(
      <div key="reg" className="notice warn">
        Снимок не загружен ({registryInfo.reason}). Показаны только сценарные записи. Запустите «npm run import:registry».
      </div>,
    );
  if (storageWarning) items.push(<div key="ls" className="notice warn">{storageWarning}</div>);
  if (status.invalidSaved)
    items.push(
      <div key="inv" className="notice warn">
        <span>{status.invalidSaved}</span>
        <ConfirmButton label="Сбросить сохранение" confirmLabel="Да, удалить прежние данные" onConfirm={() => store.reset(initialState())} />
      </div>,
    );
  if (status.saveError)
    items.push(
      <div key="save" className="notice error" role="alert">
        <span>{status.saveError}</span>
        <span className="row">
          <button type="button" className="btn primary" onClick={() => store.retrySave()}>
            Повторить
          </button>
          <button type="button" className="btn" onClick={() => store.dismissSaveError()}>
            Отменить изменение
          </button>
        </span>
      </div>,
    );
  if (status.lockedByOtherTab)
    items.push(
      <div key="lock" className="notice error" role="alert">
        <span>Демо открыто и изменено в другой вкладке. Чтобы не потерять данные, изменения здесь заблокированы.</span>
        <button type="button" className="btn primary" onClick={() => window.location.reload()}>
          Перезагрузить
        </button>
      </div>,
    );
  return items.length ? <div className="banners">{items}</div> : null;
}
