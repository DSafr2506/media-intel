import { useState } from 'react';
import { useCatalog } from '../application/catalog-api';
import { CITY_LABELS, DEMO_AS_OF, DEMO_ENTRIES, EVENT_TYPES, TOPICS, cityLabel, entryWhen, eventTime, verificationOf, visibleEvents, type City, type LocalEntry } from '../domain/local-events';
import { monthDays, moveMonth } from '../application/calendar';
import { Panel, safeHref } from './common';

export function SourceEventCard({ entry: e }: { entry: LocalEntry }) {
  const v = verificationOf(e, new Date(e.isDemo ? DEMO_AS_OF : Date.now()));
  return <article className="source-card stack" aria-label={e.title}>
    <div className="row"><span className={`tag ${v.status === 'verified' ? 'ok' : 'warn'}`}>{v.reason}</span><span className="tag">{EVENT_TYPES[e.eventType] ?? e.eventType}</span>{e.isDemo && <span className="tag scenario">Вымышленный пример</span>}</div>
    <h2>{e.title}</h2><p>{e.description}</p>
    <dl className="facts"><dt>Когда</dt><dd>{entryWhen(e)}</dd>
      <dt>Где</dt><dd>{cityLabel(e)}{e.address && ` · ${e.address}`}</dd><dt>Площадка</dt><dd>{e.venue || 'Не опубликована'}</dd>
      <dt>Стоимость</dt><dd>{e.price}</dd><dt>Проверено</dt><dd>{e.checkedAt ? `${eventTime(e.checkedAt)} МСК` : 'Проверка не выполнена'}</dd>
    </dl>
    {e.registrationDeadline && <p className="small">Регистрация до {eventTime(e.registrationDeadline)} МСК</p>}
    <h3>Основания проверки</h3>
    {Object.entries(e.evidence).map(([field, quote]) => <blockquote key={field} className="quote">{quote}<cite>{{ date: 'Дата из источника', location: 'Место из источника', status: 'Статус проведения' }[field] ?? field}</cite></blockquote>)}
    {!Object.keys(e.evidence).length && <p className="small muted">Доказательств пока нет. В проверенную афишу событие не включено.</p>}
    {e.isDemo ? <p className="notice info">Это вымышленное событие для показа логики. Ссылки .example не ведут на настоящую регистрацию.</p> : <div className="row">
      {safeHref(e.sourceUrl) && <a className="btn" href={safeHref(e.sourceUrl)} target="_blank" rel="noreferrer">Первоисточник</a>}
      {safeHref(e.registrationUrl) && <a className="btn" href={safeHref(e.registrationUrl)} target="_blank" rel="noreferrer">Регистрация</a>}
    </div>}
  </article>;
}

