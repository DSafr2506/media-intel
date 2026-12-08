import type { DemoState } from '../application/state';
import { allEditions, importantList, openConflicts, today, urgentList } from '../application/selectors';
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
            <span>Выберите темы и цели для приоритета. Все мероприятия уже доступны в каталоге и календаре.</span>
            <button type="button" className="btn" onClick={() => setView('settings')}>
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
            <div className="empty">Выберите темы в настройках или отметьте важное в карточке.</div>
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
          <Panel title="Как пополняется календарь" note="Автоматический путь мероприятия">
            <ol className="flow-list"><li>Сбор из подключённых источников</li><li>Проверка фактов и объединение дублей</li><li>Добавление в каталог и календарь</li><li>Уведомления о переносах и отменах</li></ol>
            <p className="hint">Реестр — снимок данных. Живой сбор работает после подключения первоисточников на сервере; календарь компьютера ещё не подключён.</p>
            <button type="button" className="btn" onClick={() => setView('settings')}>Сбор и интеграции</button>
          </Panel>
        </div>
      </div>
    </>
  );
}
