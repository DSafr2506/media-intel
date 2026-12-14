import { GeographyBadge } from "./Geography";
import { useEffect, useRef, useState } from "react";
import { request } from "./api";
import type { LiveEntry } from "./Product";
import { CITY_LABELS, TOPICS, entryWhen } from "../domain/local-events";

type Preferences = { cities: string[]; topics: string[]; revision: number };
type AutoDraft = {
  status: string;
  parts?: string[];
  asOf?: string;
  model?: string;
  reviewRequired?: boolean;
  count?: number;
  summaryCount?: number;
  start?: string;
  end?: string;
};
type Digest = {
  year: number;
  discovery?: { state: string; total: number; completed: number; found: number };
  aiAvailable?: boolean;
  aiDraft?: AutoDraft;
  aiWeek?: AutoDraft;
  preferences: Preferences;
  asOf: string;
  conferenceStart: string;
  conferenceEnd: string;
  eventStart: string;
  eventEnd: string;
  conferences: LiveEntry[];
  events: LiveEntry[];
  heldCount: number;
  undatedCount: number;
  parts: string[];
};
const toggle = (values: string[], id: string) =>
  values.includes(id) ? values.filter((v) => v !== id) : [...values, id];
const date = (value: string) => value.split("-").reverse().join(".");

export function Overview({ onOpen }: { onOpen: (id: string) => void }) {
  const [collectionMessage, setCollectionMessage] = useState("");
  const [data, setData] = useState<Digest | null>(null);
  const [draft, setDraft] = useState<Preferences | null>(null);
  const initialized = useRef(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [feed, setFeed] = useState("");
  const [copied, setCopied] = useState<number | null>(null);
  useEffect(() => {
    let alive = true;
    async function refresh() {
      try {
        const value = await request<Digest>("me/overview");
        if (!alive) return;
        setData(value);
        if (value.discovery?.state === "done") setCollectionMessage("");
        if (!initialized.current) {
          setDraft(value.preferences);
          initialized.current = true;
        }
        setError("");
      } catch (e) {
        if (alive)
          setError(e instanceof Error ? e.message : "Обзор недоступен");
      }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 60000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "Не удалось выполнить действие",
      );
    } finally {
      setBusy(false);
    }
  }
  if (!data || !draft)
    return <div role="status">{error || "Собираем обзор…"}</div>;
  const parts = data.aiDraft?.parts ?? data.parts;
  const dirty = JSON.stringify(draft) !== JSON.stringify(data.preferences);
  return (
    <div className="product-settings">
      <p className="notice">Только мероприятия {data.year} года, которые ещё не завершились. Подборки ограничены концом года.</p>
      <section className="product-panel">
        <h2>Обновление мероприятий</h2>
        <p>
          Автоматический сбор — раз в неделю по выходным. Вне расписания можно
          запустить его вручную.
        </p>
        <button
          className="btn primary"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              const result = await request<{ message: string }>(
                "me/collection",
                {},
              );
              setCollectionMessage(result.message);
            })
          }
        >
          Обновить мероприятия
        </button>
        {collectionMessage ? <p role="status">{collectionMessage}</p> :
          data.discovery?.total ? (
            <p role="status">
              Поиск анонсов · {data.discovery.completed} из {data.discovery.total} выпусков.
              Страниц для проверки найдено — {data.discovery.found}.
            </p>
          ) : null}
      </section>
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      <section className="product-panel">
        <h2>Что включать в обзор</h2>
        <p>
          Только проверенные мероприятия. Конференции — во всех локациях, ивенты
          — в выбранных городах. Обзор обновляется каждую минуту.
        </p>
        <fieldset>
          <legend>Локации ивентов</legend>
          {[
            ["moscow", "Москва"],
            ["spb", "Санкт-Петербург"],
            ["online", "Онлайн"],
          ].map(([id, name]) => (
            <label className="checkbox-label" key={id}>
              <input
                type="checkbox"
                checked={draft.cities.includes(id)}
                onChange={() =>
                  setDraft({ ...draft, cities: toggle(draft.cities, id) })
                }
              />
              {name}
            </label>
          ))}
        </fieldset>
        <fieldset>
          <legend>Направления · пустой выбор означает все</legend>
          {TOPICS.map(([id, name]) => (
            <label className="checkbox-label" key={id}>
              <input
                type="checkbox"
                checked={draft.topics.includes(id)}
                onChange={() =>
                  setDraft({ ...draft, topics: toggle(draft.topics, id) })
                }
              />
              {name}
            </label>
          ))}
        </fieldset>
        <div className="row">
          <button
            className="btn primary"
            disabled={busy || !dirty || !draft.cities.length}
            onClick={() =>
              void run(async () => {
                const value = await request<Digest>(
                  "me/overview/preferences",
                  draft,
                  "PUT",
                );
                setData(value);
                if (value.discovery?.state === "done") setCollectionMessage("");
                setDraft(value.preferences);
                setCopied(null);
              })
            }
          >
            Сохранить подборку
          </button>
          <button
            className="btn"
            disabled={busy || !dirty}
            onClick={() => setDraft(data.preferences)}
          >
            Вернуть сохранённые настройки
          </button>
        </div>
        {dirty && (
          <p className="small muted">
            Есть несохранённые изменения. Ниже показана сохранённая подборка.
          </p>
        )}
      </section>
      {(
        [
          [
            "Конференции · следующие три месяца",
            data.conferenceStart,
            data.conferenceEnd,
            data.conferences,
          ],
          [
            "Ивенты · ближайшие две недели",
            data.eventStart,
            data.eventEnd,
            data.events,
          ],
        ] as const
      ).map(([title, start, end, entries]) => (
        <section className="product-panel" key={title}>
          <h2>
            {title} · {entries.length}
          </h2>
          <p className="muted">
            {date(start)}–{date(end)} · МСК
          </p>
          {entries.length === 0 ? (
            <p>Проверенных мероприятий на этот период пока нет.</p>
          ) : (
            <ul className="overview-events">
              {entries.map((entry) => (
                <li key={entry.id}>
                  <button
                    className="overview-link"
                    onClick={() => onOpen(entry.id)}
                  >
                    {entry.title}
                  </button>
                  <GeographyBadge entry={entry} />
                  {entry.aiDescription && <p>{entry.aiDescription}</p>}
                  <p className="small muted">
                    {entryWhen(entry)} ·{" "}
                    {entry.cityLabel ||
                      (entry.city in CITY_LABELS
                        ? CITY_LABELS[entry.city as keyof typeof CITY_LABELS]
                        : "Город уточняется")}{" "}
                    · {entry.address || "Онлайн"}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}
      {(data.heldCount > 0 || data.undatedCount > 0) && (
        <p className="notice">
          Не включены: {data.heldCount} записей на перепроверке в выбранном
          периоде; {data.undatedCount} записей без точных дат. Подборка может
          быть неполной.
        </p>
      )}
      <section className="product-panel">
        <h2>Сообщение для чата компании</h2>
        <p className="small muted">
          В подборку входят только проверенные мероприятия. Личные заметки и отметки об участии остаются в вашем плане.
        </p>
        <p role="status">
          {!data.aiAvailable ? "ИИ отключён. Подборка собрана по шаблону."
            : data.aiDraft?.count ? `Справки ИИ · ${data.aiDraft.summaryCount ?? 0} из ${data.aiDraft.count}. Перед отправкой сверьте текст с источниками.`
            : "В этом периоде пока нет проверенных мероприятий."}
        </p>
        {data.aiWeek && (
          <details>
            <summary>Недельный обзор{data.aiWeek.start && data.aiWeek.end &&
              ` · ${date(data.aiWeek.start)}–${date(data.aiWeek.end)}`}</summary>
            {data.aiWeek.parts?.map((part, i) => (
              <div key={i}>
                <label>Недельный обзор {i + 1}
                  <textarea className="overview-message" readOnly value={part} onFocus={e => e.currentTarget.select()} />
                </label>
                <button className="btn" disabled={!data.aiWeek?.count} onClick={() =>
                  void run(async () => {
                    await navigator.clipboard.writeText(part);
                    setCopied(-i - 1);
                  })}>Скопировать недельный обзор {i + 1}</button>
                {copied === -i - 1 && <span role="status"> Скопировано</span>}
              </div>
            ))}
          </details>
        )}
        {parts.map((part, i) => (
          <div key={i}>
            <label>
              Сообщение {i + 1} из {parts.length}
              <textarea className="overview-message" readOnly value={part}
                aria-label={`Сообщение ${i + 1} из ${parts.length}`}
                onFocus={e => e.currentTarget.select()} />
            </label>
            <button className="btn" disabled={data.aiDraft?.count === 0} onClick={() =>
              void run(async () => {
                await navigator.clipboard.writeText(part);
                setCopied(i);
              })}>Скопировать сообщение {i + 1}</button>
            {copied === i && <span role="status"> Скопировано</span>}
          </div>
        ))}
      </section>
      <section className="product-panel">
        <h2>Автоматический календарь обзора</h2>
        <p>
          Новые мероприятия из этой подборки автоматически появляются в
          отдельном календаре после обновления подписки. Они не занимают ваше
          свободное время. Частоту обновления задаёт календарное приложение.
        </p>
        <div className="row">
          <button
            className="btn primary"
            disabled={busy}
            onClick={() =>
              void run(async () =>
                setFeed(
                  (
                    await request<{ url: string }>("me/feed", {
                      mode: "overview",
                    })
                  ).url,
                ),
              )
            }
          >
            Создать ссылку обзора
          </button>
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await request("me/feed?mode=overview", undefined, "DELETE");
                setFeed("");
              })
            }
          >
            Отключить календарь обзора
          </button>
        </div>
        {feed && (
          <>
            <label>
              Ссылка календаря обзора
              <input
                readOnly
                value={feed}
                onFocus={(e) => e.currentTarget.select()}
              />
            </label>
            <a className="btn" href={feed.replace(/^https?:/, "webcal:")}>
              Подписаться на обзор
            </a>
            <p className="small muted">
              Ссылка даёт доступ к вашей подборке. Новая ссылка отключает
              прежнюю ссылку обзора. Подписка на личный план сохраняется.
            </p>
          </>
        )}
      </section>
    </div>
  );
}
