import { useEffect, useState } from 'react';
import type { DemoState } from '../application/state';
import type { DecisionAction, Edition, MarkLevel } from '../domain/types';
import {
  activeMatches, decisionOf, evidenceById, evidenceFor, factOf, isRegistrationOpen, markOf, noteOf,
  potentialConflicts, scoresOf, taskSuggestions, today,
} from '../application/selectors';
import * as C from '../application/commands';
import { buildDraft, type Draft } from '../application/digest';
import { auditUrls } from '../data/registry';
import { formatDate, formatShort } from '../domain/time';
import { ConfidenceTag, EvidenceQuote, LEVEL_LABEL, MarkBadges, OriginTag, run, safeHref } from './common';
import { dateText, priceText } from './EditionRow';

const DECISIONS: [DecisionAction, string][] = [
  ['considering', 'Рассматриваю'],
  ['planning', 'Планирую'],
  ['skipping', 'Пропускаю'],
];

export function EditionCard({ s, e }: { s: DemoState; e: Edition }) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [checkInfo, setCheckInfo] = useState<string | null>(null);
  useEffect(() => {
    setDraft(null);
    setCheckInfo(null);
  }, [e.id]);

  const sc = scoresOf(s, e);
  const time = factOf(s, e.id, 'time');
  const mark = markOf(s, e.id);
  const decision = decisionOf(s, e.id);
  const matches = activeMatches(s).filter((m) => m.editionId === e.id);
  const changes = s.changes.filter((c) => c.editionId === e.id);
  const people = s.participations.filter((p) => p.editionId === e.id);
  const deadline = s.deadlines.find((d) => d.editionId === e.id);
  const tasks = s.tasks.filter((t) => t.editionId === e.id);
  const suggestions = taskSuggestions(s).filter((t) => t.editionId === e.id);
  const potential = decision?.action === 'planning' ? [] : potentialConflicts(s, e);
  const sourceDown = evidenceFor(s, e).some((ev) => s.sources.find((x) => x.id === ev.sourceId)?.health === 'down');
  const ruleById = new Map(s.rules.map((r) => [r.id, r]));

  return (
    <article aria-labelledby="card-title">
      <div className="row" style={{ marginBottom: '0.4rem' }}>
        <OriginTag e={e} />
        <ConfidenceTag c={sc.confidence} />
        <MarkBadges level={mark?.level} pinned={mark?.isPinned} />
      </div>
      <h2 id="card-title" tabIndex={-1}>
        {e.title}
      </h2>

      <section className="card-section" aria-label="Сведения">
        <dl className="facts">
          <dt>Дата</dt>
          <dd>
            {dateText(s, e)}
            {e.origin === 'registry' && e.range && <span className="hint"> · в реестре «{e.dateRaw}»</span>}
          </dd>
          {time?.status === 'disputed' && (
            <>
              <dt>Время</dt>
              <dd>
                <strong>{time.value}</strong> — рабочее значение. <span className="tag bad">Противоречие</span>
                <div className="hint">Второй источник: {time.alt?.value}</div>
              </dd>
            </>
          )}
          {(e.city || e.country) && (
            <>
              <dt>Место</dt>
              <dd>{[e.city, e.country].filter(Boolean).join(', ')}</dd>
            </>
          )}
          {e.topic && (
            <>
              <dt>Тематика</dt>
              <dd>{e.topic}</dd>
            </>
          )}
          {priceText(e) && (
            <>
              <dt>Стоимость</dt>
              <dd>{priceText(e)}</dd>
            </>
          )}
          {e.organizer && (
            <>
              <dt>Организатор</dt>
              <dd>{e.organizer}</dd>
            </>
          )}
          {people.length > 0 && (
            <>
              <dt>Люди</dt>
              <dd>
                {people.map((p) => {
                  const person = s.people.find((x) => x.id === p.personId)!;
                  return (
                    <div key={p.personId}>
                      {person.name}, {p.role === 'speaker' ? 'спикер' : p.role === 'host' ? 'ведущий' : 'организатор'} · {p.status === 'confirmed' ? 'подтверждён' : 'анонсирован'} · вес {person.weight}
                    </div>
                  );
                })}
              </dd>
            </>
          )}
          {e.stage && (
            <>
              <dt>Этап</dt>
              <dd>{e.stage}</dd>
            </>
          )}
          {e.reliabilityLabel && (
            <>
              <dt>Метка реестра</dt>
              <dd>
                {e.reliabilityLabel} <span className="hint">— оценка автора реестра, живой проверки не было</span>
              </dd>
            </>
          )}
          {e.website && (
            <>
              <dt>Сайт</dt>
              <dd>
                {safeHref(e.website) ? (
                  <a href={safeHref(e.website)} target="_blank" rel="noreferrer">
                    {e.website.replace(/^https?:\/\//, '')}
                  </a>
                ) : (
                  e.website
                )}
              </dd>
            </>
          )}
          {deadline && (
            <>
              <dt>Регистрация</dt>
              <dd>
                до {formatDate(deadline.dueDate)} — {isRegistrationOpen(s, e.id) ? 'открыта' : 'закрыта'}
              </dd>
            </>
          )}
        </dl>
        {e.description && <p className="small">{e.description}</p>}
      </section>

      <section className="card-section" aria-labelledby="why-h">
        <h3 id="why-h">Почему здесь</h3>
        <table className="score-table">
          <tbody>
            <tr><td>Важность по людям и интересам</td><td>{sc.auto.I}</td></tr>
            <tr><td className="hint">люди {Math.round(sc.importance.P)} · интересы {sc.importance.T} · цели {sc.importance.G}</td><td /></tr>
            <tr><td>Совпадение с правилами</td><td>{sc.auto.R}</td></tr>
            <tr><td>Автоматический балл</td><td>{sc.auto.value}</td></tr>
            <tr><td>Срочность — {sc.urgency.reason}</td><td>{sc.urgency.value}</td></tr>
            <tr><td>Достоверность</td><td>{sc.confidence.label}</td></tr>
            {mark && <tr><td>Ручная важность</td><td>{[mark.isPinned ? 'закреплено' : '', mark.level ? LEVEL_LABEL[mark.level] : ''].filter(Boolean).join(', ')}</td></tr>}
          </tbody>
        </table>
        <p className="hint">Ручная пометка и закрепление ставят карточку выше автоматического балла.</p>
      </section>

      <MarkSection s={s} e={e} />
      <NoteSection s={s} e={e} />

      {matches.length > 0 && (
        <section className="card-section" aria-labelledby="match-h">
          <h3 id="match-h">Совпадения с правилами</h3>
          {matches.map((m) => {
            const r = ruleById.get(m.ruleId)!;
            return (
              <div key={m.ruleId} className="stack" style={{ gap: '0.25rem' }}>
                <span className="small">
                  <strong>{C.ruleTitle(r)}</strong> · поле «{m.field}» · {m.strength === 'structured' ? 'структурное' : 'упоминание в тексте'}
                  {r.autoImportant && <> · <span className="tag rule">Важно по правилу</span></>}
                </span>
                <blockquote className="quote" style={{ margin: 0 }}>
                  {m.quote}
                  <cite>{m.evidenceId ? evidenceById(s, m.evidenceId)?.quote : e.origin === 'registry' ? `Реестр, строка ${e.sourceRef?.row}` : 'Данные карточки'}</cite>
                </blockquote>
              </div>
            );
          })}
        </section>
      )}

      <section className="card-section" aria-labelledby="dec-h">
        <h3 id="dec-h">Решение</h3>
        <div className="row" role="group" aria-label="Решение по мероприятию">
          {DECISIONS.map(([a, label]) => (
            <button key={a} type="button" className="btn" aria-pressed={decision?.action === a} onClick={() => run((st) => C.setDecision(st, e.id, a))}>
              {label}
            </button>
          ))}
        </div>
        {decision && <p className="hint">Решение от дня {decision.day}{decision.history.length > 1 ? `, меняли ${decision.history.length - 1} раз` : ''}</p>}
        {potential.length > 0 && (
          <div className="notice warn">Если запланировать, пересечётся с «{potential.map((p) => p.title).join('», «')}»</div>
        )}
      </section>

      {(deadline || tasks.length > 0) && (
        <section className="card-section" aria-labelledby="task-h">
          <h3 id="task-h">Задачи</h3>
          {tasks.map((t) => (
            <div key={t.id} className="row small">
              <span>{t.title}</span>
              {t.dueDate && <span className="muted">до {formatShort(t.dueDate)}</span>}
              {t.status === 'done' && <span className="tag ok">Выполнена</span>}
              {t.status === 'open' && t.dueDate && t.dueDate < today(s) && <span className="tag bad">Просрочена</span>}
              {t.status === 'open' && (
                <button type="button" className="btn quiet" onClick={() => run((st) => C.completeTask(st, t.id))}>
                  Завершить
                </button>
              )}
            </div>
          ))}
          {suggestions.map((g) => (
            <div key={g.id} className="row small">
              <span>{g.title} — {g.reason}</span>
              <button
                type="button"
                className="btn"
                onClick={() => run((st) => C.createTask(st, { id: g.id, editionId: g.editionId, deadlineId: g.deadlineId, title: g.title, dueDate: g.dueDate, origin: 'card' }))}
              >
                Создать задачу
              </button>
            </div>
          ))}
          {deadline && !isRegistrationOpen(s, e.id) && <p className="hint">Регистрация закрыта — предложение задачи снято.</p>}
        </section>
      )}

      <section className="card-section" aria-labelledby="src-h">
        <h3 id="src-h">Источники</h3>
        {sourceDown && <div className="notice warn">Источник сейчас недоступен. Показано последнее известное значение.</div>}
        {evidenceFor(s, e).map((ev) => (
          <EvidenceQuote key={ev.id} s={s} ev={ev} />
        ))}
        {e.origin === 'registry' && (
          <>
            {e.auditRaw && <p className="small">Исходный аудит: {e.auditRaw}</p>}
            {e.comment && <p className="small">Комментарий: {e.comment}</p>}
            {safeHref(auditUrls[e.id]) && (
              <a className="small" href={safeHref(auditUrls[e.id])} target="_blank" rel="noreferrer">
                Ссылка из исходного аудита
              </a>
            )}
          </>
        )}
        {time?.status === 'disputed' && (
          <div className="diff" aria-label="Сравнение утверждений">
            <div className="new">
              <strong>{time.value}</strong>
              {time.evidenceIds.map((id) => <p key={id} className="small">{evidenceById(s, id)?.quote}</p>)}
            </div>
            <div className="old">
              <strong>{time.alt?.value}</strong>
              {time.alt?.evidenceIds.map((id) => <p key={id} className="small">{evidenceById(s, id)?.quote}</p>)}
            </div>
          </div>
        )}
        <div className="row">
          <button
            type="button"
            className="btn"
            onClick={() => {
              const r = run((st) => C.checkNow(st, e.id));
              setCheckInfo(r.error ?? r.info ?? null);
            }}
          >
            {sourceDown ? 'Повторить сценарную проверку' : 'Проверить сейчас'}
          </button>
          {checkInfo && <span className="small muted" role="status">{checkInfo}</span>}
        </div>
      </section>

      {changes.length > 0 && (
        <section className="card-section" aria-labelledby="hist-h">
          <h3 id="hist-h">История изменений</h3>
          {changes.map((c) => (
            <div key={c.id} className="stack" style={{ gap: '0.35rem' }}>
              <span className="small">
                День {c.day}: {c.field.toLowerCase()}
              </span>
              <div className="diff">
                <div className="old">
                  Было: <strong>{c.old}</strong>
                  {c.evidenceIds[0] && <p className="small">{evidenceById(s, c.evidenceIds[0])?.quote}</p>}
                </div>
                <div className="new">
                  Стало: <strong>{c.new}</strong>
                  {c.evidenceIds.at(-1) && <p className="small">{evidenceById(s, c.evidenceIds.at(-1)!)?.quote}</p>}
                </div>
              </div>
            </div>
          ))}
        </section>
      )}

      <section className="card-section" aria-labelledby="draft-h">
        <h3 id="draft-h">Черновик для Telegram</h3>
        <div className="row">
          <button type="button" className="btn" onClick={() => setDraft(buildDraft(s, e))}>
            {draft ? 'Обновить черновик' : 'Подготовить черновик'}
          </button>
          <span className="hint">Только предпросмотр, ничего не отправляется</span>
        </div>
        {draft && <DraftView s={s} draft={draft} />}
      </section>
    </article>
  );
}

function DraftView({ s, draft }: { s: DemoState; draft: Draft }) {
  if (draft.error) return <div className="notice warn" role="status">{draft.error}</div>;
  return (
    <div className="stack" role="region" aria-label="Черновик поста">
      <div className="draft">{draft.text}</div>
      <div className="small">
        <strong>Основания:</strong>
        <ul>
          {draft.evidence.map((ev) => (
            <li key={ev.id}>
              «{ev.quote}» — {s.sources.find((x) => x.id === ev.sourceId)?.label}
            </li>
          ))}
        </ul>
      </div>
      <div className="small muted">
        <strong>Не вошло:</strong> {draft.omitted.join('; ')}
      </div>
      <p className="hint">Демо-данные: организатор, спикер и источники вымышлены.</p>
    </div>
  );
}

function MarkSection({ s, e }: { s: DemoState; e: Edition }) {
  const mark = markOf(s, e.id);
  const set = (level: MarkLevel | undefined) => run((st) => C.setMark(st, e.id, level, st.day));
  return (
    <section className="card-section" aria-labelledby="mark-h">
      <h3 id="mark-h">Моя пометка</h3>
      <div className="row" role="group" aria-label="Уровень важности">
        {(['critical', 'important', 'interesting'] as MarkLevel[]).map((l) => (
          <button key={l} type="button" className="btn" aria-pressed={mark?.level === l} onClick={() => set(mark?.level === l ? undefined : l)}>
            {LEVEL_LABEL[l]}
          </button>
        ))}
        <button type="button" className="btn" aria-pressed={!!mark?.isPinned} onClick={() => run((st) => C.togglePin(st, e.id, st.day))}>
          {mark?.isPinned ? 'Открепить' : 'Закрепить'}
        </button>
        {mark?.level && (
          <button type="button" className="btn quiet" onClick={() => set(undefined)}>
            Снять пометку
          </button>
        )}
      </div>
      {mark && <p className="hint">{s.profile.name}, день {mark.updatedAt}. Проверки источников пометку не меняют.</p>}
    </section>
  );
}

function NoteSection({ s, e }: { s: DemoState; e: Edition }) {
  const note = noteOf(s, e.id);
  const [body, setBody] = useState(note?.body ?? '');
  const [vis, setVis] = useState(note?.visibility ?? 'private');
  useEffect(() => {
    setBody(note?.body ?? '');
    setVis(note?.visibility ?? 'private');
  }, [e.id, note?.body, note?.visibility]);
  const dirty = body !== (note?.body ?? '') || (vis !== (note?.visibility ?? 'private') && !!body);
  return (
    <section className="card-section" aria-labelledby="note-h">
      <h3 id="note-h">Заметка</h3>
      <label className="sr-only" htmlFor={`note-${e.id}`}>
        Текст заметки
      </label>
      <textarea id={`note-${e.id}`} value={body} placeholder="Контекст, договорённости, что уточнить" onChange={(ev) => setBody(ev.target.value)} />
      <fieldset>
        <legend>Кому видна</legend>
        <div className="radio-row">
          <label>
            <input type="radio" name={`vis-${e.id}`} checked={vis === 'private'} onChange={() => setVis('private')} /> Личная
          </label>
          <label>
            <input type="radio" name={`vis-${e.id}`} checked={vis === 'team'} onChange={() => setVis('team')} /> Для команды
          </label>
        </div>
        {vis === 'team' && <p className="hint">Локальная демонстрация, доступ другим пользователям не подключён.</p>}
      </fieldset>
      <div className="row">
        <button type="button" className="btn primary" disabled={!dirty} onClick={() => run((st) => C.saveNote(st, e.id, body, vis, st.day))}>
          Сохранить заметку
        </button>
        {note && (
          <span className="hint">
            {s.profile.name} · {note.visibility === 'team' ? 'для команды' : 'личная'} · день {note.updatedAt}. В дайджест и черновик не попадает.
          </span>
        )}
      </div>
    </section>
  );
}
