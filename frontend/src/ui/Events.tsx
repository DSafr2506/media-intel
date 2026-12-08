import { useRef, useState } from 'react';
import type { DemoState } from '../application/state';
import { allEditions, markOf } from '../application/selectors';
import { addManualEdition, type ManualInput } from '../application/commands';
import { registryInfo } from '../data/registry';
import { useCatalog } from '../application/catalog-api';
import { eventTime } from '../domain/local-events';
import { normalize } from '../domain/rules';
import { EditionRow } from './EditionRow';
import { run, useUi } from './common';

const EMPTY_FILTERS = { q: '', geo: '', stage: '', rel: '', mine: false };

export function Events({ s }: { s: DemoState }) {
  const { entries: remote, connected } = useCatalog();
  const { openEdition, setView } = useUi();
  const liveConferences = remote.filter((e) => e.service === 'conference' && !e.id.startsWith('registry-'));
  const [tab, setTab] = useState<'registry' | 'live'>('registry');
  const [f, setF] = useState(EMPTY_FILTERS);
  const [adding, setAdding] = useState(false);
  const all = allEditions(s);
  const values = (k: 'geography' | 'stage' | 'reliabilityLabel') => [...new Set(all.map((e) => e[k]).filter(Boolean) as string[])].sort();

  const list = all.filter((e) => {
    if (f.q) {
      const q = normalize(f.q);
      const hay = normalize([e.title, e.topic, e.city].filter(Boolean).join(' '));
      if (!hay.includes(q)) return false;
    }
    if (f.geo && e.geography !== f.geo) return false;
    if (f.stage && e.stage !== f.stage) return false;
    if (f.rel && e.reliabilityLabel !== f.rel) return false;
    if (f.mine && !markOf(s, e.id)) return false;
    return true;
  });
  const filtered = JSON.stringify(f) !== JSON.stringify(EMPTY_FILTERS);
  const sum = registryInfo.summary;

  return (
    <>
      <header>
        <div>
          <p className="eyebrow">Сервис 1 · заблаговременное планирование</p>
          <h1>Конференции и саммиты</h1>
          <p>
            {registryInfo.loaded && sum
              ? `Снимок реестра: ${sum.total} записей (РФ ${sum.geography['РФ'] ?? 0}, зарубежные ${sum.geography['Зарубежные'] ?? 0}, уточняется ${sum.geography['Уточняется'] ?? 0}). Лист «Китай» сверен: ${sum.china.matched} из ${sum.china.rows} уже в основном списке`
              : 'Снимок не загружен — показаны только сценарные и ручные записи'}
          </p>
        </div>
        <button type="button" className="btn primary" aria-expanded={adding} onClick={() => setAdding((x) => !x)}>
          {adding ? 'Скрыть форму' : 'Добавить мероприятие'}
        </button>
      </header>
      <div className="row" style={{ marginBottom: '1rem' }}>
        <button type="button" className="btn" aria-pressed={tab === 'registry'} onClick={() => setTab('registry')}>Реестр конференций · 186</button>
        <button type="button" className="btn" aria-pressed={tab === 'live'} onClick={() => setTab('live')}>Обновления из первоисточников · {liveConferences.length}</button>
        <button type="button" className="btn quiet" onClick={() => setView('local')}>Найти митап или лекцию рядом</button>
      </div>
      {tab === 'live' && <div className="panel" style={{ padding: '1rem', marginBottom: '1rem' }}>
        {!liveConferences.length ? <div className="empty">{connected ? 'Анонсов из подключённых первоисточников пока нет. Добавьте официальные страницы в «Сбор и интеграции».' : 'Сервер сбора недоступен. Реестр остаётся доступен.'}</div> : <ul className="list">{liveConferences.map((e) => <li key={e.id}><button className="item" type="button" onClick={() => openEdition(e.id)}><span className="item-title">{e.title}</span><span className="item-meta">{eventTime(e.start)} · {e.cityLabel || e.city} · {e.verificationReason}</span></button></li>)}</ul>}
      </div>}
      {tab === 'registry' && <>
      {adding && <ManualForm s={s} onDone={() => setAdding(false)} />}
      <form className="filters" role="search" onSubmit={(e) => e.preventDefault()}>
        <label className="search">
          Поиск
          <input type="search" placeholder="Название, тема или город" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        </label>
        <label>
          География
          <select value={f.geo} onChange={(e) => setF({ ...f, geo: e.target.value })}>
            <option value="">Все</option>
            {values('geography').map((v) => <option key={v}>{v}</option>)}
          </select>
        </label>
        <label>
          Этап
          <select value={f.stage} onChange={(e) => setF({ ...f, stage: e.target.value })}>
            <option value="">Все</option>
            {values('stage').map((v) => <option key={v}>{v}</option>)}
          </select>
        </label>
        <label>
          Достоверность
          <select value={f.rel} onChange={(e) => setF({ ...f, rel: e.target.value })}>
            <option value="">Все</option>
            {values('reliabilityLabel').map((v) => <option key={v}>{v}</option>)}
          </select>
        </label>
        <div className="row">
          <button type="button" className="btn" aria-pressed={f.mine} onClick={() => setF({ ...f, mine: !f.mine })}>
            Мои важные
          </button>

        </div>
      </form>
      <p className="small muted" role="status" aria-live="polite">
        Найдено: {list.length}
      </p>
      {list.length ? (
        <ul className="list panel" style={{ padding: '0 0.9rem' }}>
          {list.map((e) => (
            <li key={e.id}>
              <EditionRow s={s} e={e} />
            </li>
          ))}
        </ul>
      ) : (
        <div className="empty">
          Ничего не найдено. Измените запрос или условия.
          {filtered && (
            <button type="button" className="btn" onClick={() => setF(EMPTY_FILTERS)}>
              Сбросить фильтры
            </button>
          )}
        </div>
      )}
      </>}
    </>
  );
}

