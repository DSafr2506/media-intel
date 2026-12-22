import { useEffect, useRef, useState } from "react";
import type { ImportDocument } from "./contracts.generated";
import { ApiError, request } from "./api";
import { talkRoles, talkStatuses, talkTime } from "./TeamTalks";

const labels = {
  new: "Новые", update: "Дополнения", existing: "В каталоге",
  duplicate: "Повторы", conflict: "Расхождения", invalid: "Пропущены",
};
type Status = keyof typeof labels;
type ImportedTalk = { employeeName: string; role: keyof typeof talkRoles; title: string; status: keyof typeof talkStatuses; startsAt?: string };
type Row = {
  aiQuote?: string; filename?: string; index: number; description: string; title: string; sheet: string; row: number; reason: string;
  aiModel?: { name: string; fallback: boolean };
  status: Status; date: string; city: string; website: string;
  talks?: ImportedTalk[];
  talkChanges?: { employeeName: string; title: string; before: string | null; after: string }[];
  zone?: string;
  scheduleChange?: { before: string; after: string; beforeEnd: string; afterEnd: string;
    beforeAllDay: boolean; afterAllDay: boolean; beforeZone: string; afterZone: string };
};
type Report = { token: string; counts: Partial<Record<Status, number>>; rows: Row[]; year: number };
type Result = { created: number; updated: number; queued: boolean; talksAdded?: number; talksChanged?: number };
const selectable = (row: Row) => row.status === "new" || row.status === "update";

type Upload = { name: string; id?: string; status: string; error?: string };
type Batch = { status: string; documents: ImportDocument[] };
const base = "imports/batches";
const extensions = ["xlsx", "csv", "docx", "pdf", "txt"];
const modes = { conference: extensions, internal: ["docx"], program: ["docx", "pdf", "txt"] };

