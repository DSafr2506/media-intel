/// <reference types="vite/client" />
import { useEffect, useRef, useState, type ReactNode } from "react";

type InstallPrompt = Event & { prompt(): Promise<void> };
let deferred: InstallPrompt | undefined;
if (import.meta.env.PROD && typeof window !== "undefined" && window.isSecureContext) {
  window.addEventListener("beforeinstallprompt", event => {
    event.preventDefault();
    deferred = event as InstallPrompt;
  });
  window.addEventListener("appinstalled", () => {
    deferred = undefined;
  });
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("./sw.js", { updateViaCache: "none" })
      .catch(error => console.warn("Service worker registration failed", error));
  }
}

export function Install() {
  const [installed, setInstalled] = useState(() => matchMedia("(display-mode: standalone)").matches);
  const help = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const done = () => setInstalled(true);
    window.addEventListener("appinstalled", done);
    return () => window.removeEventListener("appinstalled", done);
  }, []);
  if (installed || !import.meta.env.PROD) return null;
  async function install() {
    const prompt = deferred;
    if (prompt) {
      deferred = undefined;
      try {
        await prompt.prompt();
        return;
      } catch { /* The browser may have revoked the prompt. */ }
    }
    help.current?.showModal();
  }
  return <>
    <button className="btn install-app" onClick={install}>Установить</button>
    <dialog className="product-dialog install-help" ref={help} aria-label="Установка Media Intel">
      <h2>Media Intel на главном экране</h2>
      {!window.isSecureContext && <p>Откройте сервис по HTTPS для установки.</p>}
      <p><strong>iPhone</strong> · В Safari нажмите «Поделиться» → «На экран Домой» → «Добавить».</p>
      <p><strong>Android</strong> · В меню Chrome выберите «Добавить на главный экран» → «Установить».</p>
      <p>Для работы с мероприятиями нужен интернет.</p>
      <button className="btn" onClick={() => help.current?.close()}>Закрыть</button>
    </dialog>
  </>;
}

const paths = {
  overview: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  conference: "M3 5h18v12H3z M12 17v4 M7 21h10 M7 13l4-4 3 3 3-3",
  local: "M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0 M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  plan: "M5 3h14v18l-7-5-7 5z",
  settings: "M3 7h3m6 0h9M3 17h9m6 0h3 M12 7a3 3 0 1 1-6 0 3 3 0 1 1 6 0 M18 17a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
};
export function TabIcon({ id }: { id: keyof typeof paths }) {
  return <svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" strokeLinecap="round">
    <path d={paths[id]} />
  </svg>;
}

export function Filters({ children, count, reset, results }: {
  children: ReactNode; count: number; reset: () => void; results: number;
}) {
  const [mobile, setMobile] = useState(() => matchMedia("(max-width: 700px)").matches);
  const sheet = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const query = matchMedia("(max-width: 700px)");
    const change = () => setMobile(query.matches);
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, []);
  if (!mobile) return <>{children}</>;
  return <>
    <button className="btn" onClick={() => sheet.current?.showModal()}>
      Фильтры{count > 0 && " · " + count}
    </button>
    <dialog className="product-dialog filter-sheet" ref={sheet} aria-label="Фильтры">
      <div className="product-dialog-top">
        <h2>Фильтры</h2>
        <button className="btn" onClick={reset}>Сбросить</button>
      </div>
      {children}
      <button className="btn primary" onClick={() => sheet.current?.close()}>Показать · {results}</button>
    </dialog>
  </>;
}
