import { TeamAttendance, TeamBadge, type Attendance, type GoogleSync, type TeamMember } from "./TeamAttendance";
import { TeamTalks, TalksBadge, type Talks } from "./TeamTalks";
import { Filters, Install, TabIcon } from "./Mobile";
import { InternalSchedule } from "./InternalSchedule";
import { ImportDialog } from "./ImportDialog";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import type { LocalEntry } from "../domain/local-events";
import {
  CITY_LABELS,
  TOPICS,
  entryWhen,
  cityLabel,
  EVENT_TYPES,
} from "../domain/local-events";
import { ApiError, request, setCsrf } from "./api";
import { Publication, type Periods } from "./Publication";
import { Overview } from "./Overview";
import { Connections } from "./Connections";
import { EntryHistory } from "./EntryHistory";
import { Comparison } from "./Comparison";
import { Administration } from "./Administration";
import { GeographyBadge, GeographyFilter, online, region, type Region } from "./Geography";
import { DeadlineBadge, DeadlinePanel, ReminderSettings, type Deadline } from "./Deadlines";
import { EventSummary } from "./EventSummary";
import { PlanReminders, PlanReminderSettings, type Inbox } from "./PlanReminders";
import { GoogleBusy, useGoogleBusy } from "./GoogleBusy";
import { Badge, Resolve, schedule, ScheduleDetails, type Choice, type Prompt } from "./Conflicts";
import type { CalendarConflict } from "./contracts.generated";
import "./product.css";

import { discoveryReasons } from "./verificationReport";

const factLabels: Record<string, string> = {
  title: "Название", eventDate: "Даты проведения", start: "Начало", end: "Окончание",
  timezone: "Часовой пояс", organizer: "Организатор", country: "Страна", city: "Город",
  venue: "Площадка", address: "Адрес", format: "Формат", price: "Стоимость",
  tier: "Тариф", currency: "Валюта", registration: "Регистрация",
  registrationDeadline: "Регистрация до", status: "Статус",
};

function ExtractionDetails({ entry }: { entry: LocalEntry }) {
  const result = entry.extraction;
  if (!result) return null;
  const extractionErrors: Record<string, string> = {
    schema: "Ответ модели не прошёл проверку формата JSON",
    empty: "Модель вернула пустой ответ",
    incomplete: "Ответ модели оборвался",
    transport: "Не удалось связаться с API модели",
    envelope: "API модели вернул ответ в неожиданном формате",
  };
  const states: Record<string, string> = {
    unavailable: "Снимок недоступен",
    queued: "Ожидает обработки моделью",
    disabled: "Обработка моделью отключена",
    deferred: "Разбор моделью отложен до следующего сбора",
    error: extractionErrors[result.error ?? ""] ?? "Не удалось получить ответ от API модели",
    no_evidence: "Недостаточно подтверждающих фрагментов",
    review: "Требуется проверка",
  };
  return (
    <details>
      <summary>Сведения для проверки · {result.facts.length}</summary>
      <p className="small muted">{states[result.status]}. Эти сведения не меняют карточку и календарь.</p>
      {result.facts.map((fact, i) => (
        <div key={i} style={{ overflowWrap: "anywhere" }}>
          <strong>{factLabels[fact.field] ?? fact.field}</strong> · {fact.value}
          <div className="small muted">
            {fact.method === "json_ld" ? "JSON-LD" : fact.method === "adapter" ? "Шаблон организатора" : fact.method === "pattern" ? "Дата из текста" : "ИИ"}
            {fact.page && entry.announcement?.document?.kind === "pdf" ? " · стр. " + fact.page : ""}
            {fact.path && fact.method === "json_ld" ? " · " + fact.path : ""}
          </div>
          {fact.quote !== fact.value && <p>«{fact.quote}»</p>}
        </div>
      ))}
      {result.rejected > 0 && <p>Отклонено фрагментов · {result.rejected}</p>}
    </details>
  );
}

export interface User {
  id: string;
  name: string;
  email: string;
  role: "admin" | "editor" | "member";
  csrf: string;
}
export interface Plan {
  event_id: string;
  decision: "saved" | "going" | "none";
  note: string;
  visibility: "private" | "team";
  revision: number;
}
export interface State {
  conflicts?: Pick<CalendarConflict, "eventA" | "eventB" | "status">[];
  planReminders?: Inbox;
  reminderDays?: number[];
  plans: Plan[];
  teamNotes: { event_id: string; name: string; note: string }[];
  telegram: {
    active: boolean;
    cities: string[];
    services: string[];
    topics: string[];
  } | null;
  devices: { name: string; last_seen: string | null }[];
  calendarStatus?: {
    asOf: string;
    results: { id: string; status: string; overlap: boolean }[];
  } | null;
}
export type EventDecision = {
  eventId: string;
  eventVersion: string;
  source: "public" | "internal" | "demo";
  status: "ready" | "pending" | "disputed" | "stale" | "cancelled" | "ended" | "demo";
  reason: string;
  calendar: "sync" | "hold" | "remove" | "skip";
  reminder: "scheduled" | "date_review" | "none";
};
type FieldCheck = {
  status: "confirmed" | "conflict" | "missing" | "unavailable";
  value?: string | { start: string; end: string };
  candidates?: { start: string; end: string }[];
  source?: string;
  reason?: string;
};
const fieldLabels = {
  description: "Краткое описание", date: "Дата проведения", city: "Город",
  registrationDeadline: "Дедлайн регистрации",
} as const;
export type LiveEntry = LocalEntry & { fieldChecks?: Partial<Record<keyof typeof fieldLabels, FieldCheck>>;
  eventDecision?: EventDecision; isInternal?: boolean; teamAttendance?: Attendance; teamTalks?: Talks; googlePlanSync?: GoogleSync; deadline?: Deadline | null; registryCountry?: string; revision: string; manualConfirmation?: { name: string; at: string } | null; aiDescription?: string; aiRefresh?: "pending" | "failed" | "ready" | "available"; aiDescriptionModel?: string; aiQuestion?: string; aiQuote?: string; aiStatus?: "disabled" | "no_source" | "rejected" | "pending" | "retry"; aiRetryAt?: string };
