import { useState } from 'react';
import type { DemoState } from '../application/state';
import { conflicts, openConflicts, today } from '../application/selectors';
import { attendanceLabel, catalogEvents, monthDays, moveMonth, onDate, undatedEvents } from '../application/calendar';
import * as C from '../application/commands';
import { formatDate, formatShort, hhmm } from '../domain/time';
import { ConfirmButton, Panel, run, useUi } from './common';
import { EditionRow } from './EditionRow';
import { useCatalog } from '../application/catalog-api';
import { type CatalogEvent } from '../application/calendar';
import { verificationOf } from '../domain/local-events';

export function CalendarTasks({ s }: { s: DemoState }) {
  const { openEdition, setView } = useUi();
  const [month, setMonth] = useState(today(s).slice(0, 7));
  const [selectedDate, setSelectedDate] = useState(today(s));
  const [mode, setMode] = useState<'month' | 'undated' | 'tasks'>('month');
  const { entries: remote } = useCatalog();
  const legacy = catalogEvents(s);
  const legacyIds = new Set(legacy.map((e) => e.editionId));
  const asLocal = (iso: string) => new Date(iso).toLocaleString('sv-SE', { timeZone: 'Europe/Moscow', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).replace(' ', 'T');
  const live: CatalogEvent[] = remote.filter((e) => e.service === 'conference' && !e.isDemo && !legacyIds.has(e.id) && verificationOf(e).status === 'verified').map((e) => ({
    id: `catalog-${e.id}`, editionId: e.id, title: e.title, start: asLocal(e.start!), end: asLocal(e.end!), allDay: !!e.allDay, kind: 'event', status: 'active', certainty: 'Проверено по первоисточнику', disputed: false,
    edition: { id: e.id, origin: 'manual', title: e.title, year: Number(e.start!.slice(0, 4)), dateRaw: e.start!, city: e.cityLabel || e.city, tags: e.topics, eventStatus: 'active' },
  }));
  const events = [...legacy, ...live].sort((a, b) => a.start.localeCompare(b.start));
  const undated = undatedEvents(s);
  const open = openConflicts(s);
  const allConflicts = conflicts(s);
  const conflictIds = new Set(allConflicts.flatMap((c) => [c.a.editionId, c.b.editionId]).filter(Boolean));
  const days = monthDays(month);
  const monthLabel = new Date(`${month}-01T00:00:00Z`).toLocaleDateString('ru-RU', { month: 'long', year: 'numeric', timeZone: 'UTC' });
  const selectedEvents = events.filter((e) => onDate(e, selectedDate));
  const meetings = s.calendar.filter((i) => i.status === 'active' && i.kind === 'meeting' && onDate(i, selectedDate));
  const monthCount = events.filter((e) => e.start < `${moveMonth(month, 1)}-01T00:00` && e.end > `${month}-01T00:00`).length;

  function navigate(delta: number) {
    const next = moveMonth(month, delta);
    setMonth(next);
    setSelectedDate(`${next}-01`);
  }

  return (
    <>
      <header><div><h1>Календарь</h1><p>Все мероприятия с точной датой появляются здесь автоматически. Участие отмечается отдельно.</p></div></header>
      <div className="notice info" style={{ marginBottom: '1rem' }}>
        <span><strong>Календарь компьютера пока не подключён.</strong> Здесь показан каталог приложения; личная встреча — пример для демо.</span>
        <button type="button" className="btn" onClick={() => setView('settings')}>Сбор и интеграции</button>
      </div>
      <div className="row" role="group" aria-label="Вид календаря" style={{ marginBottom: '1rem' }}>
        <button type="button" className="btn" aria-pressed={mode === 'month'} onClick={() => setMode('month')}>Месяц</button>
        <button type="button" className="btn" aria-pressed={mode === 'undated'} onClick={() => setMode('undated')}>Дата уточняется · {undated.length}</button>
        <button type="button" className="btn" aria-pressed={mode === 'tasks'} onClick={() => setMode('tasks')}>Задачи</button>
      </div>
      {open.length > 0 && <div className="banners">{open.map((c) => (
        <div key={c.id} className="notice error" role="alert">
          <span><strong>Пересечение участия.</strong> «{c.a.title}» {hhmm(c.a.start)}–{hhmm(c.a.end)} и «{c.b.title}» {hhmm(c.b.start)}–{hhmm(c.b.end)}, {formatDate(c.a.start.slice(0, 10))}. Встреча из демо, не из календаря компьютера.</span>
          <div className="row">
            <ConfirmButton label="Оставить с конфликтом" confirmLabel="Да, оставить" onConfirm={() => run((st) => C.resolveConflict(st, c.id, 'keep'))} />
            <ConfirmButton label="Перенести демо-встречу на 16:00" confirmLabel="Да, перенести" onConfirm={() => run((st) => C.resolveConflict(st, c.id, 'moveMeeting'))} />
            <ConfirmButton label="Отказаться от участия" confirmLabel="Да, отказаться" onConfirm={() => run((st) => C.resolveConflict(st, c.id, 'unplan'))} />
          </div>
        </div>
      ))}</div>}
      {mode === 'month' && <>
        <div className="calendar-toolbar">
          <div className="row">
            <button type="button" className="btn" aria-label="Предыдущий месяц" onClick={() => navigate(-1)}>Назад</button>
            <h2 aria-live="polite">{monthLabel}</h2>
            <button type="button" className="btn" aria-label="Следующий месяц" onClick={() => navigate(1)}>Вперёд</button>
          </div>
          <button type="button" className="btn" onClick={() => { setMonth(today(s).slice(0, 7)); setSelectedDate(today(s)); }}>Неделя демо</button>
        </div>
        <p className="small muted" style={{ marginBottom: '0.5rem' }}>{monthCount} мероприятий в месяце · время — московское · «Весь день» означает, что время не указано</p>
        <div className="calendar-weekdays" aria-hidden="true">{['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map((d) => <span key={d}>{d}</span>)}</div>
        <div className="calendar-grid" role="group" aria-label="Календарь месяца">
          {days.map((date) => {
            const list = events.filter((e) => onDate(e, date));
            return <button key={date} type="button" className={`calendar-cell ${date.startsWith(month) ? '' : 'outside'}`} aria-pressed={date === selectedDate} aria-label={`${formatDate(date)}, мероприятий: ${list.length}`} onClick={() => { setSelectedDate(date); if (!date.startsWith(month)) setMonth(date.slice(0, 7)); }}>
              <span className={date === today(s) ? 'calendar-today' : ''}>{Number(date.slice(8))}</span>
              {list.slice(0, 2).map((e) => <span key={e.id} className={`calendar-preview ${e.disputed ? 'disputed' : ''}`}>{e.title}</span>)}
              {list.length > 2 && <span className="small">Ещё {list.length - 2}</span>}
            </button>;
          })}
        </div>
        <div style={{ marginTop: '1rem' }}>
          <Panel title={formatDate(selectedDate)} note="Открывайте карточки для проверки источников, пометок и решения об участии">
            {!selectedEvents.length && !meetings.length && <div className="empty">На этот день мероприятий нет.</div>}
            {meetings.map((m) => <div key={m.id} className="notice"><span>{hhmm(m.start)}–{hhmm(m.end)} · {m.title}</span><span className="tag scenario">Демо-встреча</span></div>)}
            <ul className="list">{selectedEvents.map((e) => <li key={e.id}>
              <button type="button" className="item" onClick={() => openEdition(e.editionId!)}>
                <span className="item-title">{e.title}</span>
                <span className="item-meta">{e.allDay ? 'Весь день · время не указано' : `${hhmm(e.start)}–${hhmm(e.end)}`} · {e.edition.city ?? 'Место уточняется'}
                  <span className="tag">{attendanceLabel(s, e.edition)}</span>
                  <span className={`tag ${e.disputed ? 'bad' : 'warn'}`}>{e.certainty}</span>
                  {conflictIds.has(e.editionId) && <span className="tag bad">Пересечение участия</span>}
                </span>
                {e.disputed && <span className="small">Последнее подтверждённое время. Альтернативное утверждение — в карточке.</span>}
              </button>
            </li>)}</ul>
          </Panel>
        </div>
      </>}
      {mode === 'undated' && <Panel title="Дата уточняется" note="Эти мероприятия сохраняются в каталоге. Когда источник укажет точную дату, они появятся в календаре.">
        {undated.length ? <ul className="list">{undated.map((e) => <li key={e.id}><EditionRow s={s} e={e} show="none" /></li>)}</ul> : <div className="empty">У всех мероприятий известна дата.</div>}
      </Panel>}
      {mode === 'tasks' && <Tasks s={s} t={today(s)} />}
    </>
  );
}

function Tasks({ s, t }: { s: DemoState; t: string }) {
  const { openEdition } = useUi();
  const [title, setTitle] = useState('');
  const [due, setDue] = useState('');
  const [err, setErr] = useState('');
  const overdue = s.tasks.filter((x) => x.status === 'open' && x.dueDate && x.dueDate < t);
  const open = s.tasks.filter((x) => x.status === 'open' && !overdue.includes(x));
  const done = s.tasks.filter((x) => x.status === 'done');
  const groups: [string, typeof s.tasks][] = [
    ['Просроченные', overdue],
    ['Открытые', open],
    ['Закрытые', done],
  ];
  return (
    <Panel title="Задачи">
      <form
        className="row"
        style={{ alignItems: 'end', marginBottom: '0.75rem' }}
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          if (!title.trim()) {
            setErr('Укажите название задачи');
            return;
          }
          const r = run((st) => C.createTask(st, { id: `task-m-${st.seq}-${st.tasks.length}`, title: title.trim(), dueDate: due || undefined, origin: 'manual' }));
          if (!r.error) {
            setTitle('');
            setDue('');
            setErr('');
          }
        }}
      >
        <label style={{ flex: '1 1 12rem' }}>
          Новая задача
          <input type="text" value={title} aria-invalid={!!err || undefined} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label>
          Срок
          <input type="date" value={due} onChange={(e) => setDue(e.target.value)} />
        </label>
        <button type="submit" className="btn primary">
          Создать
        </button>
        {err && <span className="field-error" role="alert">{err}</span>}
      </form>
      {s.tasks.length === 0 && <div className="empty">Задач пока нет. Помощник или карточка предложат задачу, когда появится срок.</div>}
      {groups.map(([label, list]) =>
        list.length ? (
          <div key={label} style={{ marginBottom: '0.5rem' }}>
            <h4>{label}</h4>
            <ul className="list">
              {list.map((x) => (
                <li key={x.id} className="row" style={{ justifyContent: 'space-between', padding: '0.4rem 0' }}>
                  <span>
                    {x.editionId ? (
                      <button type="button" className="btn quiet" style={{ padding: 0 }} onClick={() => openEdition(x.editionId!)}>
                        {x.title}
                      </button>
                    ) : (
                      x.title
                    )}
                    <span className="small muted">
                      {' '}
                      {x.dueDate ? `· до ${formatShort(x.dueDate)}` : '· без срока'} · {x.origin === 'manual' ? 'создана вручную' : x.origin === 'assistant' ? 'от помощника' : 'из карточки'}, день {x.createdDay}
                      {x.doneDay ? ` · закрыта в день ${x.doneDay}` : ''}
                    </span>
                  </span>
                  {x.status === 'open' && (
                    <button type="button" className="btn" onClick={() => run((st) => C.completeTask(st, x.id))}>
                      Завершить
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ) : null,
      )}
    </Panel>
  );
}
