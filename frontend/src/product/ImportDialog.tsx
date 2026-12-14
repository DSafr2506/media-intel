import { useEffect, useRef, useState } from "react";
import { request } from "./api";

const labels = {
  new: "Новые", update: "Дополнения", existing: "В каталоге",
  duplicate: "Повторы", conflict: "Расхождения", invalid: "Пропущены",
};
type Status = keyof typeof labels;
type Row = {
  index: number; description: string; title: string; sheet: string; row: number; reason: string;
  status: Status; date: string; city: string; website: string;
};
type Report = { token: string; counts: Partial<Record<Status, number>>; rows: Row[]; year: number };
type Result = { created: number; updated: number };
const selectable = (row: Row) => row.status === "new" || row.status === "update";

export function ImportDialog({ close, refresh }: {close: () => void; refresh: () => Promise<void>}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [file, setFile] = useState<File>();
  const [report, setReport] = useState<Report>();
  const [result, setResult] = useState<Result>();
  const [selected, setSelected] = useState<number[]>([]);
  const [filter, setFilter] = useState<Status | "all">("all");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const node = ref.current!;
    node.showModal();
    return () => node.close();
  }, []);
  const available = report?.rows.filter(selectable) ?? [];
  const visible = report?.rows.filter(row => filter === "all" || row.status === filter);
  async function preview(next: File) {
    setFile(next);
    setError("");
    setReport(undefined);
    setFilter("all");
    setSelected([]);
    const ext = next.name.split(".").pop()?.toLowerCase();
    if (!ext || !["xlsx","csv","docx","pdf","txt"].includes(ext) || !next.size || next.size > 5000000) {
      setError("Выберите непустой документ поддерживаемого формата до 5 МБ.");
      return;
    }
    setBusy(true);
    try {
      const data = await request<Report>("imports/" + ext + "/preview", next, "POST", 45000);
      setReport(data);
      setSelected(data.rows.filter(row => row.status === "new").map(row => row.index));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function apply() {
    if (!file || !report || !selected.length) return;
    setBusy(true);
    setError("");
    try {
      const ext = file.name.split(".").pop()!.toLowerCase();
      const saved = await request<Result>("imports/" + ext + "/apply", file, "POST", 45000,
        {token: report.token, rows: selected});
      setResult(saved);
      await refresh();
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return <dialog ref={ref} className="product-dialog import-dialog" aria-labelledby="import-title"
    onCancel={e => { e.preventDefault(); if (!busy) close(); }}>
    <div className="product-dialog-top">
      <h2 id="import-title">Загрузить мероприятия</h2>
      <button className="btn" disabled={busy} onClick={close}>Закрыть</button>
    </div>
    {result ? <section role="status">
      <h3>Импорт завершён</h3>
      <p>Добавлено {result.created} · дополнено {result.updated}</p>
      <p>Проверка реестра поставлена в очередь. До подтверждения данные остаются предварительными.</p>
    </section> : <>
      <p className="muted small">Конференции и саммиты · XLSX, CSV, DOCX, текстовый PDF или TXT · до 5 МБ и 500 строк.</p>
      <details>
        <summary>Как подготовить документ</summary>
        <p>В таблице укажите «Название», «Год», при наличии — «Официальный сайт», «Страна», «Город», «Дата», «Описание». Дата — ДД.ММ.ГГГГ или номер дня и отдельный столбец «Месяц».</p>
        <p>В тексте укажите по одному событию в строке, например «Форум технологий 2027 — Москва — https://example.org/forum». Распознаются первые 100 страниц PDF до 500 000 символов. Сканы без текста не поддерживаются.</p>
      </details>
      <input type="file" aria-label="Документ с мероприятиями" disabled={busy} accept=".xlsx,.csv,.docx,.pdf,.txt"
        onChange={e => { const next = e.target.files?.[0]; e.target.value = ""; if (next) void preview(next); }} />
      {file && <div className="small">{file.name}</div>}
      {busy && <p role="status">{report ? "Сохраняем выбранные карточки…" : "Сверяем документ с каталогом…"}</p>}
      {report && <>
        <div className="import-filters">
          <button className="btn" aria-pressed={filter === "all"} onClick={() => setFilter("all")}>Все строки · {report.rows.length}</button>
          {(Object.keys(labels) as Status[]).map(key => <button key={key} className="btn"
            aria-pressed={filter === key} disabled={!report.counts[key]} onClick={() => setFilter(key)}>
            {labels[key]} · {report.counts[key] ?? 0}
          </button>)}
        </div>
        <p className="small">{available.length
          ? "Выбраны новые записи. Дополнения заполняют только пустые поля предварительных карточек. После сохранения запустится проверка всего реестра."
          : "Нет доступных изменений. Каталог остаётся без изменений."}</p>
        <div className="import-rows">
          {visible?.map(row => <label key={row.index} className="checkbox-label">
            {selectable(row) && <input type="checkbox" checked={selected.includes(row.index)} disabled={busy}
              onChange={() => setSelected(ids => ids.includes(row.index) ? ids.filter(i => i !== row.index) : [...ids, row.index])}/>}
            <span>
              <small>{labels[row.status]} · {row.sheet}, строка {row.row}</small>
              <strong>{row.title}</strong>
              <small>{[row.date, row.city, row.website].filter(Boolean).join(" · ")}</small>
              {selectable(row) && row.description && <small>{row.description}</small>}
              {row.reason && row.status !== "existing" && <small>{row.reason}</small>}
            </span>
          </label>)}
        </div>
        {available.length > 0 && <div className="row">
          <button className="btn" disabled={busy} onClick={() => setSelected(selected.length ? [] : available.map(r => r.index))}>
            {selected.length ? "Снять весь выбор" : "Выбрать все доступные"}
          </button>
          <button className="btn primary" disabled={!selected.length || busy} onClick={() => void apply()}>
            Импортировать · {selected.length}
          </button>
        </div>}
      </>}
      {error && <p role="alert" className="notice error">{error}</p>}
    </>}
  </dialog>;
}
