import { useState } from "react";
import type { LiveEntry } from "./Product";
import { request } from "./api";

function initialEnd(entry: LiveEntry) {
  if (!entry.end) return "";
  if (!entry.allDay) return entry.end.slice(0, 16).replace("T", " ");
  return new Date(Date.parse(entry.end.slice(0, 10)) - 86400000).toISOString().slice(0, 10);
}

export function InternalSchedule({ entry, refresh }: { entry: LiveEntry; refresh: () => Promise<void> }) {
  const [start, setStart] = useState(entry.allDay ? entry.start?.slice(0, 10) ?? "" : entry.start?.slice(0, 16).replace("T", " ") ?? "");
  const [end, setEnd] = useState(initialEnd(entry));
  const [zone, setZone] = useState(entry.eventZone || "Europe/Moscow");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);

  async function cancelEvent() {
    setBusy(true);
    setStatus("");
    try {
      await request("events/" + encodeURIComponent(entry.id) + "/internal-cancellation",
        { revision: entry.revision }, "PUT");
      await refresh();
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Не удалось отменить мероприятие.");
    } finally { setBusy(false); }
  }
  return <details>
    <summary>Изменить дату или отменить мероприятие</summary>
    <form onSubmit={async e => {
      e.preventDefault();
      setBusy(true);
      try {
        await request("events/" + encodeURIComponent(entry.id) + "/internal-schedule",
          { start, end, zone, revision: entry.revision }, "PUT");
        await refresh();
        setStatus("Даты сохранены.");
      } catch (error) {
        setStatus(error instanceof Error ? error.message : "Не удалось изменить дату.");
      } finally { setBusy(false); }
    }}>
      <p>Укажите дату в формате ДД.ММ.ГГГГ. Для точного времени добавьте ЧЧ:ММ к началу и окончанию.</p>
      <label>Начало <input required value={start} onChange={e => setStart(e.target.value)} /></label>
      <label>Окончание <input value={end} onChange={e => setEnd(e.target.value)} /></label>
      <label>Часовой пояс <input required value={zone} onChange={e => setZone(e.target.value)} /></label>
      <button className="btn" disabled={busy}>Сохранить даты</button>
      {status && <p role="status">{status}</p>}
    </form>
    {confirmCancel ? <div>
      <p>Участники с включённым Telegram получат уведомление. Запись сервиса будет удалена из Google Calendar при следующей синхронизации.</p>
      <button type="button" className="btn" disabled={busy} onClick={() => void cancelEvent()}>Подтвердить отмену</button>
      <button type="button" className="btn" disabled={busy} onClick={() => setConfirmCancel(false)}>Оставить мероприятие</button>
    </div> : <button type="button" className="btn" disabled={busy} onClick={() => setConfirmCancel(true)}>Отменить мероприятие</button>}
  </details>;
}
