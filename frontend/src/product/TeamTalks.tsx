import { useState } from "react";
import { request } from "./api";
import { googleLabels, type GoogleSync, type TeamMember } from "./TeamAttendance";

export const talkRoles = { speaker: "Доклад", panelist: "Панель", moderator: "Модерация" } as const;
export const talkStatuses = { review: "На согласовании", confirmed: "Подтверждено" } as const;
type TalkInput = {
  employeeId: string | null;
  employeeName?: string;
  role: keyof typeof talkRoles;
  title: string;
  status: keyof typeof talkStatuses;
  startsAt?: string;
  slotId?: string;
};
type Talk = TalkInput & { employeeName: string; mine: boolean; googleSync?: GoogleSync };
export type Talks = { revision: number; talks: Talk[] };

function fields({ employeeId, employeeName, role, title, status, startsAt, slotId }: Talk): TalkInput {
  return { employeeId, employeeName: employeeId ? undefined : employeeName, role, title, status, startsAt, slotId };
}

export function talkTime(value: string, zone?: string, dateOnly = false) {
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: zone || "Europe/Moscow", dateStyle: "short", timeStyle: dateOnly ? undefined : "short",
  }).format(new Date(value));
}

export function talkKey(talk: Talk) {
  return talk.slotId ?? JSON.stringify([talk.employeeId, talk.employeeId ? null : talk.employeeName, talk.role, talk.title]);
}

export function TalksBadge({ value }: { value?: Talks }) {
  if (!value?.talks.length) return null;
  const confirmed = value.talks.filter(talk => talk.status === "confirmed").length;
  return <span className="team-talk-badge">
    {confirmed ? `Наши выступают · ${confirmed}` : "Выступления на согласовании"}
    {confirmed > 0 && confirmed < value.talks.length &&
      ` · на согласовании: ${value.talks.length - confirmed}`}
  </span>;
}

export function TeamTalks({ eventId, value, members, editable, refresh, zone }: {
  eventId: string;
  value: Talks;
  members: TeamMember[];
  editable: boolean;
  refresh: () => Promise<void>;
  zone?: string;
}) {
  const [draft, setDraft] = useState<{ index: number; revision: number; talk: TalkInput }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function edit(index: number) {
    setError("");
    setDraft({
      index,
      revision: value.revision,
      talk: index < value.talks.length ? fields(value.talks[index]) :
        { employeeId: members[0]?.id ?? null, role: "speaker", title: "", status: "confirmed" },
    });
  }

  async function save(talks: TalkInput[], revision: number) {
    setBusy(true);
    setError("");
    try {
      await request(`events/${encodeURIComponent(eventId)}/team-talks`, { talks, revision }, "PUT");
      await refresh();
      setDraft(undefined);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось сохранить выступления.");
    } finally { setBusy(false); }
  }

  if (!editable && !value.talks.length) return null;
  return <section className="team-attendance" aria-label="Выступления сотрудников">
    <h3>Выступления сотрудников</h3>
    <TalksBadge value={value} />
    {value.talks.length > 0 && <ul>
      {value.talks.map((talk, index) => <li key={talkKey(talk)}>
        <strong>{talk.employeeName}</strong> · {talkRoles[talk.role]} «{talk.title}» · {talkStatuses[talk.status]}
        {talk.startsAt && ` · ${talkTime(talk.startsAt, zone)}`}
        {talk.googleSync && <span className="small"> · {googleLabels[talk.googleSync]}</span>}
        {editable && <button className="btn" type="button" disabled={busy || !!draft}
          aria-label={`Изменить выступление «${talk.title}»`} onClick={() => edit(index)}>Изменить</button>}
      </li>)}
    </ul>}
    {editable && !draft && value.talks.length < 30 && <button className="btn" type="button"
      disabled={busy} onClick={() => edit(value.talks.length)}>Отметить выступление</button>}
    {editable && draft && <form onSubmit={event => {
      event.preventDefault();
      if (busy || draft.revision !== value.revision) return;
      const talks = value.talks.map(fields);
      talks[draft.index] = draft.talk;
      void save(talks, draft.revision);
    }}>
      <fieldset disabled={busy}>
        <legend>{draft.index < value.talks.length ? "Изменить выступление" : "Новое выступление"}</legend>
        <label>Сотрудник
          <select aria-label="Сотрудник" value={draft.talk.employeeId ?? ""} onChange={event =>
            setDraft({ ...draft, talk: { ...draft.talk, employeeId: event.target.value || null, employeeName: undefined } })}>
            {members.map(member => <option key={member.id} value={member.id}>{member.name}</option>)}
            <option value="">Указать имя вручную</option>
          </select>
        </label>
        {!draft.talk.employeeId && <label>Имя сотрудника
          <input required maxLength={100} value={draft.talk.employeeName ?? ""} onChange={event =>
            setDraft({ ...draft, talk: { ...draft.talk, employeeName: event.target.value } })} />
        </label>}
        <label>Роль
          <select aria-label="Роль" value={draft.talk.role} onChange={event =>
            setDraft({ ...draft, talk: { ...draft.talk, role: event.target.value as TalkInput["role"] } })}>
            {Object.entries(talkRoles).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
        <label>Тема выступления
          <input required maxLength={200} value={draft.talk.title} onChange={event =>
            setDraft({ ...draft, talk: { ...draft.talk, title: event.target.value } })} />
        </label>
        <label>Статус выступления
          <select aria-label="Статус выступления" value={draft.talk.status} onChange={event =>
            setDraft({ ...draft, talk: { ...draft.talk, status: event.target.value as TalkInput["status"] } })}>
            {Object.entries(talkStatuses).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
        <p className="small">Для синхронизации с личным Google Calendar выберите аккаунт сотрудника и подтвердите выступление с указанным временем.</p>
        {draft.revision !== value.revision && <p role="alert">Выступления изменились. Закройте форму и откройте её заново.</p>}
        <div className="row">
          <button className="btn primary" disabled={!draft.talk.title.trim() || draft.revision !== value.revision}>
            Сохранить выступление
          </button>
          {draft.index < value.talks.length && <button className="btn" type="button"
            disabled={draft.revision !== value.revision}
            onClick={() => void save(value.talks.filter((_, index) => index !== draft.index).map(fields), draft.revision)}>
            Убрать отметку
          </button>}
          <button className="btn" type="button" onClick={() => { setError(""); setDraft(undefined); }}>Закрыть форму</button>
        </div>
      </fieldset>
    </form>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
