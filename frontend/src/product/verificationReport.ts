import type { LocalEntry } from "../domain/local-events";

export const discoveryReasons: Record<string, string> = {
  no_matching_edition: "На просмотренных страницах выпуск не найден",
  invalid_url: "Проверьте ссылку в реестре",
  page_limit: "Выпуск не найден в пределах лимита обхода",
  domain_review: "Организатор перенаправляет на другой домен. Нужна проверка",
  robots_denied: "Правила сайта запрещают обход",
  robots_unavailable: "Не удалось получить правила обхода сайта",
  timeout: "Истекло время ожидания ответа",
  read_error: "Не удалось прочитать страницу",
  invalid_xml: "Не удалось разобрать карту сайта или ленту",
  processing_error: "Ошибка обработки сайта",
  pdf_invalid: "Не удалось прочитать PDF",
  pdf_timeout: "Превышено время обработки PDF",
  pdf_no_text: "В PDF нет доступного текста",
  pdf_encrypted: "PDF защищён паролем",
  render_failed: "Не удалось загрузить содержимое через браузер",
  render_invalid: "Браузер вернул слишком большую страницу или изменился адрес",
};

type Row = Pick<LocalEntry, "editionId" | "title" | "announcement" | "verificationStatus" | "verificationIssues">;

function category(entry: Row) {
  switch (entry.verificationStatus) {
    case "verified": return "Подтверждены";
    case "disputed": return "Есть расхождения";
    case "stale": return "Нужна свежая проверка";
    case "cancelled": return "Отменены";
  }
  const page = entry.announcement;
  if (!page) return "Ожидают поиска";
  if (page.status === "missing") return discoveryReasons[page.reason] ??
    (page.reason.startsWith("http_") ? "Ошибка HTTP " + page.reason.slice(5) : "Страница недоступна");
  return entry.verificationIssues?.[0] ?? "Проверка ещё не завершена";
}

export function verificationReport(entries: Row[]) {
  const groups = new Map<string, Row[]>();
  const seen = new Set<string>();
  for (const entry of entries) {
    if (!entry.editionId || seen.has(entry.editionId)) continue;
    seen.add(entry.editionId);
    const reason = category(entry);
    const rows = groups.get(reason) ?? [];
    rows.push(entry);
    groups.set(reason, rows);
  }
  return {
    total: seen.size,
    verified: groups.get("Подтверждены")?.length ?? 0,
    groups: [...groups].sort((a, b) => b[1].length - a[1].length),
  };
}
