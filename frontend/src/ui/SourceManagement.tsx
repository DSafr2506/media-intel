import { useEffect, useState } from 'react';
import { api, useCatalog } from '../application/catalog-api';
import { EVENT_TYPES, TOPICS, eventTime, type Service } from '../domain/local-events';
import { Panel, safeHref } from './common';

interface Source { id: string; url: string; service: Service; eventType: string; status: string; count?: number; lastAttempt?: string; lastSuccess?: string; error?: string }
export function SourceManagement() {
  const { connected, refresh } = useCatalog();
  const [sources, setSources] = useState<Source[]>([]);
  const [url, setUrl] = useState('');
  const [service, setService] = useState<Service>('local');
  const [kind, setKind] = useState('meetup');
  const [topic, setTopic] = useState('ai');
  const [official, setOfficial] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { let alive = true; api<{ sources: Source[] }>('sources').then((r) => { if (alive) setSources(r.sources); }).catch(() => {}); return () => { alive = false; }; }, [connected]);
  async function save() {
    setError('');
    if (!url.startsWith('https://') || !official) { setError('Укажите HTTPS-страницу и подтвердите, что это первоисточник организатора'); return; }
    setBusy(true);
    try { const r = await api<Source>('sources', { url, service, eventType: kind, topics: [topic], official }); setSources((xs) => [...xs.filter((x) => x.id !== r.id), r]); setUrl(''); setOfficial(false); }
    catch (e) { setError(e instanceof Error ? e.message : 'Не удалось добавить источник'); }
    finally { setBusy(false); }
  }
  async function collect() {
    setBusy(true); setError('');
    try { const r = await api<{ sources: Source[] }>('sources/collect', {}); setSources(r.sources); refresh(); }
    catch { setError('Не удалось завершить сбор. Проверьте сервер и повторите.'); }
    finally { setBusy(false); }
  }
  return <Panel title="Подключённые первоисточники" note="Сбор структурированных анонсов JSON-LD с официальных страниц. Если разметки нет, событие не выдаётся за проверенное.">
    <div className="stack">
      {!connected && <p className="notice warn">Сервер недоступен. Подключение источников станет доступно после запуска backend.</p>}
      <label>Страница мероприятия<input type="url" value={url} placeholder="https://organizer.ru/events/meetup" onChange={(e) => setUrl(e.target.value)} /></label>
      <div className="row"><label>Сервис<select value={service} onChange={(e) => { const v = e.target.value as Service; setService(v); setKind(v === 'local' ? 'meetup' : 'conference'); }}><option value="local">Ивенты</option><option value="conference">Конференции</option></select></label>
      <label>Формат<select value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(EVENT_TYPES).filter(([id]) => service === 'conference' ? ['conference','summit','forum'].includes(id) : !['conference','summit','forum'].includes(id)).map(([id,label]) => <option key={id} value={id}>{label}</option>)}</select></label>
      <label>Направление<select value={topic} onChange={(e) => setTopic(e.target.value)}>{TOPICS.map(([id,label]) => <option key={id} value={id}>{label}</option>)}</select></label></div>
      <label className="checkbox-label"><input type="checkbox" checked={official} onChange={(e) => setOfficial(e.target.checked)} />Это официальный первоисточник организатора или площадки</label>
      <div className="row"><button type="button" className="btn primary" disabled={busy || !connected} onClick={save}>Добавить источник</button><button type="button" className="btn" disabled={busy || !connected || !sources.length} onClick={collect}>{busy ? 'Обработка…' : 'Проверить источники сейчас'}</button></div>
      <p className="hint">Автоматические проверки — ночью в 03:00 МСК, полный проход — по понедельникам в 01:00 МСК. Работает, пока запущен сервер.</p>
      {error && <p className="field-error" role="alert">{error}</p>}
      {!sources.length ? <div className="empty">Реальные первоисточники ещё не подключены.</div> : <ul className="list">{sources.map((s) => <li className="delivery-row" key={s.id}>{safeHref(s.url) && <a href={safeHref(s.url)} target="_blank" rel="noreferrer">{s.url}</a>}<p className="small">{s.service === 'local' ? 'Ивенты' : 'Конференции'} · {s.status === 'ok' ? `Обработано: ${s.count}` : s.status === 'error' ? 'Ошибка сбора' : s.status === 'no_structured_events' ? 'Структурированные анонсы не найдены' : 'В очереди'}{s.lastSuccess && ` · Успешная проверка: ${eventTime(s.lastSuccess)} МСК`}</p>{s.error && <p className="field-error">{s.error}</p>}</li>)}</ul>}
    </div>
  </Panel>;
}
