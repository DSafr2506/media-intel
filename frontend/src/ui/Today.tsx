import type { DemoState } from '../application/state';
import { activeMatches, allEditions, importantList, openConflicts, today, urgentList } from '../application/selectors';
import { ruleTitle } from '../application/commands';
import { EditionRow } from './EditionRow';
import { Panel, useUi } from './common';
import { formatShort } from '../domain/time';

export function Today({ s }: { s: DemoState }) {
  const { setView, openEdition } = useUi();
  const important = importantList(s);
  const urgent = urgentList(s);
  const conflicts = openConflicts(s);
  const recent = s.changes.slice().reverse().slice(0, 4);
  const tasks = s.tasks.filter((t) => t.status === 'open');
  const t = today(s);
  const matches = activeMatches(s);
  const profileEmpty = !s.profile.interests.length && !s.profile.goals.length;

  return (
    <>
      <header>
        <h1>Сегодня</h1>
        <p>Что требует внимания, почему и какой следующий шаг</p>
      </header>
      {profileEmpty && (
        <div className="banners">
          <div className="notice info">
            <span>Интересы и цели не выбраны — приоритет считается только по людям и правилам.</span>
            <button type="button" className="btn" onClick={() => setView('people')}>
              Выбрать интересы
            </button>
          </div>
        </div>
      )}
      <div className="grid-2">
        <Panel title="Важно" note="Закреплённые, затем ручные пометки, затем по баллу">
          {important.length ? (
            <ul className="list">
              {important.map((e) => (
                <li key={e.id}>
                  <EditionRow s={s} e={e} />
                </li>
              ))}
            </ul>
          ) : (
            <div className="empty">Пока ничего не выделено. Поставьте пометку в карточке или добавьте правило «Слежу за…».</div>
          )}
        </Panel>
        <div className="stack">
          <Panel title="Срочно" note="По ближайшему сроку">
            {urgent.length ? (
              <ul className="list">
                {urgent.map((e) => (
                  <li key={e.id}>
                    <EditionRow s={s} e={e} show="urgency" />
                  </li>
                ))}
              </ul>
            ) : (
              <div className="empty">Известных сроков на ближайшие дни нет.</div>
            )}
          </Panel>
          <Panel title="Конфликты и задачи">
            {conflicts.length === 0 && tasks.length === 0 && <div className="empty">Конфликтов и открытых задач нет.</div>}
            <ul className="list">
              {conflicts.map((c) => (
                <li key={c.id}>
                  <button type="button" className="item" onClick={() => setView('calendar')}>
                    <span className="item-title" style={{ color: 'var(--critical)' }}>Пересечение в календаре</span>
                    <span className="item-meta">
                      «{c.a.title}» и «{c.b.title}»
                    </span>
                  </button>
                </li>
              ))}
              {tasks.map((x) => (
                <li key={x.id}>
                  <button type="button" className="item" onClick={() => setView('calendar')}>
                    <span className="item-title">{x.title}</span>
                    <span className="item-meta">
                      {x.dueDate ? `Срок ${formatShort(x.dueDate)}` : 'Без срока'}
                      {x.dueDate && x.dueDate < t && <span className="tag bad">Просрочена</span>}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </Panel>
          <Panel title="Что изменилось">
            {recent.length ? (
              <ul className="list">
                {recent.map((c) => (
                  <li key={c.id}>
                    <button type="button" className="item" onClick={() => c.editionId && openEdition(c.editionId)}>
                      <span className="item-title">{allEditions(s).find((e) => e.id === c.editionId)?.title}</span>
                      <span className="item-meta">
                        {c.field}: {c.old} → {c.new} · день {c.day}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="empty">Изменений пока нет.</div>
            )}
          </Panel>
          <Panel title="Мои отслеживания" action={<button type="button" className="btn quiet" onClick={() => setView('watch')}>Все правила</button>}>
            {s.rules.length ? (
              <ul className="list">
                {s.rules.map((r) => (
                  <li key={r.id} className="item-meta" style={{ padding: '0.45rem 0' }}>
                    <strong style={{ color: 'var(--ink)' }}>{ruleTitle(r)}</strong>
                    {r.isActive ? <span>совпадений: {matches.filter((m) => m.ruleId === r.id).length}</span> : <span className="tag">Выключено</span>}
                  </li>
                ))}
              </ul>
            ) : (
              <div className="empty">
                Правил пока нет.
                <button type="button" className="btn" onClick={() => setView('watch')}>
                  Добавить «Слежу за…»
                </button>
              </div>
            )}
          </Panel>
        </div>
      </div>
    </>
  );
}
