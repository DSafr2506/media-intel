import type { DemoState } from '../application/state';
import { catalogEvents, undatedEvents } from '../application/calendar';
import { allEditions } from '../application/selectors';
import * as C from '../application/commands';
import { GOAL_OPTIONS, INTEREST_OPTIONS } from '../data/scenario';
import { Panel, run } from './common';
import { SourceManagement } from './SourceManagement';

export function CollectionSettings({ s }: { s: DemoState }) {
  return <>
    <header><div><h1>Сбор и интеграции</h1><p>Один раз настроить область интересов — затем получать новые мероприятия и изменения автоматически.</p></div></header>
    <div className="notice warn" style={{ marginBottom: '1rem' }}>
      <span><strong>Сейчас работает демо на снимке данных.</strong> Серверный сбор доступен после подключения первоисточников. Синхронизация с календарём компьютера ещё не подключена.</span>
    </div>
    <div className="grid-2">
      <Panel title="Темы и цели" note="Влияют на порядок рекомендаций. Общий каталог остаётся доступен целиком.">
        <div className="stack">
          {([['interests', 'Темы', INTEREST_OPTIONS], ['goals', 'Цели', GOAL_OPTIONS]] as const).map(([kind, label, options]) =>
            <fieldset key={kind}><legend>{label}</legend><div className="row">
              {options.map((o) => <button key={o.value} type="button" className="btn" aria-pressed={s.profile[kind].includes(o.value)} onClick={() => run((st) => C.toggleInterest(st, kind, o.value))}>{o.label}</button>)}
            </div></fieldset>
          )}
          <p className="hint">Отслеживания людей и персональных правил нет. Ручная пометка важности всегда выше автоматического приоритета.</p>
        </div>
      </Panel>
      <Panel title="Источники и качество данных">
        <dl className="facts">
          <dt>В каталоге</dt><dd>{allEditions(s).length} мероприятий</dd>
          <dt>В календаре</dt><dd>{catalogEvents(s).length} с точной датой</dd>
          <dt>Без даты</dt><dd>{undatedEvents(s).length} — ждут уточнения</dd>
          <dt>Реестр</dt><dd>Excel «Конференции 2027», локальный снимок</dd>
          <dt>Живой сбор</dt><dd><span className="tag warn">Не подключён</span></dd>
        </dl>
        <p className="hint" style={{ marginTop: '0.75rem' }}>Метка «Официальные данные» перенесена из реестра. Доступность сайта и актуальность сведений приложение пока не проверяет.</p>
      </Panel>
      <Panel title="Автоматический сбор и рассылка" note="Фоновые задания выполняет запущенный сервер; токен и подписки Telegram подключаются отдельно">
        <ol className="flow-list">
          <li><strong>Раз в неделю, 01:00.</strong> Обход подключённых источников и поиск новых мероприятий.</li>
          <li><strong>Каждую ночь, 03:00.</strong> Перепроверка ближайших событий, переносов и отмен.</li>
          <li><strong>После обработки.</strong> Объединение дублей, сохранение фактов с цитатами, обновление календаря.</li>
          <li><strong>По понедельникам, 09:00 МСК.</strong> План мероприятий на текущую неделю в Telegram: по дням, с регистрацией, ссылками и важными пометками. Время предварительное.</li>
          <li><strong>В течение недели.</strong> Срочные переносы и отмены — отдельными уведомлениями после обнаружения.</li>
        </ol>
        <p className="hint">При сбое сохраняем последние известные данные и показываем проблему. Данные и пометки пользователя не перезаписываются.</p>
      </Panel>
      <Panel title="Календарь компьютера" note="Не подключён">
        <div className="stack">
          <p className="small">Все мероприятия с точной датой уже попадают во встроенный календарь. Для внешнего календаря нужен отдельный календарь «Мероприятия», чтобы каталог не смешивался с личными встречами.</p>
          <p className="small">План подключения: подписка на обновляемый календарь либо интеграция с учётной записью. Перенос должен обновлять существующую запись, отмена — её статус.</p>
          <p className="hint">Сервис календаря и состав автоматически добавляемых событий уточняются. Личные встречи компьютера сейчас не читаются.</p>
        </div>
      </Panel>
    </div>
    <div style={{ marginTop: '1rem' }}><SourceManagement /></div>
  </>;
}
