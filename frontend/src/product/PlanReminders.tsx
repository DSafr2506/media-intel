import { useState } from "react";
import { entryWhen } from "../domain/local-events";
import { request } from "./api";
import type { EventDecision, LiveEntry } from "./Product";
import type { ConflictReminders } from "./contracts.generated";

type Notice = {
  id: string;
  eventId: string;
  eventDecision?: EventDecision;
  otherIds: string[];
  google: boolean;
  start: string;
  minutesBefore: number;
};
export type Inbox = Pick<ConflictReminders, "minutesBefore"> & {
  items: Notice[];
  telegram?: boolean;
};
type Props = { inbox: Inbox; refresh: () => Promise<void> };

export function PlanReminders({
  inbox,
  refresh,
  entries,
  open,
}: Props & {
  entries: LiveEntry[];
  open: (entry: LiveEntry) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const byId = new Map(entries.map((e) => [e.id, e]));
  const notices = inbox.items.flatMap((item) => {
    const entry = byId.get(item.eventId);
    return entry &&
      entry.status !== "cancelled" &&
      (!entry.eventDecision || !item.eventDecision ||
        (entry.eventDecision.eventVersion === item.eventDecision.eventVersion &&
          entry.eventDecision.reminder === item.eventDecision.reminder)) &&
      entry.start &&
      Date.parse(entry.start) === Date.parse(item.start)
      ? [{ entry, item }]
      : [];
  });
  async function act(id: string, action: "snooze" | "dismiss") {
    setBusy(true);
    setError("");
    try {
      await request("me/plan-reminders/" + id, { action });
      await refresh();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "Не удалось обновить напоминание",
      );
    } finally {
      setBusy(false);
    }
  }
  if (!notices.length) return null;
  return (
    <section
      className="product-panel plan-alerts"
      aria-label="Ближайшие мероприятия"
    >
      <h2>{notices.every(({ item }) => item.eventDecision?.reminder === "date_review")
        ? "Уточните сведения о мероприятиях" : "Скоро в моём плане"}</h2>
      {notices.map(({ entry, item }) => {
        const conflicts = item.otherIds.map(
          (id) => byId.get(id)?.title ?? "другое событие плана",
        );
        if (item.google) conflicts.push("личный календарь Google");
        return (
          <article key={item.id}>
            <div>
              <button className="alert-title" onClick={() => open(entry)}>
                {entry.title}
              </button>
              {item.eventDecision?.reminder === "date_review"
                ? <p className="alert-conflict">{item.eventDecision.reason}</p>
                : <div className="small muted">{entryWhen(entry)}</div>}
              {!!conflicts.length && (
                <p className="alert-conflict">
                  Проверьте пересечение · {conflicts.join(", ")}
                </p>
              )}
            </div>
            <div className="row">
              {Date.parse(item.start) - Date.now() > 600000 && (
                <button
                  disabled={busy}
                  className="btn"
                  onClick={() => void act(item.id, "snooze")}
                >
                  Отложить на 10 минут
                </button>
              )}
              <button
                disabled={busy}
                className="btn"
                onClick={() => void act(item.id, "dismiss")}
              >
                Скрыть
              </button>
            </div>
          </article>
        );
      })}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

const leads: [number, string][] = [
  [10080, "За неделю"],
  [1440, "За сутки"],
  [180, "За 3 часа"],
  [60, "За час"],
  [15, "За 15 минут"],
];
export function PlanReminderSettings({
  inbox,
  refresh,
  linked,
}: Props & { linked?: boolean }) {
  const [send, setSend] = useState<boolean>();
  const telegram = !!linked && (send ?? inbox.telegram ?? false);
  const [draft, setDraft] = useState<number[]>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const selected = draft ?? inbox.minutesBefore;
  async function save() {
    setBusy(true);
    setMessage("");
    try {
      const body: ConflictReminders = {
        channels: selected.length
          ? telegram
            ? ["in_app", "telegram"]
            : ["in_app"]
          : [],
        minutesBefore: selected,
      };
      await request("me/plan-reminders", body, "PUT");
      await refresh();
      setDraft(undefined);
      setSend(undefined);
      setMessage(
        selected.length ? "Настройки сохранены" : "Напоминания выключены",
      );
    } catch {
      setMessage("Не удалось сохранить настройки");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="product-panel">
      <h2>Мероприятия и пересечения</h2>
      <p>
        Напоминания появятся в сервисе для согласованных мероприятий и ранее запланированного участия.
        Снимите все отметки, чтобы отключить их.
      </p>
      <fieldset>
        <legend>До начала мероприятия</legend>
        {leads.map(([minutes, label]) => (
          <label key={minutes} className="checkbox-label">
            <input
              type="checkbox"
              checked={selected.includes(minutes)}
              disabled={busy}
              onChange={() => {
                setMessage("");
                setDraft(
                  selected.includes(minutes)
                    ? selected.filter((n) => n !== minutes)
                    : [...selected, minutes],
                );
              }}
            />
            {label}
          </label>
        ))}
      </fieldset>
      <p className="small muted">
        Для событий на весь день действуют только «За неделю» и «За сутки».
        Напомним в 09:00 по местному времени мероприятия.
      </p>
      {linked && (
        <label className="checkbox-label">
          <input
            type="checkbox"
            checked={telegram && !!selected.length}
            disabled={busy || !selected.length}
            onChange={(e) => {
              setSend(e.target.checked);
              setMessage("");
            }}
          />
          Дублировать напоминания в личный чат Telegram
        </label>
      )}
      <button
        className="btn"
        disabled={busy || (!draft && send === undefined)}
        onClick={() => void save()}
      >
        Сохранить сроки
      </button>
      <span role="status"> {message}</span>
    </section>
  );
}