const message = (error: unknown) =>
  error instanceof Error ? error.message : "Не удалось выполнить действие";

export function Product() {
  const [user, setUser] = useState<User | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let alive = true;
    setError("");
    setLoaded(false);
    request<User>("auth/me")
      .then((value) => {
        if (alive) {
          setUser(value);
          setCsrf(value.csrf);
        }
      })
      .catch((error) => {
        if (alive && !(error instanceof ApiError && error.status === 401))
          setError(message(error));
      })
      .finally(() => {
        if (alive) setLoaded(true);
      });
    return () => {
      alive = false;
    };
  }, [retry]);
  if (!loaded)
    return (
      <div className="product-loading" role="status">
        Загрузка Media Intel…
      </div>
    );
  if (error)
    return (
      <div className="product-loading">
        <p role="alert">{error}</p>
        <button className="btn" onClick={() => setRetry(retry + 1)}>
          Повторить подключение
        </button>
      </div>
    );
  if (!user)
    return (
      <Auth
        onLogin={(value) => {
          setCsrf(value.csrf);
          setUser(value);
        }}
      />
    );
  return (
    <Workspace
      user={user}
      onLogout={() => {
        setUser(null);
        setCsrf("");
      }}
    />
  );
}

function Auth({ onLogin }: { onLogin: (user: User) => void }) {
  const hash = new URLSearchParams(window.location.hash.slice(1));
  const join = hash.get("join"),
    reset = hash.get("reset");
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [success, setSuccess] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const values = Object.fromEntries(new FormData(event.currentTarget));
    try {
      if (reset) {
        await request("auth/reset", {
          token: reset,
          password: values.password,
        });
        window.history.replaceState(null, "", "/");
        setSuccess("Пароль изменён. Войдите с новым паролем.");
      } else {
        if (join) {
          await request("auth/join", { ...values, token: join });
          window.history.replaceState(null, "", "/");
        }
        onLogin(
          await request<User>("auth/login", {
            email: values.email,
            password: values.password,
          }),
        );
      }
    } catch (error) {
      setError(message(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="product-auth">
      <div className="product-auth-intro">
        <span className="product-wordmark">MEDIA INTEL</span>
        <h1>
          Нужные события.
          <br />
          Понятный план.
        </h1>
        <p>
          Конференции и профессиональные ивенты с источниками, проверкой и вашим
          календарём.
        </p>
      </div>
      <form className="product-auth-form" onSubmit={submit}>
        <p className="eyebrow">Рабочее пространство команды</p>
        <h2>
          {reset
            ? "Новый пароль"
            : join
              ? "Присоединиться к команде"
              : "Вход в Media Intel"}
        </h2>
        {join && (
          <label>
            Имя
            <input name="name" autoComplete="name" maxLength={100} required />
          </label>
        )}
        {!reset && (
          <label>
            Email
            <input
              name="email"
              type="email"
              autoComplete="username"
              maxLength={254}
              required
            />
          </label>
        )}
        <label>
          Пароль
          <input
            name="password"
            type="password"
            autoComplete={join || reset ? "new-password" : "current-password"}
            minLength={join || reset ? 12 : 1}
            maxLength={128}
            required
          />
        </label>
        {error && (
          <p className="notice error" role="alert">
            {error}
          </p>
        )}
        {success && <p role="status">{success}</p>}
        <button className="btn primary" disabled={busy}>
          {busy
            ? "Подождите…"
            : reset
              ? "Сохранить пароль"
              : join
                ? "Создать аккаунт"
                : "Войти"}
        </button>
        <p className="small muted">
          Доступ по приглашению. Для подключения или восстановления пароля
          обратитесь к администратору команды.
        </p>
      </form>
    </div>
  );
}

type WorkspaceProps =
  | { user: User; onLogout: () => void; preview?: never }
  | { preview: LiveEntry[]; user?: never; onLogout?: never };

export function Workspace({ user, onLogout, preview }: WorkspaceProps) {
  const [view, setView] = useState<
    "conference" | "local" | "plan" | "settings" | "overview"
  >(
    !preview && new URLSearchParams(window.location.search).has("google")
      ? "settings"
      : "conference",
  );
  const [teamMembers, setTeamMembers] = useState<TeamMember[]>([]);
  const [periods, setPeriods] = useState<Periods>();
  const [importing, setImporting] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [entries, setEntries] = useState<LiveEntry[]>(preview ?? []),
    [state, setState] = useState<State | null>(null);
  const [area, setArea] = useState<Region | "all">("all");
  const [remote, setRemote] = useState(false);
  const [query, setQuery] = useState(""),
    [city, setCity] = useState("all"),
    [topic, setTopic] = useState("");
  const [mode, setMode] = useState<"list" | "calendar">("list");
  const [participation, setParticipation] = useState<"team" | "mine">("team");
  const [selected, setSelected] = useState<LiveEntry | null>(null);
  const [error, setError] = useState(""),
    [loading, setLoading] = useState(!preview),
    [updated, setUpdated] = useState("");
  const [onlineNow, setOnlineNow] = useState(navigator.onLine);
  async function refresh() {
    try {
      const [catalog, personal] = await Promise.all([
        request<{ entries: LiveEntry[]; publicationPeriods: Periods; teamMembers?: TeamMember[] }>("events"),
        request<State>("me/state"),
      ]);
      setEntries(catalog.entries);
      setPeriods(catalog.publicationPeriods);
      setTeamMembers(catalog.teamMembers ?? []);
      setState(personal);
      setUpdated(new Date().toLocaleTimeString("ru-RU"));
      setError("");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onLogout?.();
      else setError(message(error));
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    const connection = () => setOnlineNow(navigator.onLine);
    window.addEventListener("online", connection);
    window.addEventListener("offline", connection);
    return () => {
      window.removeEventListener("online", connection);
      window.removeEventListener("offline", connection);
    };
  }, []);
  useEffect(() => {
    if (preview || !onlineNow) return;
    void refresh();
    const timer = setInterval(() => {
      if (!document.hidden) void refresh();
    }, 5000);
    return () => clearInterval(timer);
  }, [onlineNow]);
  useEffect(() => {
    if (!selected) return;
    const close = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSelected(null);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [selected]);
  function navigate(value: typeof view) {
    window.scrollTo(0, 0);
    setMode("list");
    setView(value);
    setSelected(null);
    setQuery("");
    setTopic("");
    setArea("all");
    setRemote(false);
    setCity(value === "local" ? "moscow" : "all");
  }
  const planned = new Map(state?.plans.filter(p => p.decision === "going").map(p => [p.event_id,p.revision]));
  const busyKey = JSON.stringify(entries.filter(e => planned.has(e.id)).map(e =>
    [e.id, planned.get(e.id), e.start, e.end, e.allDay, e.status]));
  const googleBusy = useGoogleBusy(busyKey, !!user && onlineNow && planned.size > 0 && view !== "settings");
  const { badges, matches, unresolved } = useMemo(
    () => schedule(entries, state, selected?.id, googleBusy.data?.conflicts),
    [entries, state, selected, googleBusy.data],
  );
  const visible = entries
    .filter((entry) => {
      const plan = state?.plans.find((plan) => plan.event_id === entry.id);
      const attendance = entry.teamAttendance;
      const talks = entry.teamTalks?.talks ?? [];
      const inParticipation = participation === "team" && !preview
        ? (attendance && attendance.status !== "none") || talks.length > 0
        : (plan && plan.decision !== "none") || attendance?.assigned || talks.some(talk => talk.mine);
      return (
        (view === "plan"
          ? inParticipation
          : entry.service === view) &&
        (area === "all" || region(entry) === area) &&
        (!remote || online(entry)) &&
        (city === "all" || city === entry.city) &&
        (!topic || entry.topics.includes(topic)) &&
        (!query ||
          `${entry.title} ${entry.aiDescription ?? ""} ${entry.description ?? ""} ${entry.address} ${cityLabel(entry)} ${entry.country || entry.registryCountry || ""}`
            .toLocaleLowerCase()
            .includes(query.toLocaleLowerCase()))
      );
    })
    .sort(
      (a, b) =>
        (a.start ? Date.parse(a.start) : Infinity) -
          (b.start ? Date.parse(b.start) : Infinity) ||
        a.title.localeCompare(b.title),
    );
  return (
    <div className="product">
      <aside className="product-sidebar">
        <a className="product-wordmark" href="./">
          MEDIA INTEL
        </a>
        <Install />
        <p className="small muted">Мероприятия команды</p>
        <nav aria-label="Разделы рабочего сервиса">
          {(
            [
              ["overview", "Повестка"],
              ["conference", "Конференции"],
              ["local", "Ивенты"],
              ["plan", "Участие команды"],
              ["settings", "Настройки"],
            ] as const
          ).filter(([id]) => !preview || id === "conference" || id === "plan").map(([id, label]) => (
            <button
              key={id}
              aria-current={view === id ? "page" : undefined}
              onClick={() => navigate(id)}
            >
              <TabIcon id={id} />
              <span>{label}</span>
            </button>
          ))}
        </nav>
        {user && <div className="product-account">
          <strong>{user.name}</strong>
          <span className="small muted">
            {user.role === "admin"
              ? "Администратор"
              : user.role === "editor"
                ? "Редактор"
                : "Участник"}
          </span>
          <button
            className="btn"
            onClick={async () => {
              try {
                await request("auth/logout", {});
                onLogout();
              } catch (e) {
                setError(message(e));
              }
            }}
          >
            Выйти
          </button>
        </div>}
      </aside>
      <main className="product-main">
        {!onlineNow && <p role="status" className="offline-banner">Нет сети. Обновление и сохранение недоступны.</p>}
        {preview && <p className="notice">Демо · Реестр 2027 года. Даты и места предварительные. План доступен до обновления страницы. Публикации и синхронизация доступны в командном сервисе.</p>}
        {document.documentElement.dataset.environment === "test" && (
          <p className="notice">
            Тестовая среда · данные для проверки интерфейса
          </p>
        )}
        <header className="product-header">
          <div>
            <p className="eyebrow">Источники · проверка · планирование</p>
            <h1>
              {view === "conference"
                ? "Конференции"
                : view === "local"
                  ? "Ивенты рядом"
                  : view === "plan"
                    ? "Участие команды"
                    : view === "overview"
                      ? "Повестка"
                      : "Настройки"}
            </h1>
            <p className="muted">
              {view === "plan"
                ? "Выступления сотрудников, командные решения и личные мероприятия."
                : view === "settings"
                  ? "Подключения, календарь и управление командой."
                  : view === "overview"
                    ? "Ближайшие мероприятия и сроки регистрации."
                    : "События по вашим направлениям. Статус проверки виден в каждой карточке."}
            </p>
          </div>
          <div className="publication-actions">
            {user && user.role !== "member" && (view === "conference" || view === "local") &&
              <button className="btn" onClick={() => setImporting(true)}>Загрузить мероприятия</button>}
            {!preview && ["conference", "local", "overview"].includes(view) && (
              <button className="btn primary" disabled={!periods} onClick={() => setPublishing(true)}>
                Создать публикацию
              </button>
            )}
            <span className="small muted">{updated && `Обновлено в ${updated}`}</span>
          </div>
        </header>
        {error && (
          <div className="notice error" role="alert">
            {error}
            <button className="btn" onClick={() => void refresh()}>
              Повторить
            </button>
          </div>
        )}
        <div aria-live="polite">
          {!preview && state?.planReminders && view !== "settings" &&
            <PlanReminders inbox={state.planReminders} refresh={refresh} entries={entries} open={setSelected} />}
        </div>
        {!preview && state && <DeadlinePanel entries={entries} state={state}
          overview={view === "overview"} open={setSelected} />}
        {view === "overview" ? (
          <Overview
            entries={entries}
            onOpen={(id) =>
              setSelected(entries.find((entry) => entry.id === id) ?? null)
            }
          />
        ) : view === "settings" ? (
          <>
            {state?.planReminders && <PlanReminderSettings linked={!!state.telegram} inbox={state.planReminders} refresh={refresh} />}
            {state?.reminderDays && <ReminderSettings days={state.reminderDays} refresh={refresh} />}
            <Connections state={state} refresh={refresh} />
            {user && user.role !== "member" && (
              <Administration user={user} entries={entries} refresh={refresh} />
            )}
          </>
        ) : (
          <>
            {view === "plan" && !preview && <div className="row" role="group" aria-label="Чьё участие показать">
              <button className="btn" aria-pressed={participation === "team"} onClick={() => setParticipation("team")}>Команда</button>
              <button className="btn" aria-pressed={participation === "mine"} onClick={() => setParticipation("mine")}>Моё</button>
            </div>}
            <section className="product-filters" aria-label="Фильтры">
              <label className="product-search">
                Поиск
                <input
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Название, тема или место"
                />
              </label>
              <Filters results={visible.length}
                count={[area !== "all", city !== "all", topic, remote].filter(Boolean).length}
                reset={() => {
                  setArea("all");
                  setCity("all");
                  setTopic("");
                  setRemote(false);
                }}>
                <GeographyFilter value={area} change={setArea} />
                <label>
                  Город
                  <select
                    aria-label="Город"
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                  >
                    <option value="all">Все города</option>
                    {Object.entries(CITY_LABELS).filter(([id]) => id !== "online").map(([id, label]) => (
                      <option key={id} value={id}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Направление
                  <select
                    aria-label="Направление"
                    value={topic}
                    onChange={(e) => setTopic(e.target.value)}
                  >
                    <option value="">Все направления</option>
                    {TOPICS.map(([id, label]) => (
                      <option key={id} value={id}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="checkbox-label">
                  <input type="checkbox" checked={remote} onChange={e => setRemote(e.target.checked)} />
                  Можно онлайн
                </label>
              </Filters>
            </section>
            <div className="product-results">
              <span>{visible.length} мероприятий</span>
              <div className="row">
                <button
                  className="btn"
                  aria-pressed={mode === "list"}
                  onClick={() => setMode("list")}
                >
                  Список
                </button>
                <button
                  className="btn"
                  aria-pressed={mode === "calendar"}
                  onClick={() => setMode("calendar")}
                >
                  Календарь
                </button>
              </div>
            </div>
            {view === "plan" && participation === "mine" && <GoogleBusy {...googleBusy} />}
            {view === "plan" && participation === "mine" && unresolved > 0 && (
              <p className="notice" role="status">
                Проверьте расписание. Совпадений в личном плане по всем разделам без фильтров — {unresolved}.
                Откройте отмеченное событие и сохраните решение.
              </p>
            )}
            {loading ? (
              <p role="status">Загрузка мероприятий…</p>
            ) : visible.length === 0 ? (
              <div className="product-empty">
                <h2>{view === "plan" ? "В этой подборке пока нет мероприятий" : "Пока нет подходящих событий"}</h2>
                <p>
                  {view === "plan" ? "Снимите фильтры или добавьте мероприятие из каталога." :
                    "Измените фильтры. Новые анонсы появятся после обработки подключённых источников."}
                </p>
              </div>
            ) : mode === "calendar" ? (
              <Calendar badges={badges} entries={visible} open={setSelected} />
            ) : (
              <div className="product-events">
                {visible.map((entry) => {
                  const plan = state?.plans.find(
                    (plan) => plan.event_id === entry.id,
                  );
                  return (
                    <button
                      key={entry.id}
                      className="product-event" data-team-status={entry.teamAttendance?.status} data-area={region(entry)}
                      onClick={() => setSelected(entry)}
                    >
                      <div className="product-event-date">
                        {entry.start
                          ? new Date(entry.start).toLocaleDateString("ru-RU", {
                              day: "numeric",
                              month: "short",
                              timeZone: entry.eventZone || "Europe/Moscow",
                            })
                          : "Дата уточняется"}
                      </div>
                      <div>
                        <span className="small muted">
                          {EVENT_TYPES[entry.eventType] ?? entry.eventType} ·{" "}
                          {CITY_LABELS[
                            entry.city as keyof typeof CITY_LABELS
                          ] ??
                            entry.cityLabel ??
                            "Город уточняется"}
                        </span>
                        <GeographyBadge entry={entry} />
                        <h2>{entry.title}</h2>
                        <p className="muted small">{entryWhen(entry)}</p>
                        <DeadlineBadge entry={entry} />
                        <Badge counts={badges.get(entry.id)} />
                        <EventSummary entry={entry} />
                        <TeamBadge value={entry.teamAttendance} />
                        {entry.status !== "cancelled" && <TalksBadge value={entry.teamTalks} />}
                        {view === "plan" && !!entry.teamTalks?.talks.length && <p className="small">
                          {[...new Set(entry.teamTalks.talks.map(talk => talk.employeeName))].join(", ")}
                        </p>}
                        {plan?.decision === "going" && (
                          <span className="product-tag">В личном плане</span>
                        )}
                        {plan?.decision === "saved" && (
                          <span className="product-tag">В личном плане</span>
                        )}
                      </div>
                      <span
                        className={`product-verification ${entry.verificationStatus === "verified" ? "verified" : ""}`}
                      >
                        {entry.status === "cancelled" ? "Отменено" : entry.isInternal ? "Внутренний документ" : entry.manualConfirmation && entry.verificationStatus !== "cancelled"
                          ? "Подтверждено вручную"
                          : entry.verificationStatus === "verified"
                          ? "Проверено"
                          : entry.verificationStatus === "disputed"
                            ? "Есть расхождения"
                          : entry.verificationStatus === "cancelled"
                            ? "Отменено"
                            : entry.verificationStatus === "stale"
                              ? "Нужна перепроверка"
                              : entry.editionId && !entry.start && !entry.registryDate && entry.status === "pending"
                                ? "Ожидаем анонс"
                                : "Требует проверки"}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </>
        )}
      </main>
      {user && user.role !== "member" && <ImportDialog open={importing} refresh={refresh} close={() => setImporting(false)}
        onInternalImport={hasTalks => { navigate(hasTalks ? "overview" : "local"); setCity("all"); }} />}
      {publishing && periods && (
        <Publication entries={entries} periods={periods} initial={view === "local" ? "local" : "conference"}
          close={() => setPublishing(false)} />
      )}
      {selected && (
        <EventDialog
          members={teamMembers}
          canConfirm={user?.role === "admin" || user?.role === "editor"}
          warnGoogle={() => setError("План сохранён. Google не ответил, проверьте занятость во вкладке «Моё» раздела «Участие команды».")}
          matches={matches}
          savePreview={preview ? (plan, choice, prompt) => setState(previous => {
            const removed = new Set(choice === "replace" ? prompt?.conflicts.flatMap(c =>
              [c.eventA,c.eventB].filter(id => id !== plan.event_id)) : []);
            if (plan.decision !== "going") removed.add(plan.event_id);
            return {
              teamNotes: [], telegram: null, devices: [],
              plans: [...(previous?.plans ?? []).filter(p => p.event_id !== plan.event_id && !removed.has(p.event_id)), plan],
              conflicts: [
                ...(previous?.conflicts ?? []).filter(c => !removed.has(c.eventA) && !removed.has(c.eventB)),
                ...(choice === "keep" ? prompt?.conflicts.map(c => ({ eventA:c.eventA, eventB:c.eventB, status:"accepted" as const })) ?? [] : []),
              ],
            };
          }) : undefined}
          entry={entries.find(e => e.id === selected.id) ?? selected}
          plan={state?.plans.find((p) => p.event_id === selected.id)}
          teamNotes={
            state?.teamNotes.filter((n) => n.event_id === selected.id) ?? []
          }
          close={() => setSelected(null)}
          refresh={refresh}
        />
      )}
    </div>
  );
}

function Calendar({
  badges,
  entries,
  open,
}: {
  entries: LiveEntry[];
  badges: ReturnType<typeof schedule>["badges"];
  open: (entry: LiveEntry) => void;
}) {
  const [month, setMonth] = useState(() => {
    const first = entries.find(e => e.start)?.start;
    const date = first ? new Date(first.slice(0, 7) + "-01T12:00") : new Date();
    return new Date(date.getFullYear(), date.getMonth(), 1);
  });
  const year = month.getFullYear(),
    number = month.getMonth();
  const offset = (new Date(year, number, 1).getDay() + 6) % 7;
  const length = new Date(year, number + 1, 0).getDate();
  const dates = entries.flatMap(entry => {
    if (!entry.start || !entry.end) return [];
    const formatter = new Intl.DateTimeFormat("sv-SE", { timeZone: entry.eventZone || "Europe/Moscow" });
    return [{
      entry,
      start: formatter.format(new Date(entry.start)),
      end: formatter.format(new Date(Date.parse(entry.end) - 1)),
    }];
  });
  return (
    <section aria-label="Календарь мероприятий">
      <div className="product-results">
        <h2>
          {month.toLocaleDateString("ru-RU", {
            month: "long",
            year: "numeric",
          })}
        </h2>
        <div className="row">
          <button
            className="btn"
            onClick={() => setMonth(new Date(year, number - 1, 1))}
          >
            Предыдущий месяц
          </button>
          <button
            className="btn"
            onClick={() => setMonth(new Date(year, number + 1, 1))}
          >
            Следующий месяц
          </button>
        </div>
      </div>
      <div className="product-calendar">
        {["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map((day) => (
          <strong key={day}>{day}</strong>
        ))}
        {Array.from({ length: offset }, (_, i) => (
          <div key={"blank" + i} />
        ))}
        {Array.from({ length }, (_, i) => {
          const key = `${year}-${String(number + 1).padStart(2, "0")}-${String(i + 1).padStart(2, "0")}`;
          const day = dates.filter(d => d.start <= key && d.end >= key).map(d => d.entry);
          return (
            <div className="product-calendar-day" data-empty={!day.length} key={key}>
              <span>{i + 1}<span className="day-label"> · {new Date(year, number, i + 1)
                .toLocaleDateString("ru-RU", { weekday: "long" })}</span></span>
              {day.map((entry) => (
                <button key={entry.id} data-team-status={entry.teamAttendance?.status} data-area={region(entry)} onClick={() => open(entry)}>
                  <GeographyBadge entry={entry} />
                  {entry.title}
                  <TeamBadge value={entry.teamAttendance} />
                  {entry.status !== "cancelled" && <TalksBadge value={entry.teamTalks} />}
                  <Badge counts={badges.get(entry.id)} />
                </button>
              ))}
            </div>
          );
        })}
        <p className="empty-month">В этом месяце событий нет.</p>
      </div>
      <p className="small muted">
        Без точной даты: {entries.filter((e) => !e.start).length}. Эти события
        доступны в списке. Даты указаны по местному времени мероприятия.
      </p>
    </section>
  );
}

function EventDialog({
  members,
  warnGoogle,
  matches,
  savePreview,
  canConfirm,
  entry,
  plan,
  teamNotes,
  close,
  refresh,
}: {
  entry: LiveEntry;
  canConfirm: boolean;
  members: TeamMember[];
  warnGoogle: () => void;
  matches: ReturnType<typeof schedule>["matches"];
  savePreview?: (plan: Plan, choice?: Choice, prompt?: Prompt) => void;
  plan?: Plan;
  teamNotes: State["teamNotes"];
  close: () => void;
  refresh: () => Promise<void>;
}) {
  const [briefError, setBriefError] = useState("");
  const [note, setNote] = useState(plan?.note ?? ""),
    [decision] = useState<Plan["decision"]>(plan?.decision && plan.decision !== "none" ? plan.decision : "saved");
  const [visibility, setVisibility] = useState(plan?.visibility ?? "private");
  const [baseRevision] = useState(plan?.revision ?? 0);
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const dialog = document.getElementById("event-dialog") as HTMLDialogElement;
    dialog.showModal();
    const cancel = (event: Event) => {
      event.preventDefault();
      close();
    };
    dialog.addEventListener("cancel", cancel);
    return () => {
      dialog.removeEventListener("cancel", cancel);
      dialog.close();
      previous?.focus();
    };
  }, []);
  const [prompt, setPrompt] = useState<Prompt>();
  async function save(choice?: Choice, newDecision = decision) {
    const next = choice === "saved" ? "saved" : newDecision;
    setBusy(true);
    setError("");
    try {
      if (savePreview) {
        const conflicts = matches.filter(m => m.planned && !m.accepted);
        if (next === "going" && !choice && conflicts.length) {
          setPrompt({ token: "", conflicts });
          return;
        }
        savePreview({ event_id: entry.id, decision: next, note, visibility: "private", revision: baseRevision + 1 }, choice, prompt);
        close();
        return;
      }
      const saved = await request<{ googleCheck?: string }>(
        "me/plans/" + encodeURIComponent(entry.id),
        { decision: next, note, visibility, revision: baseRevision,
          resolution: next === "going" ? choice : undefined, conflictToken: prompt?.token },
        "PUT", 20000,
      );
      await refresh();
      if (saved.googleCheck === "unavailable") warnGoogle();
      close();
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && error.detail &&
          typeof error.detail === "object" && "code" in error.detail && error.detail.code === "schedule_conflict") {
        setPrompt(error.detail as unknown as Prompt);
        return;
      }
      setError(message(error));
    } finally {
      setBusy(false);
    }
  }
  const safe = (url: string) => {
    try {
      return new URL(url).protocol === "https:";
    } catch {
      return false;
    }
  };
  return (
    <dialog
      id="event-dialog"
      className="product-dialog"
      aria-labelledby="event-title"
    >
      <div className="product-dialog-top">
        <span className="eyebrow">Карточка мероприятия</span>
        <button className="btn" onClick={close}>
          Закрыть
        </button>
      </div>
      <GeographyBadge entry={entry} />
      <h2 id="event-title">{entry.title}</h2>
      <DeadlineBadge entry={entry} detail />
      <ScheduleDetails matches={matches} />
      <p>{entry.eventDecision?.status === "disputed" && "Последняя известная дата: "}{entryWhen(entry)}</p>
      <p>{[entry.country, cityLabel(entry), entry.address].filter(Boolean).join(" · ")}</p>
      {!entry.country && entry.registryCountry && <p className="small muted">Страна по реестру · {entry.registryCountry}</p>}
      {entry.organizer && <p>Организатор · {entry.organizer}</p>}
      {entry.attendanceMode && <p>Участие · {({offline: "Очно", online: "Онлайн", hybrid: "Очно и онлайн"})[entry.attendanceMode]}</p>}
      <p className="notice">
        {entry.eventDecision?.reason || entry.verificationReason || "Требуется проверка"}
        {entry.checkedAt &&
          ` · ${new Date(entry.checkedAt).toLocaleString("ru-RU")}`}
      </p>
      {entry.aiStatus && (
        <p className="small muted" role="status">
          {({
            disabled: "ИИ отключён.",
            no_source: "В проверенном анонсе не хватает сведений для краткой справки.",
            rejected: "Справка не прошла проверку по источнику. Показываем только данные карточки.",
            pending: "Готовим справку по анонсу организатора.",
            retry: "Справка пока недоступна. Сервис повторит запрос автоматически.",
          })[entry.aiStatus]}
          {entry.aiRetryAt && ` Следующая попытка после ${new Date(entry.aiRetryAt).toLocaleString("ru-RU")}.`}
        </p>
      )}
      {entry.aiDescription && (
        <section className="notice">
          <strong>ИИ-справка</strong>
          <p>{entry.aiDescription}</p>
          {entry.aiQuestion && <p><strong>Обсудить в команде</strong> · {entry.aiQuestion}</p>}
          <details>
            <summary>На чём основана справка</summary>
            {entry.aiQuote && <blockquote>{entry.aiQuote}</blockquote>}
            <p className="small muted">Модель · {entry.aiDescriptionModel}</p>
          </details>
        </section>
      )}
      {!entry.aiDescription && <EventSummary entry={entry} />}
      {entry.description && (entry.aiDescription || entry.description.length > 350 || ["cancelled", "disputed"].includes(entry.status)) && (
        <details><summary>{entry.sourceOfficial ? "Описание организатора" : "Описание из реестра"}</summary><p>{entry.description}</p></details>
      )}
      {canConfirm && entry.aiRefresh && <div>
        <button className="btn" type="button" disabled={busy || entry.aiRefresh === "pending"}
          onClick={async () => {
            setBusy(true);
            setBriefError("");
            try {
              await request("events/" + encodeURIComponent(entry.id) + "/brief", {revision: entry.revision});
              await refresh();
            } catch (e) { setBriefError(message(e)); } finally { setBusy(false); }
          }}>
          {entry.aiRefresh === "pending" ? "Справка в очереди…" : "Обновить ИИ-справку"}
        </button>
        {entry.aiRefresh === "failed" && <p role="status">Новый текст не прошёл проверку или недоступен.</p>}
        {briefError && <p role="alert">{briefError}</p>}
      </div>}
      {entry.fieldChecks && <details open={entry.verificationStatus !== "verified"}>
        <summary>Проверка данных по источникам</summary>
        <dl>{(Object.keys(fieldLabels) as (keyof typeof fieldLabels)[]).map(key => {
          const item = entry.fieldChecks?.[key];
          if (!item) return null;
          const span = ({ start, end }: { start: string; end: string }) =>
            start === end ? start : `${start} — ${end}`;
          const value = typeof item.value === "string" ? item.value : item.value && span(item.value);
          return <div key={key}><dt><strong>{fieldLabels[key]}</strong></dt>
            <dd>{value || item.reason}{item.candidates?.length ? " " + item.candidates.map(span).join(", ") : ""}
              {item.source?.startsWith("https://") && <> · <a href={item.source} target="_blank" rel="noreferrer">Источник</a></>}
            </dd>
          </div>;
        })}</dl>
      </details>}
      {entry.verificationIssues && entry.verificationIssues.length > 0 &&
        ["pending", "disputed"].includes(entry.verificationStatus || "") && (
        <details>
          <summary>Причины проверки · {entry.verificationIssues.length}</summary>
          <ul>{entry.verificationIssues.map(issue => <li key={issue}>{issue}</li>)}</ul>
        </details>
      )}
      {entry.manualConfirmation && <p className="notice">Подтверждено вручную · {entry.manualConfirmation.name} · {new Date(entry.manualConfirmation.at).toLocaleString("ru-RU")}</p>}
      {canConfirm && !entry.isInternal && <button className="btn" disabled={busy} onClick={async () => {
        setBusy(true); setError("");
        try {
          await request("events/" + encodeURIComponent(entry.id) + "/confirmation", {revision: entry.revision, confirmed: !entry.manualConfirmation}, "PUT");
          await refresh();
        } catch (e) { setError(message(e)); } finally { setBusy(false); }
      }}>{entry.manualConfirmation ? "Снять ручное подтверждение" : "Подтвердить вручную"}</button>}
      {entry.resolution && (
        <details>
          <summary>{entry.resolution.state === "resolved" ? "Как уточнили даты" : "Сравнить страницы"}</summary>
          <Comparison report={entry.resolution} />
        </details>
      )}
      {entry.announcement && (
        <details>
          <summary>Поиск анонса · {new Date(entry.announcement.checkedAt).toLocaleDateString("ru-RU")}</summary>
          {entry.announcement.url && safe(entry.announcement.url) ? (
            <p><a href={entry.announcement.url} target="_blank" rel="noreferrer">
              Найдена страница для проверки
            </a></p>
          ) : (
            <p>{discoveryReasons[entry.announcement.reason] ??
              (entry.announcement.reason.startsWith("http_")
                ? "Сайт вернул HTTP " + entry.announcement.reason.slice(5)
                : "Выпуск пока не найден")}</p>
          )}
          {entry.announcement.budget && (
            <p>Проверено ссылок · {entry.announcement.attempted ?? 0} из {entry.announcement.budget}
              {entry.announcement.depthLimit && " · Глубина до " + entry.announcement.depthLimit}
            </p>
          )}
          {entry.announcement.document && (
            <p className="small muted">
              Снимок · {entry.announcement.document.kind === "pdf" ? "PDF" :
                entry.announcement.document.renderedId ? "Страница с JavaScript" : "HTML"}
              {" · "}{new Date(entry.announcement.document.observedAt).toLocaleString("ru-RU")}
              {entry.announcement.document.changed === true && " · Содержимое изменилось"}
              {entry.announcement.document.changed === false && " · Без изменений"}
            </p>
          )}
          {!entry.announcement.document && entry.announcement.lastDocument && (
            <p>Последний успешный сбор · {new Date(entry.announcement.lastDocument.observedAt).toLocaleDateString("ru-RU")}</p>
          )}
          {entry.announcement.reviewDomains?.length ? (
            <p>Домены для проверки · {entry.announcement.reviewDomains.join(", ")}</p>
          ) : null}
          {entry.announcement.search === "limit" && <p>Лимит внешнего поиска исчерпан</p>}
          {entry.announcement.search === "error" && <p>Внешний поиск недоступен</p>}
        </details>
      )}
      <ExtractionDetails entry={entry} />
      {!savePreview && <EntryHistory key={entry.revision} id={entry.id} />}
      <div className="row">
        {safe(entry.sourceUrl) && (
          <a
            className="btn"
            href={entry.sourceUrl}
            target="_blank"
            rel="noreferrer"
          >
            {entry.isInternal ? "Внутренняя ссылка" : "Первоисточник"}
          </a>
        )}
        {safe(entry.registrationUrl) && (
          <a
            className="btn"
            href={entry.registrationUrl}
            target="_blank"
            rel="noreferrer"
          >
            Регистрация
          </a>
        )}
      </div>
      {!savePreview && <details>
        <summary>Подтверждения из источника</summary>
        {Object.entries(entry.evidence)
          .filter(([key]) => ["date", "location", "status"].includes(key))
          .map(
            ([key, value]) =>
              value && (
                <blockquote key={key} className="product-evidence">
                  <span className="small muted">
                    {key === "date"
                      ? "Дата из источника"
                      : key === "location"
                        ? "Место из источника"
                        : "Статус из источника"}
                  </span>
                  <p>{value}</p>
                </blockquote>
              ),
          )}
      </details>}
      {entry.isInternal && canConfirm && entry.status !== "cancelled" && <InternalSchedule entry={entry} refresh={refresh} />}
      {entry.teamAttendance && <TeamAttendance eventId={entry.id} value={entry.teamAttendance}
        members={members} editable={canConfirm && entry.status !== "cancelled"}
        google={entry.googlePlanSync} refresh={refresh} />}
      {entry.teamTalks && <TeamTalks key={entry.id} eventId={entry.id} value={entry.teamTalks}
        members={members} editable={canConfirm && entry.status !== "cancelled" && !entry.isDemo}
        zone={entry.eventZone} refresh={refresh} />}
      <form onSubmit={event => { event.preventDefault(); if (!prompt && !busy && entry.status !== "cancelled") void save(); }}>
        <h3>Личный план</h3>
        {plan?.decision && plan.decision !== "none" && <p>В личном плане</p>}
        <label>
          Заметка
          <textarea
            aria-label="Заметка"
            maxLength={4000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            rows={4}
          />
        </label>
        {!savePreview && <label>
          Видимость заметки
          <select
            aria-label="Видимость заметки"
            value={visibility}
            onChange={(e) =>
              setVisibility(e.target.value as Plan["visibility"])
            }
          >
            <option value="private">Только мне</option>
            <option value="team">Команде</option>
          </select>
        </label>}
        {error && (
          <p className="notice error" role="alert">
            {error} Текст оставлен в форме.
          </p>
        )}
        {entry.status === "cancelled" ? null : prompt ? <Resolve prompt={prompt} busy={busy} choose={save} back={() => setPrompt(undefined)} /> :
          <button className="btn primary" disabled={busy}>
            {busy ? "Сохранение…" : plan?.decision && plan.decision !== "none" ? "Сохранить заметку" : "Добавить в план"}
          </button>}
        {plan?.decision && plan.decision !== "none" && <button type="button" className="btn" disabled={busy || !!prompt}
          onClick={() => void save(undefined, "none")}>Убрать из плана</button>}
      </form>
      {teamNotes.length > 0 && (
        <section>
          <h3>Заметки команды</h3>
          {teamNotes.map((note, i) => (
            <blockquote key={i}>
              <strong>{note.name}</strong>
              <p>{note.note}</p>
            </blockquote>
          ))}
        </section>
      )}
    </dialog>
  );
}