export function ImportDialog({ open, close, refresh, onInternalImport }: {
  open: boolean; close: () => void; refresh: () => Promise<void>; onInternalImport?: (hasTalks: boolean) => void;
}) {
  const [mode, setMode] = useState<keyof typeof modes>("conference");
  const [ai, setAi] = useState(false);
  const [staffNames, setStaffNames] = useState("");
  const [options, setOptions] = useState<{
    aiEnabled: boolean; model: string; provider: string; year: number;
    fallback?: { provider: string; model: string } | null;
  }>();
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    request<NonNullable<typeof options>>("imports/options")
      .then(value => { if (!cancelled) setOptions(value); })
      .catch(() => { if (!cancelled) setOptions(undefined); });
    return () => { cancelled = true; };
  }, [open]);
  const ref = useRef<HTMLDialogElement>(null);
  const [path, setPath] = useState("");
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [report, setReport] = useState<Report>();
  const [result, setResult] = useState<Result>();
  const [selected, setSelected] = useState<number[]>([]);
  const [filter, setFilter] = useState<Status | "all">("all");
  const [error, setError] = useState("");
  const [phase, setPhase] = useState<"idle" | "upload" | "process" | "save">("idle");
  const busy = phase !== "idle";
  const active = useRef(0);

  useEffect(() => {
    const node = ref.current!;
    if (open) node.showModal();
    else setAi(false);
    return () => node.close();
  }, [open]);
  useEffect(() => () => { active.current++; }, []);

  const available = report?.rows.filter(selectable) ?? [];
  const visible = report?.rows.filter(row => filter === "all" || row.status === filter);
  const completed = uploads.filter(u => u.error || u.status === "Повтор" || u.status.startsWith("Готово")).length;

  function reset() {
    active.current++;
    setPath("");
    setUploads([]);
    setReport(undefined);
    setResult(undefined);
    setFilter("all");
    setSelected([]);
    setError("");
    setPhase("idle");
  }

  async function check(url: string, run: number) {
    setPhase("process");
    setError("");
    try {
      let batch = await request<Batch>(url + "/process", {});
      while (run === active.current) {
        setUploads(list => list.map(item => {
          const doc = batch.documents.find(d => d.documentId === item.id);
          if (!doc) return item;
          return { ...item, error: doc.error ?? undefined,
            status: doc.status === "processed" ? "Готово · строк " + doc.rowsFound
              : doc.status === "processing" ? "Обработка" : "В очереди" };
        }));
        if (batch.status === "failed") return;
        if (batch.status === "completed") throw new Error("Партия уже импортирована. Обновите каталог.");
        if (batch.status === "ready" || batch.status === "partial") break;
        await new Promise(resolve => setTimeout(resolve, 750));
        if (run !== active.current) return;
        batch = await request<Batch>(url);
      }
      if (run !== active.current) return;
      const data = await request<Report>(url + "/preview", undefined, "GET", 45000);
      if (run !== active.current) return;
      setReport(data);
      setSelected(data.rows.filter(r => r.status === "new" && !r.aiQuote).map(r => r.index));
    } catch (e) {
      if (run === active.current) setError((e as Error).message);
    } finally {
      if (run === active.current) setPhase("idle");
    }
  }

  async function preview(files: File[]) {
    if (files.length > 10) {
      setError("Выберите до 10 документов за один раз.");
      return;
    }
    reset();
    const run = active.current;
    const allowExternalAi = mode !== "internal" && ai && !!options?.aiEnabled;
    setAi(false);
    const items: Upload[] = files.map(file => ({
      name: file.name, status: "Ожидает загрузки",
      error: !modes[mode].includes(file.name.split(".").pop()!.toLowerCase())
        ? "Формат не поддерживается" : !file.size || file.size > 5000000
        ? "Нужен непустой файл до 5 МБ" : undefined,
    }));
    setUploads(items);
    if (items.every(i => i.error)) return;
    setPhase("upload");
    try {
      const key = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
      const { batchId } = await request<{ batchId: string }>(base, {
        allowExternalAi, mode, staffNames: mode === "program" ? staffNames : undefined,
      }, "POST", 15000,
        { "Idempotency-Key": key });
      const url = base + "/" + batchId;
      if (run !== active.current) return;
      setPath(url);
      let cursor = 0;
      const queue = [...items];
      async function send() {
        while (cursor < files.length && run === active.current) {
          const index = cursor++;
          const file = files[index];
          if (queue[index].error) continue;
          queue[index] = { name: file.name, status: "Загрузка…" };
          setUploads([...queue]);
          try {
            const upload = await request<{ documentId: string; duplicate: boolean }>(
              url + "/files", file, "POST", 45000, { "X-Filename": encodeURIComponent(file.name) });
            queue[index] = upload.duplicate ? { name: file.name, status: "Повтор" }
              : { name: file.name, status: "В очереди", id: upload.documentId };
          } catch (e) {
            queue[index] = { name: file.name, status: "", error: (e as Error).message };
          }
          if (run === active.current) setUploads([...queue]);
        }
      }
      await Promise.all([send(), send()]);
      if (run !== active.current) return;
      if (queue.some(i => i.id)) await check(url, run);
      else {
        await request(url, undefined, "DELETE");
        setPath("");
        setPhase("idle");
      }
    } catch (e) {
      if (run === active.current) {
        setError((e as Error).message);
        setPhase("idle");
      }
    }
  }

  async function clearBatch() {
    active.current++;
    try {
      if (path) await request(path, undefined, "DELETE");
      reset();
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return reset();
      setPhase("idle");
      setError((e as Error).message);
    }
  }

  async function apply() {
    if (!report || !selected.length) return;
    setPhase("save");
    setError("");
    try {
      const saved = await request<Result>(path + "/apply", selected, "POST", 45000,
        {"If-Match": report.token});
      setResult(saved);
      if (mode !== "conference") onInternalImport?.(!!(saved.talksAdded || mode === "program"));
      await refresh();
    } catch (e) { setError((e as Error).message); }
    finally { setPhase("idle"); }
  }

  function dismiss() {
    if (result) reset();
    close();
  }

  return <dialog ref={ref} className="product-dialog import-dialog" aria-labelledby="import-title"
    onCancel={e => { e.preventDefault(); if (phase !== "save") dismiss(); }}>
    <div className="product-dialog-top">
      <h2 id="import-title">Загрузить мероприятия</h2>
      <button className="btn" disabled={phase === "save"} onClick={dismiss}>Закрыть</button>
    </div>
    {result ? <section role="status">
      <h3>Импорт завершён</h3>
      <p>Добавлено {result.created} · дополнено {result.updated}</p>
      {result.talksAdded || result.talksChanged ? <p>
        {!!result.talksAdded && `Добавлено выступлений — ${result.talksAdded}. `}
        {!!result.talksChanged && `Уточнено время выступлений — ${result.talksChanged}. `}
        Проверьте их в «Повестке» и «Участии команды».
      </p>
        : <p>{result.queued ? "Проверка реестра поставлена в очередь." : "Внутренние мероприятия доступны в разделе «Ивенты» и календаре."}</p>}
    </section> : <>
      {!uploads.length && <label>
        Что загружаем
        <select value={mode} onChange={e => { setMode(e.target.value as typeof mode); setAi(false); }}>
          <option value="conference">Конференции и саммиты</option>
          <option value="internal">Внутренние мероприятия и выступления</option>
          <option value="program">Программа мероприятий · разбор ИИ</option>
        </select>
      </label>}
      {mode === "internal" && <p><a href="/downloads/internal-event-template.docx">Скачать шаблон DOCX</a>. Укажите выступления под таблицей нужного мероприятия. Файл обрабатывается локально.</p>}
      {mode === "program" && <p className="small">DOCX, текстовый PDF или TXT. Укажите название, организатора, дату с годом и формат. При переносе мероприятия укажите и прежнюю дату. Проверьте извлечённые сведения перед импортом.</p>}
      {mode === "program" && !uploads.length && <label>
        Имена сотрудников для отбора
        <textarea rows={3} maxLength={5000} value={staffNames} onChange={e => setStaffNames(e.target.value)}
          placeholder="По одному имени на строку, как в программе" />
        <small>Пустой список включает в предпросмотр всех выступающих из файла.</small>
      </label>}
      {mode === "conference" && <>
      <p className="muted small">Конференции и саммиты · XLSX, CSV, DOCX, текстовый PDF или TXT · до 10 файлов по 5 МБ и 500 строк, всего до 2 000 строк.</p>
      <details>
        <summary>Как подготовить документ</summary>
        <p>В таблице укажите «Название», «Год», при наличии — «Официальный сайт», «Страна», «Город», «Дата», «Описание». Дата — ДД.ММ.ГГГГ или номер дня и отдельный столбец «Месяц».</p>
        <p>В тексте укажите по одному событию в строке, например «Форум технологий 2027 — Москва — https://example.org/forum». Распознаются первые 100 страниц PDF до 500 000 символов. Сканы без текста не поддерживаются.</p>
      </details>
      </>}
      {mode !== "internal" && !uploads.length && options?.aiEnabled && <div className="import-ai">
        <label className="checkbox-label">
          <input type="checkbox" checked={ai} onChange={e => setAi(e.target.checked)} />
          Разрешить ИИ разобрать текст этой загрузки
        </label>
        <p className="small">Текст из PDF, DOCX и TXT будет передан {options.provider} ({options.model}) по частям.
          {options.fallback && ` Если основной маршрут не обработает запрос, текст может быть отправлен в ${options.fallback.provider} (${options.fallback.model}).`}
          {mode === "program" ? " Убедитесь, что документ и имена выступающих можно передать провайдеру." :
            " Выбирайте только документы, которые разрешено передавать. Excel и CSV обрабатываются локально."}</p>
        {ai && <p className="small">Проверьте цитаты и выберите нужные события за {options.year} год вручную.</p>}
      </div>}
      {mode === "program" && options && !options.aiEnabled && <p role="status">ИИ отключён на сервере.</p>}
      {!uploads.length && <input type="file" multiple aria-label="Документ с мероприятиями"
        disabled={busy || (mode === "program" && !(options?.aiEnabled && ai))}
        accept={modes[mode].map(ext => "." + ext).join(",")}
        onChange={e => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) void preview(files);
        }} />}
      {uploads.length > 0 && <section className="batch-progress" aria-label="Документы">
        <strong role="status">Обработано {completed} из {uploads.length}</strong>
        <progress value={completed} max={uploads.length} aria-label="Обработка документов" />
        {uploads.map((file, i) => <div key={i} className="batch-file">
          <span>{file.name}</span>
          <span className={file.error ? "error" : "muted"}>{file.error || file.status}</span>
        </div>)}
        {report && <p className="small">Предпросмотр доступен в течение часа с начала загрузки.</p>}
        {busy && phase !== "save" && <p className="small">Можно закрыть окно и вернуться к загрузке в этой вкладке. Не обновляйте страницу.</p>}
        {phase !== "save" && <button className="btn" disabled={phase === "upload" && !path}
          onClick={clearBatch}>{busy ? "Отменить обработку" : "Выбрать другие документы"}</button>}
        {path && error && !busy && <button className="btn" onClick={() => check(path, active.current)}>Обновить результаты</button>}
      </section>}
      {phase === "save" && <p role="status">Сохраняем выбранные карточки…</p>}
      {report && <>
        <div className="import-filters">
          <button className="btn" aria-pressed={filter === "all"} onClick={() => setFilter("all")}>Все строки · {report.rows.length}</button>
          {(Object.keys(labels) as Status[]).map(key => <button key={key} className="btn"
            aria-pressed={filter === key} disabled={!report.counts[key]} onClick={() => setFilter(key)}>
            {labels[key]} · {report.counts[key] ?? 0}
          </button>)}
        </div>
        <p className="small">{available.length
          ? mode !== "conference" ? "Проверьте даты и выступления. Выберите мероприятия, которые хотите добавить или дополнить."
            : "Результаты ИИ требуют вашего выбора. Дополнения заполняют только пустые поля. После сохранения начнётся проверка реестра."
          : "Нет доступных изменений. Каталог остаётся без изменений."}</p>
        <div className="import-rows">
          {visible?.map(row => <label key={row.index} className="checkbox-label">
            {selectable(row) && <input type="checkbox" checked={selected.includes(row.index)} disabled={busy}
              onChange={() => setSelected(ids => ids.includes(row.index) ? ids.filter(i => i !== row.index) : [...ids, row.index])}/>}
            <span>
              <small>{labels[row.status]} · {row.filename} · {row.sheet}, строка {row.row}</small>
              <strong>{row.title}</strong>
              <small>{[row.date, row.city, row.website].filter(Boolean).join(" · ")}</small>
              {selectable(row) && row.description && <small>{row.description}</small>}
              {row.scheduleChange && <small className="import-talks">
                Даты мероприятия изменились. Было {talkTime(row.scheduleChange.before, row.scheduleChange.beforeZone, row.scheduleChange.beforeAllDay)}.
                Стало {talkTime(row.scheduleChange.after, row.scheduleChange.afterZone, row.scheduleChange.afterAllDay)}.
                {!row.scheduleChange.afterAllDay && ` Новое окончание — ${talkTime(row.scheduleChange.afterEnd, row.scheduleChange.afterZone)}.`}
              </small>}
              {!!row.talks?.length && <span className="import-talks">
                <small>Новые выступления — {row.talks.length}</small>
                {row.talks.map(talk =>
                  <small key={JSON.stringify([talk.employeeName, talk.role, talk.title])}>
                    {talk.employeeName} · {talkRoles[talk.role]} «{talk.title}» · {talkStatuses[talk.status]}
                    {talk.startsAt && ` · ${talkTime(talk.startsAt, row.zone)}`}
                  </small>)}
              </span>}
              {!!row.talkChanges?.length && <span className="import-talks">
                {row.talkChanges.map(talk => <small key={JSON.stringify([talk.employeeName, talk.title, talk.after])}>
                  {talk.employeeName} · «{talk.title}».
                  {talk.before && ` Было ${talkTime(talk.before, row.zone)}.`}
                  {` Новое время — ${talkTime(talk.after, row.zone)}.`}
                </small>)}
              </span>}
              {row.aiQuote && <small className="import-evidence">ИИ · цитата из документа «{row.aiQuote}»</small>}
              {row.aiModel && <small>Модель {row.aiModel.name}{row.aiModel.fallback && " · резервный маршрут"}</small>}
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
