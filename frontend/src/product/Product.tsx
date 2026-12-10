import { useEffect, useState, type FormEvent } from "react";
import type { LocalEntry } from "../domain/local-events";
import {
  CITY_LABELS,
  TOPICS,
  entryWhen,
  EVENT_TYPES,
} from "../domain/local-events";
import { ApiError, request, setCsrf } from "./api";
import { Overview } from "./Overview";
import { Connections } from "./Connections";
import { Administration } from "./Administration";
import "./product.css";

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
export type LiveEntry = LocalEntry & { revision: string; aiDescription?: string; aiDescriptionModel?: string };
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

function Workspace({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [view, setView] = useState<
    "conference" | "local" | "plan" | "settings" | "overview"
  >(
    new URLSearchParams(window.location.search).has("google")
      ? "settings"
      : "conference",
  );
  const [entries, setEntries] = useState<LiveEntry[]>([]),
    [state, setState] = useState<State | null>(null);
  const [query, setQuery] = useState(""),
    [city, setCity] = useState("all"),
    [topic, setTopic] = useState("");
  const [onlyVerified, setOnlyVerified] = useState(false),
    [mode, setMode] = useState<"list" | "calendar">("list");
  const [selected, setSelected] = useState<LiveEntry | null>(null);
  const [error, setError] = useState(""),
    [loading, setLoading] = useState(true),
    [updated, setUpdated] = useState("");
  async function refresh() {
    try {
      const [catalog, personal] = await Promise.all([
        request<{ entries: LiveEntry[] }>("events"),
        request<State>("me/state"),
      ]);
      setEntries(catalog.entries);
      setState(personal);
      setUpdated(new Date().toLocaleTimeString("ru-RU"));
      setError("");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onLogout();
      else setError(message(error));
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => {
      if (!document.hidden) void refresh();
    }, 5000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (!selected) return;
    const close = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSelected(null);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [selected]);
  function navigate(value: typeof view) {
    setView(value);
    setSelected(null);
    setQuery("");
    setTopic("");
    setCity(value === "local" ? "moscow" : "all");
    setOnlyVerified(value === "local");
  }
  const visible = entries
    .filter((entry) => {
      const plan = state?.plans.find((plan) => plan.event_id === entry.id);
      return (
        (view === "plan"
          ? plan && plan.decision !== "none"
          : entry.service === view) &&
        (city === "all" || city === entry.city) &&
        (!topic || entry.topics.includes(topic)) &&
        (!onlyVerified || entry.verificationStatus === "verified") &&
        (!query ||
          `${entry.title} ${entry.description ?? ""} ${entry.address}`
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
        <a className="product-wordmark" href="/">
          MEDIA INTEL
        </a>
        <p className="small muted">Мероприятия команды</p>
        <nav aria-label="Разделы рабочего сервиса">
          {(
            [
              ["overview", "Обзор"],
              ["conference", "Конференции"],
              ["local", "Ивенты"],
              ["plan", "Мой план"],
              ["settings", "Настройки"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              aria-current={view === id ? "page" : undefined}
              onClick={() => navigate(id)}
            >
              {label}
            </button>
          ))}
        </nav>
        <div className="product-account">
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
        </div>
      </aside>
      <main className="product-main">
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
                    ? "Мой план"
                    : view === "overview"
                      ? "Обзор мероприятий"
                      : "Настройки"}
            </h1>
            <p className="muted">
              {view === "plan"
                ? "Сохранённые мероприятия и ваше участие."
                : view === "settings"
                  ? "Подключения, календарь и управление командой."
                  : view === "overview"
                    ? "Ближайшие мероприятия и готовое сообщение для команды."
                    : "События по вашим направлениям. Статус проверки виден в каждой карточке."}
            </p>
          </div>
          <div className="small muted">
            {updated && `Обновлено в ${updated}`}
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
        {view === "overview" ? (
          <Overview
            onOpen={(id) =>
              setSelected(entries.find((entry) => entry.id === id) ?? null)
            }
          />
        ) : view === "settings" ? (
          <>
            <Connections state={state} refresh={refresh} />
            {user.role !== "member" && (
              <Administration user={user} entries={entries} refresh={refresh} />
            )}
          </>
        ) : (
          <>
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
              <label>
                Город
                <select
                  aria-label="Город"
                  value={city}
                  onChange={(e) => setCity(e.target.value)}
                >
                  <option value="all">Все города</option>
                  {Object.entries(CITY_LABELS).map(([id, label]) => (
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
                <input
                  type="checkbox"
                  checked={onlyVerified}
                  onChange={(e) => setOnlyVerified(e.target.checked)}
                />
                Проверенные
              </label>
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
            {loading ? (
              <p role="status">Загрузка мероприятий…</p>
            ) : visible.length === 0 ? (
              <div className="product-empty">
                <h2>Пока нет подходящих событий</h2>
                <p>
                  Измените фильтры. Новые анонсы появятся после обработки
                  подключённых источников.
                </p>
              </div>
            ) : mode === "calendar" ? (
              <Calendar entries={visible} open={setSelected} />
            ) : (
              <div className="product-events">
                {visible.map((entry) => {
                  const plan = state?.plans.find(
                    (plan) => plan.event_id === entry.id,
                  );
                  return (
                    <button
                      key={entry.id}
                      className="product-event"
                      onClick={() => setSelected(entry)}
                    >
                      <div className="product-event-date">
                        {entry.start
                          ? new Date(entry.start).toLocaleDateString("ru-RU", {
                              day: "numeric",
                              month: "short",
                              timeZone: "Europe/Moscow",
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
                        <h2>{entry.title}</h2>
                        <p className="muted small">{entryWhen(entry)}</p>
                        {plan?.decision === "going" && (
                          <span className="product-tag">Планирую участие</span>
                        )}
                        {plan?.decision === "saved" && (
                          <span className="product-tag">Сохранено</span>
                        )}
                      </div>
                      <span
                        className={`product-verification ${entry.verificationStatus === "verified" ? "verified" : ""}`}
                      >
                        {entry.verificationStatus === "verified"
                          ? "Проверено"
                          : entry.verificationStatus === "cancelled"
                            ? "Отменено"
                            : entry.verificationStatus === "stale"
                              ? "Нужна перепроверка"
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
      {selected && (
        <EventDialog
          entry={selected}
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
  entries,
  open,
}: {
  entries: LiveEntry[];
  open: (entry: LiveEntry) => void;
}) {
  const [month, setMonth] = useState(() => {
    const date = new Date();
    return new Date(date.getFullYear(), date.getMonth(), 1);
  });
  const year = month.getFullYear(),
    number = month.getMonth();
  const offset = (new Date(year, number, 1).getDay() + 6) % 7;
  const length = new Date(year, number + 1, 0).getDate();
  const dateKey = (date: Date) =>
    new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Moscow" }).format(
      date,
    );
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
          const day = entries.filter(
            (entry) =>
              entry.start &&
              entry.end &&
              dateKey(new Date(entry.start)) <= key &&
              dateKey(new Date(Date.parse(entry.end) - 1)) >= key,
          );
          return (
            <div className="product-calendar-day" key={key}>
              <span>{i + 1}</span>
              {day.map((entry) => (
                <button key={entry.id} onClick={() => open(entry)}>
                  {entry.title}
                </button>
              ))}
            </div>
          );
        })}
      </div>
      <p className="small muted">
        Без точной даты: {entries.filter((e) => !e.start).length}. Эти события
        доступны в списке. Время календаря — Москва.
      </p>
    </section>
  );
}

function EventDialog({
  entry,
  plan,
  teamNotes,
  close,
  refresh,
}: {
  entry: LiveEntry;
  plan?: Plan;
  teamNotes: State["teamNotes"];
  close: () => void;
  refresh: () => Promise<void>;
}) {
  const [note, setNote] = useState(plan?.note ?? ""),
    [decision, setDecision] = useState<Plan["decision"]>(
      plan?.decision ?? "saved",
    );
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
  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await request(
        "me/plans/" + encodeURIComponent(entry.id),
        { decision, note, visibility, revision: baseRevision },
        "PUT",
      );
      await refresh();
      close();
    } catch (error) {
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
      <h2 id="event-title">{entry.title}</h2>
      <p>{entryWhen(entry)}</p>
      <p>{entry.address || "Место уточняется"}</p>
      <p className="notice">
        {entry.verificationReason || "Требуется проверка"}
        {entry.checkedAt &&
          ` · ${new Date(entry.checkedAt).toLocaleString("ru-RU")}`}
      </p>
      {entry.aiDescription && <><p className="small muted">Кратко от ИИ · {entry.aiDescriptionModel}</p><p>{entry.aiDescription}</p></>}
      {entry.description && <details><summary>Описание из первоисточника</summary><p>{entry.description}</p></details>}
      <div className="row">
        {safe(entry.sourceUrl) && (
          <a
            className="btn"
            href={entry.sourceUrl}
            target="_blank"
            rel="noreferrer"
          >
            Первоисточник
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
      <details>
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
      </details>
      <form onSubmit={save}>
        <h3>Мой план</h3>
        <label>
          Решение
          <select
            aria-label="Решение"
            value={decision}
            onChange={(e) => setDecision(e.target.value as Plan["decision"])}
          >
            <option value="saved">Сохранить на потом</option>
            <option value="going">Планирую участие</option>
            <option value="none">Убрать из плана</option>
          </select>
        </label>
        <p className="small muted">
          В календарное подключение попадает запланированное участие с
          подтверждёнными сведениями.
        </p>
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
        <label>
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
        </label>
        {error && (
          <p className="notice error" role="alert">
            {error} Текст оставлен в форме.
          </p>
        )}
        <button className="btn primary" disabled={busy}>
          {busy ? "Сохранение…" : "Сохранить"}
        </button>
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
