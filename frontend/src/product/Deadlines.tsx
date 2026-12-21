import { useState } from "react";
import type { LiveEntry, State } from "./Product";
import { request } from "./api";

export type Deadline = {
  label: string;
  precise: boolean;
  closed: boolean;
  days: number;
  sort: number;
};

export function urgency(days: number) {
  return days <= 3 ? "urgent" : days <= 7 ? "soon" : days <= 14 ? "near" : "later";
}

export function remaining(days: number) {
  if (days === 0) return "Сегодня";
  if (days === 1) return "Завтра";
  return "Через " + days + (days < 5 ? " дня" : " дней");
}

export function DeadlineBadge({ entry, detail = false }: { entry: LiveEntry; detail?: boolean }) {
  const d = entry.deadline;
  if (entry.status === "cancelled") return null;
  if (entry.evidence.deadlineConflict) return <p className="deadline">Сроки регистрации расходятся{detail && " · " + entry.evidence.deadlineConflict}</p>;
  if (!d) return detail ? <p className="small muted">Срок регистрации уточняется</p> : null;
  const verified = entry.verificationStatus === "verified";
  return <>
    <span className="deadline" data-urgency={verified && !d.closed ? urgency(d.days) : "inactive"}>
      {!verified ? "Срок требует проверки" : d.closed ? "Срок регистрации истёк" : "Регистрация до"} {d.label}
      {verified && !d.closed && d.days <= 14 && <b> · {remaining(d.days)}</b>}
    </span>
    {detail && !d.precise && <p className="small muted">Организатор указал только дату. Точное время закрытия уточните на сайте.</p>}
    {detail && entry.evidence.registrationDeadline && <blockquote className="product-evidence">{entry.evidence.registrationDeadline}</blockquote>}
  </>;
}

export function upcoming(entries: LiveEntry[]) {
  return entries.filter(e => e.verificationStatus === "verified" && e.deadline &&
    !e.deadline.closed && e.deadline.days >= 0 && e.deadline.days <= 14)
    .sort((a,b) => a.deadline!.sort - b.deadline!.sort);
}

export function DeadlinePanel({ entries, state, overview, open }: {
  entries: LiveEntry[]; state: State; overview: boolean; open: (entry: LiveEntry) => void;
}) {
  const planned = new Set(state.plans.filter(p => p.decision !== "none").map(p => p.event_id));
  const events = upcoming(entries);
  const reminders = events.filter(e => planned.has(e.id) && state.reminderDays?.includes(e.deadline!.days));
  const week = events.filter(e => e.deadline!.days <= 7);
  const selected = overview ? [...new Set([...week, ...reminders])] : reminders;
  if (!selected.length && !overview) return null;
  return <section className="product-panel deadline-panel" aria-label="Сроки регистрации">
    <h2>{overview ? "Скоро заканчивается регистрация" : "Напоминания из моего плана"}</h2>
    {overview && !week.length && <p className="muted">На ближайшие семь дней подтверждённых сроков нет.</p>}
    {selected.map(entry => <button key={entry.id} onClick={() => open(entry)}>
      <span>{entry.title}{overview && reminders.includes(entry) && <small> · В личном плане</small>}</span>
      <DeadlineBadge entry={entry} />
    </button>)}
  </section>;
}

export function ReminderSettings({ days, refresh }: { days: number[]; refresh: () => Promise<void> }) {
  const [draft, setDraft] = useState<number[]>();
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const selected = draft ?? days;
  return <section className="product-panel">
    <h2>Напоминания о регистрации</h2>
    <p>Показывать в сервисе в выбранные дни для проверенных событий из «Моего плана». Снимите все отметки, чтобы отключить.</p>
    <fieldset>
      <legend>До окончания регистрации</legend>
      {[14,7,3,1].map(n => <label key={n} className="checkbox-label">
        <input type="checkbox" checked={selected.includes(n)} disabled={busy}
          onChange={() => {
            setNotice("");
            setDraft(selected.includes(n) ? selected.filter(x => x !== n) : [...selected, n]);
          }} />
        За {n} {n === 1 ? "день" : n === 3 ? "дня" : "дней"}
      </label>)}
    </fieldset>
    <button className="btn" disabled={!draft || busy} onClick={async () => {
      setBusy(true);
      try {
        await request("me/registration-reminders", { days: selected }, "PUT");
        await refresh();
        setDraft(undefined);
        setNotice("Настройки сохранены");
      } catch {
        setNotice("Не удалось сохранить настройки. Повторите попытку.");
      } finally { setBusy(false); }
    }}>Сохранить напоминания</button>
    <span role="status"> {notice}</span>
  </section>;
}
