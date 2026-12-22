import { useEffect, useRef } from "react";
import type { LiveEntry, State } from "./Product";
import type { CalendarConflict } from "./contracts.generated";

type Match = Pick<
  CalendarConflict,
  | "eventA"
  | "eventB"
  | "reason"
  | "overlapStart"
  | "overlapEnd"
  | "durationMinutes"
> & {
  conflictId?: string;
  otherTitle: string;
  accepted?: boolean;
  planned?: boolean;
};
export type Prompt = { token: string; conflicts: Match[] };
export type Choice = "keep" | "replace" | "saved";
type Summary = {
  total: number;
  exact: number;
  possible: number;
  accepted: number;
};

function slot(entry: LiveEntry) {
  if (
    !entry.start ||
    entry.status === "cancelled" ||
    entry.verificationStatus === "cancelled"
  )
    return [];
  const start = Date.parse(entry.start);
  const end = entry.end ? Date.parse(entry.end) : start;
  const day = new Intl.DateTimeFormat("sv-SE", {
    timeZone: entry.eventZone || "Europe/Moscow",
  });
  return [
    {
      entry,
      start,
      end,
      first: day.format(start),
      last: day.format(Math.max(start, end - 1)),
    },
  ];
}
type Slot = ReturnType<typeof slot>[number];

function travel(a: LiveEntry, b: LiveEntry, gap: number) {
  if (
    [a, b].some(
      (e) =>
        ["online", "unknown"].includes(e.city) ||
        ["online", "hybrid"].includes(e.attendanceMode ?? ""),
    )
  )
    return;
  const city = (e: LiveEntry) =>
    (e.city === "other" ? e.cityLabel : e.city)?.trim().toLowerCase();
  if (!city(a) || !city(b)) return;
  if (city(a) !== city(b))
    return "Разные города в один день. Проверьте время в пути.";
  const [x, y] =
    a.address && b.address ? [a.address, b.address] : [a.venue, b.venue];
  if (
    gap < 3600000 &&
    x &&
    y &&
    x.trim().toLowerCase() !== y.trim().toLowerCase()
  )
    return "Между разными площадками меньше часа. Проверьте время в пути.";
}

function compare(a: Slot, b: Slot) {
  const sameDay = a.first <= b.last && b.first <= a.last;
  if (a.entry.allDay || b.entry.allDay || !a.entry.end || !b.entry.end)
    return sameDay
      ? "Совпадают даты. Точное время участия неизвестно."
      : undefined;
  if (b.start >= a.end)
    return sameDay ? travel(a.entry, b.entry, b.start - a.end) : undefined;
  return "exact";
}

export function schedule(
  entries: LiveEntry[],
  state: State | null,
  selected?: string,
  external: CalendarConflict[] = [],
) {
  const going = new Set(
    state?.plans.filter((p) => p.decision === "going").map((p) => p.event_id),
  );
  const pair = (a: string, b: string) => JSON.stringify([a, b].sort());
  const accepted = new Set(
    state?.conflicts?.flatMap((c) =>
      c.status === "accepted" && c.eventB ? [pair(c.eventA, c.eventB)] : [],
    ),
  );
  const badges = new Map<string, Summary>();
  const matches: Match[] = [];
  let unresolved = 0;
  const slots = entries.flatMap(slot).sort((a, b) => a.start - b.start);
  for (let i = 0; i < slots.length; i++) {
    const a = slots[i];
    for (let j = i + 1; j < slots.length; j++) {
      const b = slots[j];
      // A local calendar day can straddle two UTC dates plus the zone offset.
      if (b.start > a.end + 3 * 86400000) break;
      const result = compare(a, b);
      if (!result) continue;
      const x = a.entry.id,
        y = b.entry.id;
      const personal = going.has(x) && going.has(y);
      const kept = personal && accepted.has(pair(x, y));
      if (personal && !kept) unresolved++;
      for (const id of [x, y]) {
        const counts = badges.get(id) ?? {
          total: 0,
          exact: 0,
          possible: 0,
          accepted: 0,
        };
        counts.total++;
        if (kept) counts.accepted++;
        else if (personal) counts[result === "exact" ? "exact" : "possible"]++;
        badges.set(id, counts);
      }
      if (selected !== x && selected !== y) continue;
      const other = selected === x ? b.entry : a.entry;
      const end = Math.min(a.end, b.end);
      matches.push({
        eventA: x,
        eventB: y,
        otherTitle: other.title,
        planned: going.has(other.id),
        accepted: kept,
        ...(result === "exact"
          ? {
              reason:
                a.start === b.start && a.end === b.end
                  ? "Время полностью совпадает"
                  : a.start === b.start || b.end <= a.end
                    ? "Одно событие целиком проходит во время другого"
                    : "Время частично совпадает",
              overlapStart: new Date(b.start).toISOString(),
              overlapEnd: new Date(end).toISOString(),
              durationMinutes: (end - b.start) / 60000,
            }
          : { reason: result }),
      });
    }
  }
  for (const c of external) {
    if (!going.has(c.eventA) || c.type !== "external_busy") continue;
    const counts = badges.get(c.eventA) ?? {
      total: 0,
      exact: 0,
      possible: 0,
      accepted: 0,
    };
    counts.total++;
    const kept = c.status === "accepted";
    if (kept) counts.accepted++;
    else {
      counts[c.certainty === "exact" ? "exact" : "possible"]++;
      unresolved++;
    }
    badges.set(c.eventA, counts);
    if (selected === c.eventA)
      matches.push({
        ...c,
        otherTitle: "Личный календарь Google",
        accepted: kept,
        planned: true,
      });
  }
  return { badges, matches, unresolved };
}

