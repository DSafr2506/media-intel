import { useState } from 'react';
import type { DemoState } from '../application/state';
import { conflicts, openConflicts, today } from '../application/selectors';
import * as C from '../application/commands';
import { formatDate, formatShort, hhmm, weekday } from '../domain/time';
import { ConfirmButton, Panel, run, useUi } from './common';

export function CalendarTasks({ s }: { s: DemoState }) {
  const { openEdition } = useUi();
  const active = s.calendar.filter((i) => i.status === 'active').sort((a, b) => a.start.localeCompare(b.start));
  const all = conflicts(s);
  const open = openConflicts(s);
  const conflictIds = new Set(all.flatMap((c) => [c.a.id, c.b.id]));
  const days = [...new Set(active.map((i) => i.start.slice(0, 10)))];
  const t = today(s);

  return (
    <>
      <header>
        <h1>Календарь и задачи</h1>
        <p>Блоки появляются после решения «Планирую», если дата известна</p>
      </header>
      {open.length > 0 && (
        <div className="banners">
          {open.map((c) => (
            <div key={c.id} className="notice error" role="alert" style={{ display: 'grid', gap: '0.5rem' }}>
              <span>
                <strong>Пересечение.</strong> «{c.a.title}» {hhmm(c.a.start)}–{hhmm(c.a.end)} и «{c.b.title}» {hhmm(c.b.start)}–{hhmm(c.b.end)}, {formatDate(c.a.start.slice(0, 10))}
              </span>
              <div className="row">
                <ConfirmButton label="Оставить с конфликтом" confirmLabel="Да, оставить" onConfirm={() => run((st) => C.resolveConflict(st, c.id, 'keep'))} />
                <ConfirmButton label="Перенести встречу на 16:00" confirmLabel="Да, перенести" onConfirm={() => run((st) => C.resolveConflict(st, c.id, 'moveMeeting'))} />
                <ConfirmButton label="Снять мероприятие с плана" confirmLabel="Да, снять" className="btn danger" onConfirm={() => run((st) => C.resolveConflict(st, c.id, 'unplan'))} />
              </div>
            </div>
          ))}
        </div>
      )}
      <div className="grid-2">
        <Panel title="Календарь недели">
          {days.length === 0 ? (
            <div className="empty">В календаре пусто. Откройте мероприятие и выберите «Планирую».</div>
          ) : (
            days.map((d) => (
              <div key={d} className="cal-day">
                <h3>
                  {weekday(d)}, {formatDate(d)}
                </h3>
                {active
                  .filter((i) => i.start.startsWith(d))
                  .map((i) => (
                    <div key={i.id} className={`cal-item ${conflictIds.has(i.id) ? 'conflict' : ''}`}>
                      <span>
                        {hhmm(i.start)}–{hhmm(i.end)}
                      </span>
                      <span>
                        {i.editionId ? (
                          <button type="button" className="btn quiet" style={{ padding: 0 }} onClick={() => openEdition(i.editionId!)}>
                            {i.title}
                          </button>
                        ) : (
                          i.title
                        )}
                        {conflictIds.has(i.id) && <span className="tag bad" style={{ marginLeft: '0.4rem' }}>{open.some((c) => c.a.id === i.id || c.b.id === i.id) ? 'Пересечение' : 'Пересечение принято'}</span>}
                      </span>
                      <span className="tag">{i.kind === 'meeting' ? 'Встреча' : 'Мероприятие'}</span>
                    </div>
                  ))}
              </div>
            ))
          )}
        </Panel>
        <Tasks s={s} t={t} />
      </div>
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
