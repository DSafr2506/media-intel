import { useEffect, useState } from 'react';
import { api, useCatalog } from '../application/catalog-api';
import { CITY_LABELS, TOPICS, type City, type Service } from '../domain/local-events';
import { Panel, safeHref } from './common';

interface BotStatus {
  configured: boolean; connected: boolean; username: string; error: string; subscribers: number; allowedChats: number;
  deliveries: Record<string, number>; recent: { status: string; attempts: number; error: string; created_at: string }[];
  schedule: { hour: number; minute: number }; timezone: string;
}
interface Plan { weekStart: string; weekEnd: string; eventCount: number; deadlineCount: number; text: string }
const DELIVERY: Record<string, string> = { sent: 'Отправлено', pending: 'Ожидает отправки', uncertain: 'Доставка требует проверки', failed: 'Ошибка', cancelled: 'Отменено', sending: 'Отправляется' };

export function TelegramPlan() {
  const { connected } = useCatalog();
  const [status, setStatus] = useState<BotStatus | null>(null);
  const [dataset, setDataset] = useState<'demo' | 'live'>('demo');
  const [cities, setCities] = useState<City[]>(['moscow']);
  const [services, setServices] = useState<Service[]>(['conference', 'local']);
  const [topic, setTopic] = useState('');
  const [plan, setPlan] = useState<Plan | null>(null);
  const [clock, setClock] = useState('09:00');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  useEffect(() => {
    let alive = true;
    api<BotStatus>('telegram/status').then((r) => { if (alive) { setStatus(r); setClock(`${String(r.schedule.hour).padStart(2, '0')}:${String(r.schedule.minute).padStart(2, '0')}`); } }).catch(() => { if (alive) setStatus(null); });
    return () => { alive = false; };
  }, [connected]);
  const toggleCity = (city: City) => { setCities(cities.includes(city) ? cities.filter((c) => c !== city) : [...cities, city]); setPlan(null); };
  const toggleService = (service: Service) => { setServices(services.includes(service) ? services.filter((s) => s !== service) : [...services, service]); setPlan(null); };

  async function preview() {
    if (!cities.length || !services.length) { setError('Выберите хотя бы один город и один раздел'); return; }
    setBusy(true); setError(''); setPlan(null);
    try {
      setPlan(await api<Plan>('weekly-plan', { cities, services, topics: topic ? [topic] : [], dataset, ...(dataset === 'demo' ? { day: '2027-05-10' } : {}) }));
    } catch { setError('Не удалось получить план. Запустите сервер: инструкция в backend/README.md.'); }
    finally { setBusy(false); }
  }
  async function saveSchedule() {
    if (!/^\d{2}:\d{2}$/.test(clock)) { setError('Укажите время в формате ЧЧ:ММ'); return; }
    const [hour, minute] = clock.split(':').map(Number);
    setError(''); setSaved('');
    try { setStatus(await api<BotStatus>('telegram/schedule', { hour, minute }, 'PUT')); setSaved(`Сохранено: каждый понедельник в ${clock} МСК`); }
    catch (e) { setError(e instanceof Error ? e.message : 'Не удалось сохранить расписание'); }
  }
  return <>
    <header><div><p className="eyebrow">Сервис 3 · план недели и важные изменения</p><h1>Telegram-план</h1><p>Конференции и проверенные ивенты — одним сообщением каждый понедельник. Переносы и отмены приходят отдельно.</p></div></header>
    <div className={`notice ${status?.connected ? 'info' : 'warn'}`} style={{ marginBottom: '1rem' }}>
      <span>{status?.connected ? `Бот @${status.username} подключён · активных подписок: ${status.subscribers}` : status?.configured ? 'Токен задан, проверяется подключение к Telegram.' : status ? 'Бот пока не подключён: токен не задан на сервере. Предпросмотр доступен.' : 'Сервер Telegram-плана недоступен. Запустите серверную часть.'}</span>
      {status?.connected && safeHref(`https://t.me/${status.username}`) && <a className="btn" target="_blank" rel="noreferrer" href={`https://t.me/${status.username}`}>Открыть бота</a>}
    </div>
    {status?.error && <p className="notice error" role="alert">{status.error}</p>}
    <div className="grid-2">
      <Panel title="Предпросмотр сообщения" note="Эти фильтры меняют только предпросмотр. Личную подписку настраивают командами в боте.">
        <div className="stack">
          <label>Данные<select value={dataset} onChange={(e) => { setDataset(e.target.value as 'demo' | 'live'); setPlan(null); }}><option value="demo">Вымышленные примеры · 10–16 мая 2027</option><option value="live">Реальные события · текущая неделя</option></select></label>
          <fieldset><legend>Города</legend><div className="row">{Object.entries(CITY_LABELS).map(([id, label]) => <label key={id} className="checkbox-label"><input type="checkbox" checked={cities.includes(id as City)} onChange={() => toggleCity(id as City)} />{label}</label>)}</div></fieldset>
          <fieldset><legend>Разделы</legend><div className="row">{([['conference', 'Конференции'], ['local', 'Ивенты']] as const).map(([id, label]) => <label key={id} className="checkbox-label"><input type="checkbox" checked={services.includes(id)} onChange={() => toggleService(id)} />{label}</label>)}</div></fieldset>
          <label>Направление<select value={topic} onChange={(e) => { setTopic(e.target.value); setPlan(null); }}><option value="">Все направления</option>{TOPICS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
          <button type="button" className="btn primary" disabled={busy} onClick={preview}>{busy ? 'Формируется…' : 'Сформировать план'}</button>
          <p className="hint">Предпросмотр ничего не отправляет. В рабочую рассылку демонстрационные события не включаются.</p>
        </div>
      </Panel>
      <div className="stack">
        <Panel title="Расписание отправки" note="Понедельник · текущая неделя с понедельника по воскресенье · Москва">
          <div className="row"><label>Время, МСК<input type="time" value={clock} onChange={(e) => { setClock(e.target.value); setSaved(''); }} /></label><button type="button" className="btn" disabled={!status} onClick={saveSchedule}>Сохранить время</button></div>
          {saved && <p className="small" role="status">{saved}</p>}
          <p className="hint" style={{ marginTop: '0.5rem' }}>После подключения подписки сервер отправляет план автоматически. Для отправки при закрытом браузере сервер должен продолжать работать.</p>
        </Panel>
        <Panel title="Как подключить подписку">
          <ol className="flow-list"><li>Создать бота через @BotFather и указать токен в backend/.env.</li><li>Отправить боту /id; добавить свой chat_id в разрешённые на сервере.</li><li>Перезапустить сервер и отправить /start. По умолчанию — Москва и оба раздела.</li><li>/spb — Петербург; /both — оба города; /events или /conferences — нужный раздел; /plan — план сейчас; /stop — отписка.</li></ol>
          <p className="hint">Токен хранится только на сервере. Личные заметки в рассылку не попадают.</p>
        </Panel>
      </div>
    </div>
    {error && <div className="notice error" role="alert" style={{ marginTop: '1rem' }}>{error}</div>}
    {plan && <section className="telegram-preview" aria-label="Предпросмотр Telegram" style={{ marginTop: '1rem' }}><p className="small muted">{plan.eventCount} мероприятий · {plan.deadlineCount} дедлайнов · {plan.weekStart}–{plan.weekEnd}</p><pre className="draft">{plan.text}</pre></section>}
    <div style={{ marginTop: '1rem' }}><Panel title="Доставка сообщений" note="Успех показывается только после ответа Telegram">
      {!status?.recent.length ? <div className="empty">Отправок пока нет.</div> : <ul className="list">{status.recent.map((r, i) => <li key={i} className="small delivery-row">{DELIVERY[r.status] ?? r.status} · попыток: {r.attempts}{r.error && ` · ${r.error}`}</li>)}</ul>}
    </Panel></div>
  </>;
}
