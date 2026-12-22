import { GeographyBadge } from "./Geography";
import { useEffect, useRef, useState } from "react";
import { request } from "./api";
import type { LiveEntry } from "./Product";
import { CITY_LABELS, TOPICS, entryWhen } from "../domain/local-events";
import { TalksBadge, talkKey, talkTime } from "./TeamTalks";

type Preferences = { cities: string[]; topics: string[]; revision: number };
type Digest = {
  year: number;
  discovery?: { state: string; total: number; completed: number; found: number };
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
};
const toggle = (values: string[], id: string) =>
  values.includes(id) ? values.filter((v) => v !== id) : [...values, id];
const date = (value: string) => value.split("-").reverse().join(".");

export function Overview({ entries, onOpen }: { entries: LiveEntry[]; onOpen: (id: string) => void }) {
  const [collectionMessage, setCollectionMessage] = useState("");
  const [data, setData] = useState<Digest | null>(null);
  const [draft, setDraft] = useState<Preferences | null>(null);
  const initialized = useRef(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [feed, setFeed] = useState("");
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
  const dirty = JSON.stringify(draft) !== JSON.stringify(data.preferences);
  const upcomingTalks = entries
    .filter(entry => entry.status !== "cancelled" && entry.teamTalks?.talks.length &&
      (!entry.end || Date.parse(entry.end) > Date.now()))
    .sort((a, b) => (a.start ? Date.parse(a.start) : Infinity) -
      (b.start ? Date.parse(b.start) : Infinity) || a.title.localeCompare(b.title));
  return (
    <div className="product-settings">
      {upcomingTalks.length > 0 && <section className="product-panel" aria-label="Выступления команды">
        <h2>Выступления команды</h2>
        <ul className="overview-events">
          {upcomingTalks.map(entry => <li key={entry.id}>
            <button type="button" className="overview-link" onClick={() => onOpen(entry.id)}>{entry.title}</button>
            <TalksBadge value={entry.teamTalks} />
            <p className="small muted">{entryWhen(entry)}</p>
            <ul>{entry.teamTalks?.talks.map(talk =>
              <li key={talkKey(talk)}>
                {talk.employeeName} · {talk.title}{talk.status === "review" && " · на согласовании"}
                {talk.startsAt && ` · ${talkTime(talk.startsAt, entry.eventZone)}`}
              </li>)}</ul>
          </li>)}
        </ul>
      </section>}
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
          Конференции — во всех локациях, ивенты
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
            <p>На этот период пока нет событий в обзоре.</p>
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
