import { useEffect, useState, type FormEvent } from "react";
import type { LiveEntry, User } from "./Product";
import { verificationReport } from "./verificationReport";
import { Comparison } from "./Comparison";
import { request } from "./api";
import { TOPICS, EVENT_TYPES } from "../domain/local-events";

interface Source {
  id: string;
  url: string;
  status: string;
  lastSuccess?: string;
  nextRun?: string;
  count?: number;
  error?: string;
  enabled: boolean;
}
interface Member extends User {
  active: number;
}
interface ModelStatus {
  modelEnabled: boolean;
  modelName: string;
  modelUsage: {
    month: string;
    requests: number;
    requestLimit: number;
    inputTokens: number;
    outputTokens: number;
    unreportedUsage: number;
  };
}

export function Administration({
  user,
  entries,
  refresh,
}: {
  user: User;
  entries: LiveEntry[];
  refresh: () => Promise<void>;
}) {
  const [sources, setSources] = useState<Source[]>([]),
    [users, setUsers] = useState<Member[]>([]);
  const [error, setError] = useState(""),
    [link, setLink] = useState(""),
    [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<LiveEntry | null>(null);
  const [model, setModel] = useState<ModelStatus | null>(null);
  async function load() {
    setSources((await request<{ sources: Source[] }>("sources")).sources);
    if (user.role === "admin") {
      setUsers((await request<{ users: Member[] }>("admin/users")).users);
      setModel(await request<ModelStatus>("admin/status"));
    }
  }
  useEffect(() => {
    void load().catch((e) => setError(e.message));
  }, []);
  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await action();
      await load();
      await refresh();
    } catch (error) {
      setError(error instanceof Error ? error.message : "Ошибка операции");
    } finally {
      setBusy(false);
    }
  }
  async function addSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    await run(async () => {
      await request("sources", {
        url: values.url,
        service: values.service,
        eventType: values.eventType,
        topics: values.topic ? [values.topic] : [],
        official: true,
        organizer: String(values.organizer || "").trim(),
        eventCity: String(values.eventCity || "").trim(),
        eventCountry: String(values.eventCountry || "").trim(),
        eventZone: String(values.eventZone || "").trim(),
        discover: values.discover === "on",
      });
      form.reset();
    });
  }
  const report = verificationReport(entries);
  const disputed = entries.filter(e => e.verificationStatus === "disputed" && e.editionId);
  const statuses: Record<string, string> = {
    queued: "В очереди",
    collecting: "Обрабатывается",
    ok: "Обновлён",
    error: "Ошибка",
    disabled: "Отключён",
    no_events: "Анонсы не найдены",
  };
  return (
    <div className="product-settings">
      <h2>Управление каталогом</h2>
      {report.total > 0 && (
        <section className="product-panel" aria-label="Результаты проверки">
          <h3>Подтверждено выпусков · {report.verified} из {report.total}</h3>
          <p className="small muted">Каждый выпуск учтён один раз по основной причине. Раскройте группу, чтобы увидеть названия.</p>
          {report.groups.map(([reason, group]) => (
            <details key={reason}>
              <summary>{reason} · {group.length}</summary>
              <ul>
                {group.map(row => (
                  <li key={row.editionId}>
                    {row.title}
                    {row.announcement?.reviewDomains?.length ? " · " + row.announcement.reviewDomains.join(", ") : ""}
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </section>
      )}
      {disputed.length > 0 && (
        <section className="product-panel" aria-label="Расхождения">
          <h3>Расхождения · {disputed.length}</h3>
          <p className="small muted">Сверьте анонсы перед подтверждением. При следующем сборе сервис повторит проверку.</p>
          {disputed.map(entry => (
            <details key={entry.id}>
              <summary>{entry.title}</summary>
              {entry.resolution ? <Comparison report={entry.resolution} /> :
                <p>{entry.verificationReason} · Ожидается повторная проверка</p>}
            </details>
          ))}
        </section>
      )}
      {model && (
        <section className="product-panel">
          <h3>Обработка через ИИ</h3>
          <p>{model.modelEnabled ? model.modelName : "ИИ отключён"}</p>
          <p>
            Запросы за {model.modelUsage.month} (UTC): {model.modelUsage.requests}
            {" / "}{model.modelUsage.requestLimit}. Входные токены: {model.modelUsage.inputTokens.toLocaleString("ru-RU")},
            {" "}выходные: {model.modelUsage.outputTokens.toLocaleString("ru-RU")}.
          </p>
          {model.modelUsage.unreportedUsage > 0 && (
            <p className="muted">Попыток без подтверждённого расхода токенов: {model.modelUsage.unreportedUsage}. Итоговую стоимость проверяйте у провайдера.</p>
          )}
          <p className="small muted">Лимит общий для команды и включает неудачные попытки. Параметры подключения задаются на сервере.</p>
        </section>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      <section className="product-panel">
        <h3>Источники</h3>
        {sources.length === 0 && (
          <p className="muted">Источники пока не подключены.</p>
        )}
        {sources.map((source) => (
          <div key={source.id} className="product-source">
            <a href={source.url} target="_blank" rel="noreferrer">
              {source.url}
            </a>
            <p>
              {statuses[source.status] ?? source.status}
              {source.lastSuccess && (
                <>
                  {" "}
                  · Последний сбор:{" "}
                  {new Date(source.lastSuccess).toLocaleString("ru-RU")}
                </>
              )}
              {source.enabled &&
                source.status !== "collecting" &&
                source.nextRun && (
                  <>
                    {" "}
                    · Следующий запуск:{" "}
                    {new Date(source.nextRun).toLocaleString("ru-RU")}
                  </>
                )}
              {source.count !== undefined
                ? ` · ${source.count} мероприятий`
                : ""}
            </p>
            {source.error && <p className="small">{source.error}</p>}
            {user.role === "admin" && (
              <div className="row">
                <button
                  className="btn"
                  disabled={busy || !source.enabled}
                  onClick={() =>
                    void run(() => request(`sources/${source.id}/collect`, {}))
                  }
                >
                  Обновить
                </button>
                <button
                  className="btn"
                  disabled={busy || !source.enabled}
                  onClick={() =>
                    void run(() => request(`sources/${source.id}/disable`, {}))
                  }
                >
                  Отключить
                </button>
              </div>
            )}
          </div>
        ))}
        {user.role === "admin" && (
          <form onSubmit={addSource}>
            <h3>Подключить первоисточник</h3>
            <label>
              Страница организатора
              <input
                name="url"
                type="url"
                placeholder="https://…"
                required
                maxLength={2000}
              />
            </label>
            <div className="grid-2">
              <label>
                Раздел
                <select name="service">
                  <option value="local">Ивенты</option>
                  <option value="conference">Конференции</option>
                </select>
              </label>
              <label>
                Формат
                <select name="eventType">
                  {Object.entries(EVENT_TYPES).map(([id, label]) => (
                    <option key={id} value={id}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <details>
              <summary>Проверка конференций</summary>
              <label>Организатор по данным сайта<input name="organizer" maxLength={300} /></label>
              <div className="grid-2">
                <label>Город<input name="eventCity" maxLength={120} /></label>
                <label>Страна<input name="eventCountry" maxLength={120} /></label>
              </div>
              <label>Часовой пояс IANA<input name="eventZone" placeholder="Europe/Moscow" maxLength={80} /></label>
            </details>
            <label>
              Направление
              <select name="topic">
                <option value="">Не задано</option>
                {TOPICS.map(([id, label]) => (
                  <option key={id} value={id}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="checkbox-label">
              <input name="discover" type="checkbox" defaultChecked />
              Находить новые страницы на этом домене
            </label>
            <label className="checkbox-label">
              <input type="checkbox" required />
              Подтверждаю, что это первоисточник организатора
            </label>
            <button className="btn primary" disabled={busy}>
              Подключить
            </button>
          </form>
        )}
      </section>
      <section className="product-panel">
        <h3>Очередь проверки</h3>
        <p className="small muted">
          Модельные кандидаты публикуются после проверки редактором. Вносите
          значения и цитаты по первоисточнику.
        </p>
        <div className="product-review-list">
          {entries
            .filter(
              (e) =>
                e.sourceOfficial &&
                e.verificationStatus !== "verified" &&
                e.verificationStatus !== "cancelled",
            )
            .slice(0, 100)
            .map((entry) => (
              <button
                className="btn"
                key={entry.id}
                onClick={() => setSelected(entry)}
              >
                {entry.title}
              </button>
            ))}
        </div>
        {selected && (
          <ReviewForm
            key={selected.id}
            entry={selected}
            cancel={() => setSelected(null)}
            submit={(value) =>
              run(async () => {
                await request(
                  `events/${encodeURIComponent(selected.id)}/review`,
                  value,
                  "PUT",
                );
                setSelected(null);
              })
            }
            busy={busy}
          />
        )}
      </section>
      {user.role === "admin" && (
        <section className="product-panel">
          <h3>Команда · до 10 участников</h3>
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              void run(async () =>
                setLink(
                  (
                    await request<{ url: string }>("admin/invites", {
                      role: "member",
                    })
                  ).url,
                ),
              )
            }
          >
            Пригласить участника
          </button>
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              void run(async () =>
                setLink(
                  (
                    await request<{ url: string }>("admin/invites", {
                      role: "editor",
                    })
                  ).url,
                ),
              )
            }
          >
            Пригласить редактора
          </button>
          {link && (
            <label>
              Одноразовая ссылка
              <input
                readOnly
                value={link}
                onFocus={(e) => e.currentTarget.select()}
              />
            </label>
          )}
          {users.map((member) => (
            <div className="product-member" key={member.id}>
              <div>
                <strong>{member.name}</strong>
                <p className="small muted">
                  {member.email} · {member.role} ·{" "}
                  {member.active ? "Активен" : "Отключён"}
                </p>
              </div>
              <div className="row">
                <button
                  className="btn"
                  disabled={busy || !member.active}
                  onClick={() =>
                    void run(async () =>
                      setLink(
                        (
                          await request<{ url: string }>(
                            `admin/users/${member.id}/reset`,
                            {},
                          )
                        ).url,
                      ),
                    )
                  }
                >
                  Сброс пароля
                </button>
                {member.active === 0 && (
                  <button
                    className="btn"
                    disabled={busy}
                    onClick={() =>
                      void run(() =>
                        request(`admin/users/${member.id}/enable`, {}),
                      )
                    }
                  >
                    Восстановить доступ
                  </button>
                )}
                {member.id !== user.id && member.active === 1 && (
                  <button
                    className="btn"
                    disabled={busy}
                    onClick={() => {
                      if (
                        window.confirm(
                          `Отключить доступ ${member.name}? Сессии и подключения будут отозваны.`,
                        )
                      )
                        void run(() =>
                          request(
                            `admin/users/${member.id}`,
                            undefined,
                            "DELETE",
                          ),
                        );
                    }}
                  >
                    Отключить
                  </button>
                )}
              </div>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

function ReviewForm({
  entry,
  busy,
  cancel,
  submit,
}: {
  entry: LiveEntry;
  busy: boolean;
  cancel: () => void;
  submit: (value: unknown) => Promise<void>;
}) {
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        const values = Object.fromEntries(new FormData(event.currentTarget));
        void submit({
          revision: entry.revision,
          confirmed: true,
          start: values.start || null,
          end: values.end || null,
          address: values.address,
          status: values.status,
          evidence: {
            date: values.dateQuote,
            location: values.locationQuote,
            status: values.statusQuote,
          },
        });
      }}
    >
      <h3>{entry.title}</h3>
      <a href={entry.sourceUrl} target="_blank" rel="noreferrer">
        Открыть источник
      </a>
      <p className="small muted">
        Время укажите с часовым поясом, например 2027-01-15T10:00:00+03:00.
      </p>
      <label>
        Начало
        <input name="start" defaultValue={entry.start ?? ""} maxLength={40} />
      </label>
      <label>
        Окончание
        <input name="end" defaultValue={entry.end ?? ""} maxLength={40} />
      </label>
      <label>
        Адрес
        <input name="address" defaultValue={entry.address} maxLength={1000} />
      </label>
      <label>
        Статус
        <select name="status" defaultValue={entry.status}>
          <option value="active">Проведение подтверждено</option>
          <option value="pending">Ожидает проверки</option>
          <option value="disputed">Противоречие</option>
          <option value="cancelled">Отменено</option>
        </select>
      </label>
      {[
        ["date", "Дата"],
        ["location", "Место"],
        ["status", "Статус"],
      ].map(([key, label]) => (
        <label key={key}>
          {label}: цитата из источника
          <textarea
            name={key + "Quote"}
            defaultValue={entry.evidence[key] ?? ""}
            maxLength={2000}
          />
        </label>
      ))}
      <label className="checkbox-label">
        <input type="checkbox" required />Я проверил сведения по первоисточнику
      </label>
      <div className="row">
        <button className="btn primary" disabled={busy}>
          Сохранить проверку
        </button>
        <button type="button" className="btn" onClick={cancel}>
          Закрыть
        </button>
      </div>
    </form>
  );
}