function ManualForm({ s, onDone }: { s: DemoState; onDone: () => void }) {
  const { openEdition } = useUi();
  const [v, setV] = useState<ManualInput>({ title: '', startDate: '', endDate: '', city: '', topic: '' });
  const [err, setErr] = useState<{ text: string; field?: string; dup?: string } | null>(null);
  const refs = { title: useRef<HTMLInputElement>(null), startDate: useRef<HTMLInputElement>(null), endDate: useRef<HTMLInputElement>(null) };

  function submit(force: boolean) {
    const r = addManualEdition(s, v, force);
    if (r.error) {
      setErr({ text: r.error, field: r.field, dup: r.duplicate?.id });
      if (r.field) refs[r.field as keyof typeof refs]?.current?.focus();
      return;
    }
    const res = run(() => r);
    if (!res.error) {
      openEdition(r.state.editions[0].id);
      onDone();
    }
  }
  const invalid = (k: string) => (err?.field === k ? true : undefined);

  return (
    <form
      className="panel stack"
      style={{ padding: '0.9rem', marginBottom: '1rem' }}
      aria-label="Добавить мероприятие вручную"
      onSubmit={(e) => {
        e.preventDefault();
        submit(false);
      }}
      noValidate
    >
      <h2>Новое мероприятие</h2>
      <label>
        Название
        <input ref={refs.title} type="text" value={v.title} aria-invalid={invalid('title')} aria-describedby={err?.field === 'title' ? 'mf-err' : undefined} onChange={(e) => setV({ ...v, title: e.target.value })} />
      </label>
      <div className="grid-2" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(10rem, 1fr))' }}>
        <label>
          Начало
          <input ref={refs.startDate} type="date" value={v.startDate} aria-invalid={invalid('startDate')} onChange={(e) => setV({ ...v, startDate: e.target.value })} />
        </label>
        <label>
          Окончание
          <input ref={refs.endDate} type="date" value={v.endDate} aria-invalid={invalid('endDate')} onChange={(e) => setV({ ...v, endDate: e.target.value })} />
        </label>
        <label>
          Город
          <input type="text" value={v.city} onChange={(e) => setV({ ...v, city: e.target.value })} />
        </label>
        <label>
          Тема
          <input type="text" value={v.topic} placeholder="через запятую" onChange={(e) => setV({ ...v, topic: e.target.value })} />
        </label>
      </div>
      <span className="hint">Без даты мероприятие не попадёт в календарь.</span>
      {err && (
        <div id="mf-err" className={`notice ${err.dup ? 'warn' : 'error'}`} role="alert">
          <span>{err.text}</span>
          {err.dup && (
            <span className="row">
              <button type="button" className="btn" onClick={() => openEdition(err.dup!)}>
                Открыть похожее
              </button>
              <button type="button" className="btn primary" onClick={() => submit(true)}>
                Добавить всё равно
              </button>
            </span>
          )}
        </div>
      )}
      <div className="row">
        <button type="submit" className="btn primary">
          Добавить
        </button>
        <button type="button" className="btn" onClick={onDone}>
          Отмена
        </button>
      </div>
    </form>
  );
}
