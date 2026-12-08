import { useState, type ReactNode } from 'react';
import type { DemoState } from '../application/state';
import { allEditions, importantList, openConflicts, scoresOf, taskSuggestions } from '../application/selectors';
import * as C from '../application/commands';
import { buildDigest } from '../application/digest';
import { formatShort, hhmm } from '../domain/time';
import { run, useUi } from './common';

type Cmd = 'important' | 'changes' | 'conflicts' | 'task' | 'week';
const COMMANDS: [Cmd, string][] = [
  ['important', 'Что важно?'],
  ['changes', 'Что изменилось?'],
  ['conflicts', 'Где конфликт?'],
  ['task', 'Предложить задачу'],
  ['week', 'Итоги недели'],
];

/** Помощник: набор вычисляемых команд по текущему состоянию, без модели и сети. */
export function Assistant({ s }: { s: DemoState }) {
  const [cmd, setCmd] = useState<Cmd | null>(null);
  return (
    <div className="stack">
      <p className="small muted">Отвечает по текущим данным демо. Задачи создаются только после подтверждения.</p>
      <div className="row" role="group" aria-label="Команды помощника">
        {COMMANDS.map(([c, l]) => (
          <button key={c} type="button" className="btn" aria-pressed={cmd === c} onClick={() => setCmd(c)}>
            {l}
          </button>
        ))}
      </div>
      <div role="region" aria-live="polite" aria-label="Ответ помощника">
        {cmd && (s.assistantDown ? <Down cmd={cmd} /> : <Answer s={s} cmd={cmd} />)}
      </div>
    </div>
  );
}

function Down({ cmd }: { cmd: Cmd }) {
  const { setView } = useUi();
  const target = cmd === 'task' || cmd === 'conflicts' ? 'calendar' : cmd === 'week' ? 'summary' : 'today';
  return (
    <div className="notice error" role="alert">
      <span>Помощник временно недоступен (сценарный сбой). Реестр, календарь и задачи работают — сделайте это вручную.</span>
      <button type="button" className="btn" onClick={() => setView(target)}>
        Открыть раздел
      </button>
    </div>
  );
}

function Answer({ s, cmd }: { s: DemoState; cmd: Cmd }) {
  const { openEdition, setView } = useUi();
  const link = (id: string | undefined, text: ReactNode) =>
    id ? (
      <button type="button" className="btn quiet" style={{ padding: 0, textAlign: 'left' }} onClick={() => openEdition(id)}>
        {text}
      </button>
    ) : (
      text
    );
  const title = (id?: string) => allEditions(s).find((e) => e.id === id)?.title;

  if (cmd === 'important') {
    const list = importantList(s, 3);
    if (!list.length) return <p>Важного пока нет. Выберите темы или поставьте пометку в карточке.</p>;
    return (
      <ul className="stack" style={{ gap: '0.4rem' }}>
        {list.map((e) => {
          const sc = scoresOf(s, e);
          return <li key={e.id}>{link(e.id, e.title)} <span className="small muted">— балл {sc.auto.value}; {sc.auto.reasons.join('; ') || 'ручная пометка'}</span></li>;
        })}
      </ul>
    );
  }
  if (cmd === 'changes') {
    if (!s.changes.length) return <p>Изменений пока нет.</p>;
    return (
      <ul className="stack" style={{ gap: '0.4rem' }}>
        {s.changes.map((c) => (
          <li key={c.id}>
            {link(c.editionId, title(c.editionId))} <span className="small">— {c.field.toLowerCase()}: {c.old} → {c.new}, день {c.day}</span>
          </li>
        ))}
      </ul>
    );
  }
  if (cmd === 'conflicts') {
    const list = openConflicts(s);
    if (!list.length) return <p>Открытых конфликтов нет.</p>;
    return (
      <div className="stack">
        {list.map((c) => (
          <p key={c.id}>
            {c.a.title} {hhmm(c.a.start)}–{hhmm(c.a.end)} пересекается с «{c.b.title}» {hhmm(c.b.start)}–{hhmm(c.b.end)}.
          </p>
        ))}
        <button type="button" className="btn" onClick={() => setView('calendar')}>
          Решить в календаре
        </button>
      </div>
    );
  }
  if (cmd === 'task') {
    const list = taskSuggestions(s);
    if (!list.length) return <p>Новых задач предложить нечего.</p>;
    return (
      <ul className="stack">
        {list.map((g) => (
          <li key={g.id} className="stack" style={{ gap: '0.3rem' }}>
            <span>
              <strong>{g.title}</strong> до {formatShort(g.dueDate)}. <span className="small muted">{g.reason}</span>
            </span>
            <button
              type="button"
              className="btn primary"
              style={{ justifySelf: 'start' }}
              onClick={() => run((st) => C.createTask(st, { id: g.id, editionId: g.editionId, deadlineId: g.deadlineId, title: g.title, dueDate: g.dueDate, origin: 'assistant' }))}
            >
              Подтвердить и создать
            </button>
          </li>
        ))}
      </ul>
    );
  }
  return <DigestView s={s} />;
}

export function DigestView({ s }: { s: DemoState }) {
  const { openEdition } = useUi();
  const d = buildDigest(s);
  return (
    <div className="digest">
      {d.sections.map((sec) => (
        <section key={sec.title}>
          <h3>{sec.title}</h3>
          {sec.items.length ? (
            <ul>
              {sec.items.map((it, i) => (
                <li key={i}>
                  {it.editionId ? (
                    <button type="button" className="btn quiet" style={{ padding: 0, textAlign: 'left' }} onClick={() => openEdition(it.editionId!)}>
                      {it.text}
                    </button>
                  ) : (
                    it.text
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="small muted">{sec.empty}</p>
          )}
        </section>
      ))}
    </div>
  );
}
