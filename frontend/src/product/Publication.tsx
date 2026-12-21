import { DeadlineBadge } from "./Deadlines";
import { GeographyBadge } from "./Geography";
import { useEffect, useRef, useState } from "react";
import {
  cityLabel,
  entryWhen,
  TOPICS,
  type Service,
} from "../domain/local-events";
import { request } from "./api";
import type { LiveEntry } from "./Product";
import {
  blocks,
  channels,
  defaults,
  formats,
  geography,
  periods as ranges,
  presets,
  range,
  sections,
  services,
  styles,
  type Choice,
  type Library,
  type Options,
  type Period,
  type Periods,
  type Template,
} from "./publicationOptions";
export type { Periods } from "./publicationOptions";

type Selection = { ids: string[]; clashes: string[] };
type Post = {
  parts: string[];
  count: number;
  summaryCount: number;
  signature: string;
};
const path = "me/publication";
const toggle = (values: string[], v: string) =>
  values.includes(v) ? values.filter((x) => x !== v) : [...values, v];
const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "Не удалось выполнить действие";
function Select({
  label,
  values,
  value,
  change,
}: {
  label: string;
  values: Record<string, string>;
  value: string | number;
  change: (v: string) => void;
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => change(e.target.value)}>
        {Object.entries(values).map(([v, name]) => (
          <option key={v} value={v}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}

export function Publication({
  entries,
  periods,
  initial,
  close,
}: {
  entries: LiveEntry[];
  periods: Periods;
  initial: Service;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [opt, setOpt] = useState(() => defaults(periods, initial));
  const [period, setPeriod] = useState<Period>(
    initial === "conference" ? "quarter" : "fortnight",
  );
  const [selection, setSelection] = useState<
    (Selection & { key: string }) | null
  >(null);
  const [picks, setPicks] = useState<string[] | null>(null);
  const [library, setLibrary] = useState<Library>({
    templates: [],
    history: [],
  });
  const [name, setName] = useState("");
  const [opening, setOpening] = useState("");
  const [closing, setClosing] = useState("");
  const [instruction, setInstruction] = useState("");
  const [post, setPost] = useState<
    (Post & { choice: Choice; catalog: string }) | null
  >(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [history, setHistory] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const available = entries.filter((e) => !e.isDemo);
  const catalog = JSON.stringify(
    available.map((e) => [e.id, e.revision, e.aiDescription, e.manualConfirmation]),
  );
  const noLocalEvents =
    opt.service === "local" && !available.some((e) => e.service === "local");
  const conferences = available.filter((e) => e.service === "conference");
  const valid =
    periods.start <= opt.start &&
    opt.start <= opt.end &&
    opt.end <= periods.limit;
  const key = JSON.stringify([opt, catalog, refresh]);
  const ready = valid && selection?.key === key;
  const byId = new Map(entries.map((e) => [e.id, e]));
  const options = ready
    ? selection.ids.flatMap((id) => byId.get(id) ?? [])
    : [];
  const cap = opt.format === "single" ? 1 : opt.limit;
  const ids = (
    picks
      ? options.filter((e) => picks.includes(e.id))
      : options.slice(0, cap || options.length)
  ).map((e) => e.id);
  const full = ids.length === Math.min(cap || options.length, options.length);
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    void request<Library>(path)
      .then(setLibrary)
      .catch((e) => setError(errorText(e)));
    return () => node.close();
  }, []);
  useEffect(() => {
    if (!valid || post || history) return;
    let active = true;
    const timer = setTimeout(
      () =>
        void request<Selection>(path + "/selection", {
          ...opt,
          limit: 0,
          format: opt.format === "single" ? "standard" : opt.format,
        })
          .then((result) => {
            if (active) setSelection({ ...result, key });
          })
          .catch((e) => {
            if (active) setError(errorText(e));
          }),
      160,
    );
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [key, valid, post, history]);

  function clear() {
    setMessage("");
    setError("");
  }
  function change(values: Partial<Options>, reset = false) {
    clear();
    setOpt((old) => ({ ...old, ...values }));
    if (reset) setPicks(null);
  }
  function dates(p: Period) {
    setPeriod(p);
    if (p !== "custom") change(range(periods, p), true);
  }
  function apply(t: Template) {
    setPeriod(t.period);
    setOpt({
      ...t.options,
      verifiedOnly: false,
      ...(t.period === "custom" ? {} : range(periods, t.period)),
    });
    setPicks(null);
    setOpening("");
    setClosing("");
    clear();
    setMessage("Применён шаблон «" + t.name + "»");
  }
  function format(f: string) {
    const p =
      f === "weekly"
        ? "week"
        : f === "quarter"
          ? "quarter"
          : f === "reminder"
            ? "year"
            : null;
    if (p) dates(p);
    change(
      {
        format: f,
        sections: blocks(f),
        deadlines: f === "reminder",
        limit: f === "single" ? 1 : 0,
        order: f === "recommend" ? "relevance" : "date",
      },
      true,
    );
  }
  async function run(action: () => Promise<void>) {
    clear();
    setBusy(true);
    try {
      await action();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  async function generate(choice: Choice) {
    const result = await request<Post>(path, choice);
    setPost({ ...result, choice, catalog });
    setOpening(choice.opening);
    setClosing(choice.closing);
    dialog.current?.scrollTo(0, 0);
  }
  const dirty =
    post &&
    (post.choice.opening !== opening || post.choice.closing !== closing);
  async function copy(index: number) {
    if (!post) return;
    const current = await request<Post>(path, post.choice);
    if (current.signature !== post.signature)
      throw new Error(
        "Сведения изменились. Обновите текст перед копированием.",
      );
    try {
      await navigator.clipboard.writeText(current.parts[index]);
    } catch {
      throw new Error("Выделите текст сообщения и скопируйте вручную.");
    }
    setMessage("Скопировано");
  }
  async function save(published: boolean) {
    if (!post) return;
    setLibrary(
      await request<Library>(path + "/history", {
        choice: post.choice,
        signature: post.signature,
        published,
      }),
    );
    setRefresh((n) => n + 1);
    setMessage(published ? "Отмечено как опубликованное" : "Черновик сохранён");
  }
  const stored = library.history.find((h) => h.signature === post?.signature);
  const active = post && post.catalog === catalog;
  return (
    <dialog
      ref={dialog}
      className="product-dialog publication"
      aria-labelledby="publication-title"
      onCancel={close}
    >
      <div className="product-dialog-top">
        <h2 id="publication-title">
          {history
            ? "История публикаций"
            : post
              ? "Предпросмотр публикации"
              : "Публикация для канала"}
        </h2>
        <button className="btn" onClick={close}>
          Закрыть
        </button>
      </div>
      {history ? (
        <>
          <button
            className="btn"
            onClick={() => {
              setHistory(false);
              clear();
            }}
          >
            К настройкам
          </button>
          <p className="small muted">
            Ваши последние 50 сообщений. Копирование не считается публикацией.
          </p>
          {!library.history.length && <p>Сохранённых сообщений пока нет.</p>}
          {library.history.map((h) => (
            <details key={h.signature}>
              <summary>
                {h.published ? "Опубликовано" : "Черновик"} ·{" "}
                {new Date(h.at).toLocaleString("ru-RU")} · {h.choice.ids.length}{" "}
                соб.
              </summary>
              <p className="publication-archive">{h.parts.join("\n\n")}</p>
              <button
                className="btn"
                onClick={() => {
                  const { ids, opening, closing, ...settings } = h.choice;
                  setOpt({ ...settings, excludePublished: false });
                  setPeriod("custom");
                  setPicks(ids);
                  setOpening(opening);
                  setClosing(closing);
                  setHistory(false);
                  clear();
                  setMessage(
                    "Проверьте состав. Недоступные события исключены.",
                  );
                }}
              >
                Собрать заново
              </button>
            </details>
          ))}
        </>
      ) : post ? (
        <>
          <p className="small muted">
            Событий · {post.count} &nbsp; Справок · {post.summaryCount}. Факты
            из карточек защищены от случайных правок.
          </p>
          {!active && (
            <p role="alert">Каталог изменился. Вернитесь к выбору событий.</p>
          )}
          {post.parts.map((part, i) => (
            <div key={i}>
              <label>
                Сообщение {i + 1} из {post.parts.length}
                <textarea
                  className="overview-message"
                  readOnly
                  value={part}
                  onFocus={(e) => e.currentTarget.select()}
                />
              </label>
              <button
                className="btn primary"
                disabled={busy || !active || !!dirty}
                onClick={() => void run(() => copy(i))}
              >
                {post.parts.length === 1
                  ? "Скопировать текст"
                  : `Скопировать часть ${i + 1}`}
              </button>
            </div>
          ))}
          <details>
            <summary>Попросить ИИ отредактировать пост</summary>
            <label>
              Запрос на правку
              <textarea value={instruction} maxLength={500}
                placeholder="Сделай короче и убери эмодзи"
                onChange={(e) => setInstruction(e.target.value)} />
            </label>
            <p className="small muted">ИИ меняет тон и состав дополнительных блоков. Даты, города, описания и дедлайны берутся из карточек.</p>
            <button className="btn" disabled={busy || !active || !!dirty || !instruction.trim()}
              onClick={() => void run(async () => {
                const result = await request<Post & { choice: Choice }>(path + "/edit", {
                  instruction, choice: post.choice, signature: post.signature,
                });
                setPost({ ...result, catalog });
                setInstruction("");
                setMessage("Правки применены к предпросмотру.");
              })}>Обновить предпросмотр</button>
          </details>
          <details>
            <summary>Редактировать вступление и заключение</summary>
            <label>
              Вступление
              <textarea
                value={opening}
                maxLength={500}
                onChange={(e) => setOpening(e.target.value)}
              />
            </label>
            <label>
              Заключение
              <textarea
                value={closing}
                maxLength={500}
                onChange={(e) => setClosing(e.target.value)}
              />
            </label>
            <button
              className="btn"
              disabled={busy || !dirty || !active}
              onClick={() =>
                void run(() => generate({ ...post.choice, opening, closing }))
              }
            >
              Применить правки
            </button>
          </details>
          <div className="row">
            <button
              className="btn"
              disabled={busy}
              onClick={() => {
                setPost(null);
                clear();
              }}
            >
              Изменить подборку
            </button>
            <button
              className="btn"
              disabled={busy || !!dirty || !active}
              onClick={() =>
                void run(() =>
                  generate({
                    ...post.choice,
                    variant: (post.choice.variant + 1) % 3,
                  }),
                )
              }
            >
              Другой вариант
            </button>
            <button
              className="btn"
              disabled={busy || !!dirty || !active || !!stored}
              onClick={() => void run(() => save(false))}
            >
              Сохранить черновик
            </button>
            <button
              className="btn"
              disabled={busy || !!dirty || !active || stored?.published}
              onClick={() => void run(() => save(true))}
            >
              Отметить опубликованным
            </button>
          </div>
          <p className="small muted">
            Отметка нужна для исключения повторов. В канал ничего не
            отправляется.
          </p>
        </>
      ) : (
        <>
          <div className="publication-dates">
            <label>
              Шаблон
              <select
                value=""
                onChange={(e) => {
                  const t = [...presets(periods), ...library.templates].find(
                    (t) => t.id === e.target.value,
                  );
                  if (t) apply(t);
                }}
              >
                <option value="">Выбрать шаблон</option>
                {[...presets(periods), ...library.templates].map((t) => (
                  <option value={t.id} key={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </label>
            <button
              className="btn"
              onClick={() => {
                setHistory(true);
                clear();
              }}
            >
              История · {library.history.length}
            </button>
          </div>
          <div className="publication-dates">
            <Select
              label="Раздел"
              values={services}
              value={opt.service}
              change={(service) => {
                const p = service === "local" ? "fortnight" : "quarter";
                setPeriod(p);
                change({ service, ...range(periods, p) }, true);
              }}
            />
            <Select
              label="Период"
              values={ranges}
              value={period}
              change={(p) => dates(p as Period)}
            />
            {period === "custom" && (
              <>
                <label>
                  С какой даты
                  <input
                    type="date"
                    min={periods.start}
                    max={periods.limit}
                    value={opt.start}
                    onChange={(e) => change({ start: e.target.value })}
                  />
                </label>
                <label>
                  По какую дату
                  <input
                    type="date"
                    min={opt.start}
                    max={periods.limit}
                    value={opt.end}
                    onChange={(e) => change({ end: e.target.value })}
                  />
                </label>
              </>
            )}
            <Select
              label="География"
              values={geography}
              value={opt.geography}
              change={(geography) => change({ geography })}
            />
            <Select
              label="Формат текста"
              values={formats}
              value={opt.format}
              change={format}
            />
            <Select
              label="Стиль"
              values={styles}
              value={opt.style}
              change={(style) => change({ style })}
            />
            <Select
              label="Площадка"
              values={channels}
              value={opt.channel}
              change={(channel) => change({ channel })}
            />
          </div>
          <details>
            <summary>Направления · {opt.topics.length || "Все"}</summary>
            <fieldset>
              {TOPICS.map(([id, label]) => (
                <label key={id} className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={opt.topics.includes(id)}
                    onChange={() => change({ topics: toggle(opt.topics, id) })}
                  />
                  {label}
                </label>
              ))}
            </fieldset>
          </details>
          <details>
            <summary>Фильтры и рекомендации</summary>
            <div className="publication-dates">
              {opt.format !== "single" && (
                <Select
                  label="Количество"
                  values={{
                    0: "Все",
                    1: "Одно",
                    3: "Топ-3",
                    5: "Топ-5",
                    10: "Топ-10",
                  }}
                  value={opt.limit}
                  change={(v) => change({ limit: Number(v) }, true)}
                />
              )}
              <Select
                label="Сортировка"
                values={{
                  date: "По дате",
                  popular: "По интересу команды",
                  relevance: "По релевантности",
                }}
                value={opt.order}
                change={(order) => change({ order })}
              />
              <Select
                label="Стоимость"
                values={{ all: "Любая", free: "Бесплатно", paid: "Платно" }}
                value={opt.cost}
                change={(cost) => change({ cost })}
              />
              <Select
                label="Участие"
                values={{
                  all: "Любой формат",
                  offline: "Очно",
                  online: "Онлайн",
                  hybrid: "Гибридный",
                }}
                value={opt.attendance}
                change={(attendance) => change({ attendance })}
              />
              <Select
                label="Пересечения"
                values={{
                  allow: "Не учитывать",
                  warn: "Предупреждать",
                  avoid: "Исключать",
                }}
                value={opt.overlaps}
                change={(overlaps) => change({ overlaps })}
              />
              <Select
                label="Язык"
                values={{ ru: "Русский", en: "English" }}
                value={opt.language}
                change={(language) => change({ language })}
              />
            </div>
            <p className="small muted">
              Релевантность учитывает совпадение тем и наличие справки. Интерес
              команды определяется по открытым отметкам.
            </p>
            {(["excludePublished", "newOnly", "deadlines"] as const).map(
              (field, i) => (
                <label className="checkbox-label" key={field}>
                  <input
                    type="checkbox"
                    checked={opt[field]}
                    onChange={() => change({ [field]: !opt[field] })}
                  />
                  {
                    [
                      "Скрыть ранее опубликованные",
                      "Впервые подтверждены за 7 дней",
                      "Регистрация заканчивается в течение 7 дней",
                    ][i]
                  }
                </label>
              ),
            )}
          </details>
          <details>
            <summary>Содержание публикации</summary>
            <fieldset>
              {Object.entries(sections).map(([id, label]) => (
                <label key={id} className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={opt.sections.includes(id)}
                    onChange={() =>
                      change({ sections: toggle(opt.sections, id) })
                    }
                  />
                  {label}
                </label>
              ))}
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={opt.emoji}
                  onChange={() => change({ emoji: !opt.emoji })}
                />
                Эмодзи
              </label>
            </fieldset>
            <p className="small muted">
              Добавятся только доступные сведения. Для английского текста
              используем англоязычные цитаты. Названия и адреса сохраняются как
              в источнике.
            </p>
          </details>
          <details>
            <summary>Мои шаблоны</summary>
            <label>
              Название шаблона
              <input
                maxLength={70}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <button
              className="btn"
              disabled={busy || !name.trim() || !valid}
              onClick={() =>
                void run(async () => {
                  setLibrary(
                    await request<Library>(path + "/templates", {
                      name,
                      period,
                      options: opt,
                    }),
                  );
                  setName("");
                  setMessage("Настройки сохранены без списка событий.");
                })
              }
            >
              Сохранить шаблон
            </button>
            {library.templates.map((t) => (
              <div key={t.id} className="row">
                <button className="btn" onClick={() => apply(t)}>
                  {t.name}
                </button>
                <button
                  className="btn"
                  disabled={busy}
                  onClick={() =>
                    void run(async () => {
                      setLibrary(
                        await request<Library>(
                          path + "/templates/" + t.id,
                          undefined,
                          "DELETE",
                        ),
                      );
                    })
                  }
                >
                  Удалить
                </button>
              </div>
            ))}
          </details>
          <p className="small muted">События без даты доступны при любом периоде. В тексте они помечаются «Дата уточняется».</p>
          <p className="small muted">
            События каталога · {opt.start.split("-").reverse().join(".")}–
            {opt.end.split("-").reverse().join(".")}
          </p>
          {!valid ? (
            <p role="alert">Проверьте даты начала и окончания.</p>
          ) : !ready ? (
            <p>Подбираем события…</p>
          ) : !options.length ? (
            <div className="publication-empty">
              <p role="status">
                {noLocalEvents
                  ? `В каталоге на ${periods.start.slice(0, 4)} год пока нет ивентов. Конференции и саммиты собраны отдельно.`
                  : "Нет событий для выбранного периода и фильтров."}
              </p>
              {(noLocalEvents ? conferences.length : available.length) > 0 && (
                <button
                  className="btn"
                  onClick={() => {
                    setPeriod("year");
                    change(
                      {
                        ...defaults(periods, initial),
                        service: noLocalEvents ? "conference" : opt.service,
                        ...range(periods, "year"),
                        channel: opt.channel,
                        style: opt.style,
                        language: opt.language,
                        emoji: opt.emoji,
                      },
                      true,
                    );
                  }}
                >
                  {noLocalEvents
                    ? `Показать конференции до конца года · ${conferences.length}`
                    : "Сбросить фильтры и показать до конца года"}
                </button>
              )}
            </div>
          ) : (
            <>
              <div className="product-dialog-top">
                <strong>
                  Выбрано {ids.length} из {options.length}
                </strong>
                <button
                  className="btn"
                  onClick={() => {
                    clear();
                    setPicks(full ? [] : null);
                  }}
                >
                  {full
                    ? "Снять выбор"
                    : cap
                      ? "Выбрать первые " + cap
                      : "Выбрать все"}
                </button>
              </div>
              <div className="publication-list">
                {options.map((e) => (
                  <label key={e.id} className="checkbox-label">
                    <input
                      type="checkbox"
                      checked={ids.includes(e.id)}
                      disabled={cap > 1 && full && !ids.includes(e.id)}
                      onChange={() => {
                        clear();
                        setPicks(
                          cap === 1 && !ids.includes(e.id)
                            ? [e.id]
                            : toggle(ids, e.id),
                        );
                      }}
                    />
                    <span>
                  <GeographyBadge entry={e} />
                      {e.title}
                      <DeadlineBadge entry={e} />
                      <small>
                        {entryWhen(e)} · {cityLabel(e)} · {e.manualConfirmation ? "Подтверждено вручную" : e.verificationStatus === "verified" ? "Проверено" : "Требует подтверждения"}
                        {selection?.clashes.includes(e.id)
                          ? " · Пересечение"
                          : ""}
                      </small>
                    </span>
                  </label>
                ))}
              </div>
            </>
          )}
          {options.length > 0 && (
            <div className="publication-submit">
              <button
                className="btn primary"
                disabled={busy || !ids.length}
                onClick={() =>
                  void run(() => generate({ ...opt, ids, opening, closing }))
                }
              >
                {busy ? "Подготовка…" : "Сформировать сообщение"}
              </button>
              {!ids.length && <span role="status">Выберите хотя бы одно событие</span>}
            </div>
          )}
        </>
      )}
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
    </dialog>
  );
}
