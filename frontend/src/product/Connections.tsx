import { useEffect, useState } from "react";
import type { State } from "./Product";
import { GoogleCalendar } from "./GoogleCalendar";
import { request } from "./api";
import { CITY_LABELS, TOPICS } from "../domain/local-events";

export function Connections({
  state,
  refresh,
}: {
  state: State | null;
  refresh: () => Promise<void>;
}) {
  const [download, setDownload] = useState(false);
  useEffect(() => {
    void request<{ calendarDownload: boolean }>("system")
      .then((value) => setDownload(value.calendarDownload))
      .catch(() => {});
  }, []);
  const [feed, setFeed] = useState(""),
    [code, setCode] = useState(""),
    [plan, setPlan] = useState("");
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [cities, setCities] = useState(state?.telegram?.cities ?? ["moscow"]);
  const [services, setServices] = useState(
    state?.telegram?.services ?? ["conference", "local"],
  );
  const [topics, setTopics] = useState(state?.telegram?.topics ?? []);
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Ошибка подключения");
    } finally {
      setBusy(false);
    }
  }
  const toggle = (values: string[], value: string) =>
    values.includes(value)
      ? values.filter((v) => v !== value)
      : [...values, value];
  return (
    <div className="product-settings">
      <GoogleCalendar />
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      <section className="product-panel">
        <h2>Календарная подписка</h2>
        <p>
          Запланированное участие появится в отдельном календаре. Подписка
          обновляет события; частота обновления зависит от календарного
          приложения.
        </p>
        <div className="row">
          <button
            className="btn primary"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                const result = await request<{ url: string }>("me/feed", {});
                setFeed(result.url);
              })
            }
          >
            Создать или заменить ссылку
          </button>
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await request("me/feed", undefined, "DELETE");
                setFeed("");
              })
            }
          >
            Отключить подписку
          </button>
        </div>
        {feed && (
          <>
            <label>
              Персональная ссылка
              <input
                readOnly
                value={feed}
                onFocus={(e) => e.currentTarget.select()}
              />
            </label>
            <a className="btn" href={feed.replace(/^https?:/, "webcal:")}>
              Подписаться в календаре
            </a>
            <p className="small muted">
              Ссылка даёт доступ к вашему плану. Не передавайте её другим.
              Создание новой ссылки отключит прежнюю.
            </p>
          </>
        )}
      </section>
      <section className="product-panel">
        <h2>Календарь на Mac</h2>
        <p>
          Помощник обновляет отдельный календарь Media Intel и проверяет
          пересечения локально. Личные встречи не передаются на сервер.
        </p>
        {state?.devices.map((device, i) => (
          <p key={i}>
            {device.name} ·{" "}
            {device.last_seen
              ? `последняя связь ${new Date(device.last_seen).toLocaleString("ru-RU")}`
              : "Ожидает первой синхронизации"}
          </p>
        ))}
        {state?.calendarStatus && (
          <p className="small muted">
            Последняя сверка:{" "}
            {new Date(state.calendarStatus.asOf).toLocaleString("ru-RU")} ·
            применено:{" "}
            {
              state.calendarStatus.results.filter((r) => r.status === "applied")
                .length
            }{" "}
            · требуют внимания:{" "}
            {
              state.calendarStatus.results.filter(
                (r) =>
                  r.status === "conflict" || r.status === "error" || r.overlap,
              ).length
            }
          </p>
        )}
        <div className="row">
          {download && (
            <a className="btn" href="/downloads/MediaIntelCalendar.zip">
              Скачать Mac-помощник
            </a>
          )}
          <button
            className="btn primary"
            disabled={busy}
            onClick={() =>
              void run(async () =>
                setCode(
                  (await request<{ token: string }>("me/device/link", {}))
                    .token,
                ),
              )
            }
          >
            Получить код подключения
          </button>
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await request("me/device", undefined, "DELETE");
                setCode("");
              })
            }
          >
            Отключить устройство
          </button>
        </div>
        {code && (
          <>
            <label>
              Код на 10 минут
              <input
                readOnly
                value={code}
                onFocus={(e) => e.currentTarget.select()}
              />
            </label>
            <p className="small muted">
              Откройте помощник, укажите адрес этого сервиса и код. Новое
              подключение отключает прежнее устройство записи.
            </p>
          </>
        )}
      </section>
      <section className="product-panel">
        <h2>План недели</h2>
        <p>
          Подтверждённые мероприятия текущей недели. Личные заметки не
          включаются.
        </p>
        <button
          className="btn"
          disabled={busy}
          onClick={() =>
            void run(async () =>
              setPlan(
                (await request<{ text: string }>("me/weekly-plan", {})).text,
              ),
            )
          }
        >
          Посмотреть план
        </button>
        {plan && <pre className="draft">{plan}</pre>}
      </section>
      <section className="product-panel">
        <h2>Telegram</h2>
        <p>
          В личном чате бота можно выбрать мероприятие, добавить его в план и проверить пересечения.
          Для привязки нажмите «Подключить Telegram», затем Start в боте. Ссылка действует 10 минут.
        </p>
        {!state?.telegram ? (
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                const value = await request<{ url: string }>(
                  "me/telegram/link",
                  {},
                );
                window.location.assign(value.url);
              })
            }
          >
            Подключить Telegram
          </button>
        ) : (
          <>
            <p><strong>/my</strong> — мой план · <strong>/catalog</strong> — каталог · <strong>/plan</strong> — подборка недели</p>
            <p><strong>/alerts</strong> — включить напоминания · <strong>/quiet</strong> — выключить · <strong>/test</strong> — проверить доставку</p>
            <p>
              {state.telegram.active
                ? "Рассылка включена"
                : "Рассылка остановлена"}
            </p>
            <fieldset>
              <legend>Города</legend>
              {Object.entries(CITY_LABELS).map(([id, label]) => (
                <label className="checkbox-label" key={id}>
                  <input
                    type="checkbox"
                    checked={cities.includes(id)}
                    onChange={() => setCities(toggle(cities, id))}
                  />
                  {label}
                </label>
              ))}
            </fieldset>
            <fieldset>
              <legend>Разделы</legend>
              {[
                ["conference", "Конференции"],
                ["local", "Ивенты"],
              ].map(([id, label]) => (
                <label className="checkbox-label" key={id}>
                  <input
                    type="checkbox"
                    checked={services.includes(id)}
                    onChange={() => setServices(toggle(services, id))}
                  />
                  {label}
                </label>
              ))}
            </fieldset>
            <fieldset>
              <legend>Направления · пустой выбор означает все</legend>
              {TOPICS.map(([id, label]) => (
                <label className="checkbox-label" key={id}>
                  <input
                    type="checkbox"
                    checked={topics.includes(id)}
                    onChange={() => setTopics(toggle(topics, id))}
                  />
                  {label}
                </label>
              ))}
            </fieldset>
            <div className="row">
              <button
                className="btn primary"
                disabled={busy || !cities.length || !services.length}
                onClick={() =>
                  void run(async () => {
                    await request(
                      "me/telegram",
                      { cities, services, topics, active: true },
                      "PUT",
                    );
                  })
                }
              >
                Сохранить и включить
              </button>
              <button
                className="btn"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    await request(
                      "me/telegram",
                      { cities, services, topics, active: false },
                      "PUT",
                    );
                  })
                }
              >
                Остановить рассылку
              </button>
              <button
                className="btn"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    await request("me/telegram", undefined, "DELETE");
                  })
                }
              >
                Отвязать Telegram
              </button>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
