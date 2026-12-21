import { useEffect, useState } from "react";
import { request } from "./api";
import type { CalendarConflict } from "./contracts.generated";

type Availability = {
  status: "checked" | "inactive" | "unavailable" | "empty";
  checkedAt?: string;
  conflicts: CalendarConflict[];
};

export function useGoogleBusy(key: string, enabled: boolean) {
  const [data, setData] = useState<Availability>();
  const [checking, setChecking] = useState(false);
  const [revision, retry] = useState(0);
  useEffect(() => {
    setData(undefined);
    if (!enabled) return;
    let alive = true;
    async function check() {
      setChecking(true);
      try {
        const result = await request<Availability>(
          "me/google/busy",
          undefined,
          "GET",
          20000,
        );
        if (alive) setData(result);
      } catch {
        if (alive) setData({ status: "unavailable", conflicts: [] });
      } finally {
        if (alive) setChecking(false);
      }
    }
    void check();
    const timer = setInterval(() => {
      if (!document.hidden) void check();
    }, 120000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [key, enabled, revision]);
  return { data, checking, refresh: () => retry((i) => i + 1) };
}

export function GoogleBusy({
  data,
  checking,
  refresh,
}: ReturnType<typeof useGoogleBusy>) {
  if (!data || data.status === "inactive" || data.status === "empty")
    return null;
  return (
    <section className="row schedule-panel">
      <span role="status">
        {data.status === "unavailable" ? (
          "Не удалось проверить занятость в Google. Проверьте подключение в настройках."
        ) : (
          <>
            Основной календарь Google ·{" "}
            {new Date(data.checkedAt!).toLocaleTimeString("ru-RU")} ·{" "}
            {data.conflicts.length
              ? "Совпадений: " + data.conflicts.length
              : "Пересечений нет"}
          </>
        )}
      </span>
      <button className="btn" disabled={checking} onClick={refresh}>
        {checking ? "Проверка…" : "Проверить Google Calendar"}
      </button>
    </section>
  );
}
