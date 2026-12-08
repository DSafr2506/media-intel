import type { DemoState } from '../application/state';
import * as C from '../application/commands';
import { dayDate, formatShort, weekday } from '../domain/time';
import { run, useUi } from './common';

const KIND_LABEL = { rule: 'Правило', change: 'Изменение', dispute: 'Противоречие', deadline: 'Срок', source: 'Источник', system: 'Событие' } as const;

export function Inbox({ s }: { s: DemoState }) {
  const { openEdition } = useUi();
  const notifications = s.notifications.filter((n) => n.kind !== 'rule');
  const unread = notifications.filter((n) => !n.read).length;
  return (
    <>
      <header>
        <div>
          <h1>Уведомления</h1>
          <p>{unread ? `Непрочитанных: ${unread}` : 'Всё прочитано'}</p>
        </div>
        {unread > 0 && (
          <button type="button" className="btn" onClick={() => run((st) => C.markRead(st))}>
            Отметить все прочитанными
          </button>
        )}
      </header>
      {notifications.length === 0 ? (
        <div className="empty">Уведомлений пока нет. Они появятся, когда придут новые сведения об изменениях мероприятия.</div>
      ) : (
        <ul className="list panel" style={{ padding: '0 0.9rem' }}>
          {notifications.map((n) => (
            <li key={n.id}>
              <button
                type="button"
                className="item"
                onClick={() => {
                  run((st) => C.markRead(st, n.id));
                  if (n.editionId) openEdition(n.editionId);
                }}
              >
                <span className="item-title" style={{ fontWeight: n.read ? 400 : 650 }}>
                  {n.text}
                </span>
                <span className="item-meta">
                  <span className={`tag ${n.severity === 'critical' ? 'bad' : n.severity === 'warning' ? 'warn' : ''}`}>{KIND_LABEL[n.kind]}</span>
                  <span>
                    {weekday(dayDate(n.day))} {formatShort(dayDate(n.day))}
                  </span>
                  <span>{n.read ? 'прочитано' : 'новое'}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