export function Badge({ counts }: { counts?: Summary }) {
  if (!counts) return null;
  const { exact, possible, accepted, total } = counts;
  return (
    <span
      className="schedule-badge"
      data-level={exact ? "exact" : possible ? "possible" : "neutral"}
    >
      {exact
        ? "⚠ Конфликт в плане · " + (exact + possible)
        : possible
          ? "⚠ Проверить план · " + possible
          : accepted
            ? "Учтено в плане · " + accepted
            : "В каталоге · " + total + " совп."}
    </span>
  );
}

function Details({ items }: { items: Match[] }) {
  const format = new Intl.DateTimeFormat("ru-RU", {
    timeZone: "Europe/Moscow",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
  return (
    <ul>
      {items.map((c) => (
        <li key={c.conflictId ?? JSON.stringify([c.eventA, c.eventB])}>
          <strong>{c.otherTitle}</strong>
          {c.accepted ? " · учтено" : c.planned ? " · в плане" : ""}
          <br />
          {c.reason}
          {c.overlapStart && c.overlapEnd && c.durationMinutes && (
            <div>
              {format.formatRange(
                new Date(c.overlapStart),
                new Date(c.overlapEnd),
              )}{" "}
              МСК · {Math.round(c.durationMinutes) || "<1"} мин
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

export function ScheduleDetails({ matches }: { matches: Match[] }) {
  const planned = matches.filter((m) => m.planned);
  const rest = matches.filter((m) => !m.planned);
  return (
    <>
      {!!planned.length && (
        <section className="schedule-panel">
          <strong>Совпадения с моим планом</strong>
          <Details items={planned} />
        </section>
      )}
      {!!rest.length && (
        <details className="schedule-panel">
          <summary>Совпадения в каталоге · {rest.length}</summary>
          <Details items={rest} />
        </details>
      )}
    </>
  );
}

export function Resolve({
  prompt,
  busy,
  choose,
  back,
}: {
  prompt: Prompt;
  busy: boolean;
  choose: (action: Choice) => void;
  back: () => void;
}) {
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    panel.current?.focus();
  }, [prompt]);
  return (
    <div
      className="schedule-panel"
      role="group"
      aria-label="Проверка плана"
      tabIndex={-1}
      ref={panel}
    >
      <strong>Проверьте расписание перед сохранением</strong>
      <Details items={prompt.conflicts} />
      <div className="row">
        <button
          type="button"
          className="btn primary"
          disabled={busy}
          onClick={() => choose("keep")}
        >
          Оставить все
        </button>
        {prompt.conflicts.some((c) => !c.eventB) ? (
          <p>Личные встречи Google останутся без изменений.</p>
        ) : (
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => choose("replace")}
          >
            Убрать из плана перечисленные ({prompt.conflicts.length}) и выбрать
            это
          </button>
        )}
        <button
          type="button"
          className="btn"
          disabled={busy}
          onClick={() => choose("saved")}
        >
          Сохранить это на потом
        </button>
        <button type="button" className="btn" disabled={busy} onClick={back}>
          Вернуться к редактированию
        </button>
      </div>
    </div>
  );
}
