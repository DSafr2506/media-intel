import { useState } from "react";
import { cityLabel, entryWhen, type LocalEntry } from "../domain/local-events";
import { request } from "./api";

interface Revision {
  entry: LocalEntry;
  observedAt: string;
}

function change(entry: LocalEntry, before?: LocalEntry) {
  if (entry.status === "cancelled") return "Мероприятие отменено";
  if (entry.status === "disputed") return "Выявлены расхождения";
  if (entry.status === "pending") return "Данные до подтверждения";
  if (!before || before.status !== "active") return "Мероприятие подтверждено";
  const changes = [];
  if (entry.start !== before.start || entry.end !== before.end || entry.allDay !== before.allDay)
    changes.push("даты или время");
  if (entry.registrationDeadline !== before.registrationDeadline) changes.push("срок регистрации");
  if (entry.address !== before.address || entry.cityLabel !== before.cityLabel)
    changes.push("место");
  if (entry.attendanceMode !== before.attendanceMode) changes.push("формат");
  return changes.length ? "Изменения · " + changes.join(", ") : "Карточка обновлена";
}

export function EntryHistory({ id }: { id: string }) {
  const [rows, setRows] = useState<Revision[]>();
  const [error, setError] = useState(false);
  async function load() {
    setError(false);
    try {
      const result = await request<{ revisions: Revision[] }>(
        "events/" + encodeURIComponent(id) + "/history",
      );
      setRows(result.revisions);
    } catch {
      setError(true);
    }
  }
  return (
    <details onToggle={event => {
      if (event.currentTarget.open && !rows) void load();
    }}>
      <summary>История изменений</summary>
      {error ? <p role="alert">История недоступна. Закройте и откройте раздел ещё раз.</p>
        : !rows ? <p>Загрузка…</p>
        : rows.length === 0 ? <p>Изменений пока нет.</p>
        : rows.map(({ entry, observedAt }, index) => (
          <div className="product-source" key={observedAt + index}>
            <strong>{change(entry, rows[index + 1]?.entry)}</strong>
            <p>{entryWhen(entry)} · {[cityLabel(entry), entry.address].filter(Boolean).join(", ")}</p>
            {entry.registrationDeadline && <p>Регистрация до {entry.registrationDeadline.length === 10
              ? entry.registrationDeadline.split("-").reverse().join(".")
              : new Date(entry.registrationDeadline).toLocaleString("ru-RU", {timeZone:"Europe/Moscow"}) + " МСК"}</p>}
            <small>Записано {new Date(observedAt).toLocaleString("ru-RU")}</small>
          </div>
        ))}
    </details>
  );
}
