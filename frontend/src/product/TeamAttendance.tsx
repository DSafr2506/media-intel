import { useState } from "react";
import { request } from "./api";

export type TeamMember = { id: string; name: string };
export type TeamStatus = "none" | "review" | "attending";
export type Attendance = {
  status: TeamStatus;
  participants: TeamMember[];
  assigned: boolean;
  revision: number;
};

const labels = { none: "Без статуса", review: "На согласовании", attending: "Участвуем" };
export type GoogleSync = "synced" | "pending" | "error" | "held";
export const googleLabels = {
  synced: "Добавлено в Google Calendar",
  pending: "Ожидает синхронизации с Google",
  error: "Не удалось обновить Google Calendar",
  held: "Для Google нужно уточнить сведения о мероприятии",
};

export function TeamBadge({ value }: { value?: Attendance }) {
  if (!value || value.status === "none") return null;
  return <span className="team-attendance-badge" data-status={value.status}>
    {labels[value.status]}{value.participants.length > 0 && ` · участников: ${value.participants.length}`}
    {value.assigned && " · вы в списке"}
  </span>;
}

export function TeamAttendance({ eventId, value, members, editable, google, refresh }: {
  eventId: string; value: Attendance; members: TeamMember[]; editable: boolean;
  google?: GoogleSync; refresh: () => Promise<void>;
}) {
  const [picked, setPicked] = useState(value.participants.map(p => p.id));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  async function save(status: TeamStatus) {
    setBusy(true);
    setSaved(false);
    setError("");
    try {
      await request(`events/${encodeURIComponent(eventId)}/team-attendance`, {
        status, participantIds: picked, revision: value.revision,
      }, "PUT");
      await refresh();
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Участие не удалось сохранить.");
    } finally { setBusy(false); }
  }
  return <section className="team-attendance" aria-label="От нашей организации">
    <h3>От нашей организации</h3>
    <TeamBadge value={value} />
    {value.participants.length > 0 && <p>{value.participants.map(p => p.name).join(", ")}</p>}
    {google && <p role="status">{googleLabels[google]}</p>}
    {editable && <fieldset disabled={busy}>
      <legend>Участники</legend>
      {members.map(({ id, name }) => <label key={id} className="checkbox-label">
        <input type="checkbox" checked={picked.includes(id)} onChange={e =>
          setPicked(ids => e.target.checked ? [...ids, id] : ids.filter(v => v !== id))
        } />{name}
      </label>)}
      <div className="row">
        <button type="button" className="btn" aria-pressed={value.status === "review"}
          onClick={() => void save("review")}>На согласовании</button>
        <button type="button" className="btn" aria-pressed={value.status === "attending"}
          onClick={() => void save("attending")}>Участвуем</button>
        {value.status !== "none" && <button type="button" className="btn" onClick={() => void save("none")}>Снять командный статус</button>}
        <button type="button" className="btn" onClick={() => void save(value.status)}>Сохранить список</button>
      </div>
    </fieldset>}
    {error && <p role="alert">{error}</p>}
    {saved && <p role="status">Командное участие сохранено.</p>}
  </section>;
}
