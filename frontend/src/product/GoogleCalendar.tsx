import { useEffect, useState } from "react";
import { request } from "./api";

type Status = {
  available: boolean;
  connected: boolean;
  target: "app" | "primary";
  mode: "plan" | "overview";
  lastSync: string | null;
  error: string;
  needsReconnect: boolean;
};
export function GoogleCalendar() {
  const [status, setStatus] = useState<Status | null>(null);
  const [mode, setMode] = useState<"plan" | "overview">("plan");
  const [target, setTarget] = useState<"app" | "primary">("primary");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let alive = true;
    async function refresh() {
      try {
        const value = await request<Status>("me/google");
        if (alive) setStatus(value);
      } catch (e) {
        if (alive)
          setError(
            e instanceof Error
              ? e.message
              : "Не удалось получить состояние Google",
          );
      }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 30000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось подключить Google");
    } finally {
      setBusy(false);
    }
  }
  const result = new URLSearchParams(window.location.search).get("google");
  return (
    <section className="product-panel">
      <h2>Google Calendar</h2>
      <p>
        Согласованные мероприятия, в которых вы участвуете, автоматически добавляются в основной
        личный календарь Google. Доступ к Gmail не запрашивается.
      </p>
      {result === "connected" && (
        <p role="status">
          Google подключён. Первую синхронизацию выполнит сервер.
        </p>
      )}
      {result === "denied" && (
        <p role="status">Подключение отменено. Доступ не предоставлен.</p>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      {!status ? (
        <p role="status">Проверяем подключение…</p>
      ) : !status.available ? (
        <p className="notice">
          Подключение появится после настройки Google администратором. Сейчас
          можно использовать календарную подписку ниже.
        </p>
      ) : status.connected ? (
        <>
          <p>
            <strong>
              {status.needsReconnect
                ? "Требуется повторное подключение"
                : "Подключён"}
            </strong>{" "}
            ·{" "}
            {status.target === "primary"
              ? "Основной календарь · "
              : "Media Intel · "}
            {status.mode === "overview" ? "Общий обзор" : "Личный план"}
          </p>
          <p className="small muted">
            {status.lastSync
              ? `Последняя синхронизация: ${new Date(status.lastSync).toLocaleString("ru-RU")}`
              : "Ожидает первой синхронизации. Нужен запущенный серверный worker."}
          </p>
          {status.target === "primary" && <p>Занятость проверяется для запланированного участия и примерно раз в две минуты, пока сервис открыт. Повторить проверку можно во вкладке «Моё» раздела «Участие команды».</p>}
          {status.error && (
            <p className="notice" role="status">
              {status.error}
            </p>
          )}
          <p>
            Для смены аккаунта или режима отключите Google и подключите заново.
            После отключения ранее добавленные события останутся в Google и
            перестанут обновляться.
          </p>
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await request("me/google", undefined, "DELETE");
                setStatus(await request<Status>("me/google"));
                window.history.replaceState(null, "", "/");
              })
            }
          >
            Отключить Google
          </button>
          <p className="small muted">
            Разрешение также можно отозвать в настройках безопасности
            Google-аккаунта.
          </p>
        </>
      ) : (
        <>
          <label>
            Куда добавлять события
            <select
              aria-label="Календарь Google"
              value={target}
              onChange={(e) => {
                setTarget(e.target.value as "app" | "primary");
                setMode("plan");
              }}
            >
              <option value="primary">Основной личный календарь</option>
              <option value="app">Отдельный календарь Media Intel</option>
            </select>
          </label>
          {target === "primary" && (
            <p>
              Добавляются события согласованного участия и ранее синхронизированные события личного плана. При снятии участия сервис
              удаляет свою запись. Google запросит разрешение на работу с
              событиями ваших календарей. Сервис сверяет занятость в основном
              календаре без названий и описаний личных встреч. Изменяет только свои записи.
            </p>
          )}
          {target === "app" && (
            <label>
              Что синхронизировать
              <select
                aria-label="Что синхронизировать с Google"
                value={mode}
                onChange={(e) => setMode(e.target.value as "plan" | "overview")}
              >
                <option value="overview">
                  Обзор: конференции на три месяца и ивенты на две недели
                </option>
                <option value="plan">Личный план: только моё участие</option>
              </select>
            </label>
          )}
          <p className="small muted">
            Обзор не блокирует свободное время. Личные заметки не передаются.
            Сервер проверяет изменения примерно раз в две минуты.
          </p>
          <button
            className="btn primary"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                const value = await request<{ url: string }>(
                  "me/google/connect",
                  { mode, target },
                );
                window.location.assign(value.url);
              })
            }
          >
            Подключить Google
          </button>
        </>
      )}
    </section>
  );
}