export function LocalEvents() {
  const { entries, connected, loading, refresh } = useCatalog();
  const [dataset, setDataset] = useState<'demo' | 'live'>('demo');
  const [city, setCity] = useState<City | 'both'>('moscow');
  const [topic, setTopic] = useState('');
  const [review, setReview] = useState(false);
  const [mode, setMode] = useState<'list' | 'calendar'>('list');
  const [month, setMonth] = useState('2027-05');
  const [selected, setSelected] = useState<LocalEntry | null>(null);
  const now = new Date(dataset === 'demo' ? DEMO_AS_OF : Date.now());
  const all = dataset === 'demo' ? DEMO_ENTRIES : entries.filter((e) => !e.isDemo);
  const list = visibleEvents(all, city, topic, review, now);
  const held = visibleEvents(all, city, topic, true, now).length;
  const chooseDataset = (value: 'demo' | 'live') => {
    setDataset(value); setSelected(null); setMonth(value === 'demo' ? '2027-05' : new Date().toLocaleDateString('sv-SE', { timeZone: 'Europe/Moscow' }).slice(0, 7));
  };
  return <>
    <header><div><p className="eyebrow">Сервис 2 · профессиональные встречи рядом</p><h1>Ивенты Москвы и Петербурга</h1><p>Митапы, лекции, воркшопы и нетворкинг по вашим направлениям. В основной афише — только проверенные сведения.</p></div></header>
    <div className={`notice ${dataset === 'demo' ? 'info' : 'warn'}`} style={{ marginBottom: '1rem' }}>
      <span>{dataset === 'demo' ? 'Демонстрационные события · неделя 10–16 мая 2027. Это вымышленные примеры, не реальные анонсы.' : connected ? 'Реальные данные с сервера. Новые события публикуются после проверки даты, адреса и первоисточника.' : 'Сервер недоступен. Реальные события загрузить не удалось.'}</span>
      <div className="row"><button className="btn" type="button" aria-pressed={dataset === 'demo'} onClick={() => chooseDataset('demo')}>Демо-примеры</button><button className="btn" type="button" aria-pressed={dataset === 'live'} onClick={() => chooseDataset('live')}>Реальная афиша</button></div>
    </div>
    <div className="filters">
      <label>Город<select value={city} onChange={(e) => { setCity(e.target.value as City | 'both'); setSelected(null); }}><option value="moscow">Москва</option><option value="spb">Санкт-Петербург</option><option value="both">Москва и Петербург</option><option value="online">Онлайн отдельно</option></select></label>
      <label>Направление<select value={topic} onChange={(e) => { setTopic(e.target.value); setSelected(null); }}><option value="">Все направления</option>{TOPICS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
      <div className="row" role="group" aria-label="Представление ивентов"><button type="button" className="btn" aria-pressed={mode === 'list'} onClick={() => setMode('list')}>Список</button><button type="button" className="btn" aria-pressed={mode === 'calendar'} onClick={() => setMode('calendar')}>Календарь ивентов</button></div>
    </div>
    <div className="row" style={{ marginBottom: '1rem' }}><button type="button" className="btn" aria-pressed={!review} onClick={() => { setReview(false); setSelected(null); }}>Проверенная афиша</button><button type="button" className="btn" aria-pressed={review} onClick={() => { setReview(true); setSelected(null); }}>На проверке · {held}</button><span className="small muted" role="status">Найдено: {list.length}</span></div>
    {review && <p className="notice warn" style={{ marginBottom: '1rem' }}>События с неизвестной датой, противоречиями, отменой или устаревшей проверкой не попадают в основную афишу и Telegram-план.</p>}
    {mode === 'calendar' && <>
      <div className="calendar-toolbar"><button type="button" className="btn" onClick={() => setMonth(moveMonth(month, -1))}>Предыдущий месяц</button><h2>{new Date(`${month}-01T00:00:00Z`).toLocaleDateString('ru-RU', { month: 'long', year: 'numeric', timeZone: 'UTC' })}</h2><button type="button" className="btn" onClick={() => setMonth(moveMonth(month, 1))}>Следующий месяц</button></div>
      <div className="calendar-weekdays">{['Пн','Вт','Ср','Чт','Пт','Сб','Вс'].map((d) => <span key={d}>{d}</span>)}</div>
      <div className="calendar-grid event-month">{monthDays(month).map((day) => <div key={day} className={`calendar-cell ${day.startsWith(month) ? '' : 'outside'}`}><span>{Number(day.slice(8))}</span>{list.filter((e) => e.start && e.end && Date.parse(e.start) < Date.parse(`${day}T00:00:00+03:00`) + 86400_000 && Date.parse(e.end) > Date.parse(`${day}T00:00:00+03:00`)).map((e) => <button key={e.id} className="calendar-preview" type="button" onClick={() => setSelected(e)}>{e.title}</button>)}</div>)}</div>
    </>}
    <div className="event-layout" style={{ marginTop: '1rem' }}>
      <Panel title={review ? 'Очередь проверки' : 'Подходящие ивенты'} note={city === 'online' ? 'Онлайн-участие' : city === 'both' ? 'Два города' : CITY_LABELS[city]}>
        {!list.length && <div className="empty">{loading && dataset === 'live' ? 'Загрузка…' : dataset === 'live' && !connected ? 'Запустите сервер и повторите загрузку.' : review ? 'Непроверенных событий по выбранным условиям нет.' : 'Проверенных ивентов пока нет. Смените город или направление; новые анонсы появятся после проверки.'}{dataset === 'live' && <button type="button" className="btn" onClick={refresh}>Обновить</button>}</div>}
        <ul className="list">{list.map((e) => <li key={e.id}><button type="button" className="item" aria-current={selected?.id === e.id} onClick={() => setSelected(e)}><span className="item-title">{e.title}</span><span className="item-meta">{cityLabel(e)} · {EVENT_TYPES[e.eventType]} · {entryWhen(e)}</span><span className="item-meta"><span className={`tag ${review ? 'warn' : 'ok'}`}>{verificationOf(e, now).reason}</span><span>{e.price}</span></span></button></li>)}</ul>
      </Panel>
      {selected ? <SourceEventCard entry={selected} /> : <div className="empty">Откройте ивент: здесь будут адрес, регистрация и основания проверки.</div>}
    </div>
  </>;
}
