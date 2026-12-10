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
};
type Digest = {
  year: number;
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
        {collectionMessage && <p role="status">{collectionMessage}</p>}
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
        <p>
          Готовый текст с датами, местом и ссылками. Личные заметки и решения об
          участии не включаются. Отправьте скопированный текст в нужный чат.
        </p>
        <p className="small muted">
          Данные на{" "}
          {new Date(data.asOf).toLocaleString("ru-RU", {
            timeZone: "Europe/Moscow",
          })}{" "}
          МСК. Большие подборки разделены на сообщения.
        </p>
        <p className="small muted">
          Сообщение готовится ИИ автоматически в фоне. Даты и ссылки
          подставляются из проверенных карточек.
        </p>
        {!data.aiAvailable ? (
          <p className="notice">
            ИИ не запущен. Пока показан автоматически собранный шаблон.
          </p>
        ) : data.aiDraft?.status === "ready" ? (
          <p role="status">
            ИИ-обзор обновлён{" "}
            {data.aiDraft.asOf &&
              new Date(data.aiDraft.asOf).toLocaleString("ru-RU")}
            .
          </p>
        ) : (
          <p role="status">
            {data.aiDraft?.status === "error"
              ? "ИИ временно недоступен. Сервер повторит подготовку автоматически."
              : "ИИ готовит обзор. Он появится автоматически после обработки."}
          </p>
        )}
        <details>
          <summary>Обзор на ближайшую неделю</summary>
          {data.aiWeek?.status === "ready" ? (
            data.aiWeek.parts?.map((part, i) => (
              <label key={i}>
                Недельный обзор {i + 1}
                <textarea
                  readOnly
                  value={part}
                  onFocus={(e) => e.currentTarget.select()}
                />
              </label>
            ))
          ) : (
            <p>Недельный обзор готовится автоматически.</p>
          )}
        </details>
        {(data.aiDraft?.status === "ready"
          ? (data.aiDraft.parts ?? data.parts)
          : data.parts
        ).map((part, i) => (
          <div key={i}>
            <label>
              Сообщение {i + 1} из{" "}
              {
                (data.aiDraft?.status === "ready"
                  ? (data.aiDraft.parts ?? data.parts)
                  : data.parts
                ).length
              }
              <textarea
                className="overview-message"
                aria-label={`Сообщение ${i + 1} из ${(data.aiDraft?.status === "ready" ? (data.aiDraft.parts ?? data.parts) : data.parts).length}`}
                readOnly
                value={part}
                onFocus={(e) => e.currentTarget.select()}
              />
            </label>
            <button
              className="btn"
              onClick={() =>
                void run(async () => {
                  await navigator.clipboard.writeText(part);
                  setCopied(i);
                })
              }
            >
              Скопировать сообщение {i + 1}
            </button>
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
