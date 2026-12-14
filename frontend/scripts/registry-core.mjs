// Чистое преобразование строк реестра. Используется скриптом импорта и тестами.

export const HEADERS = [
  '№', 'Год', 'Квартал', 'Месяц', 'Дата', 'География', 'Страна', 'Город', 'Название конференции',
  'Тематика', 'Описание', 'Официальный сайт', 'Стоимость участия', 'Достоверность информации',
  'Этап организации', 'Комментарий', 'Источник / сведения исходного аудита',
];
const COLS = 'ABCDEFGHIJKLMNOPQ'.split('');

const norm = (s) => String(s ?? '').trim().replace(/\s+/g, ' ').toLowerCase();

function count(list, pick) {
  const out = {};
  for (const x of list) {
    const k = pick(x) || '(пусто)';
    out[k] = (out[k] ?? 0) + 1;
  }
  return out;
}

function checkHeader(header, sheet) {
  const bad = HEADERS.filter((h, i) => norm(header[i]) !== norm(h));
  if (bad.length) throw new Error(`заголовок листа «${sheet}» не совпадает: ${bad.join(', ')}`);
}

function firstUrl(text) {
  const m = /https?:\/\/[^\s,;)]+/i.exec(text ?? '');
  return m ? m[0] : undefined;
}

export function parseRegistryRows({ header, rows, chinaHeader, chinaRows }) {
  checkHeader(header, 'Все конференции');
  const warnings = [];
  const data = rows.filter((r) => r.cells.some(Boolean));
  const seen = new Set();
  const editions = data.map(({ row, cells }) => {
    const [num, year, quarter, month, dateRaw, geography, country, city, title, topic, description, website, priceRaw, reliability, stage, comment, audit] = cells;
    if (!num) throw new Error(`строка ${row}: пустой №`);
    if (seen.has(num)) throw new Error(`строка ${row}: повтор № ${num}`);
    seen.add(num);
    if (!title) throw new Error(`строка ${row}: пустое название`);
    if (!/^\d{4}$/.test(year)) throw new Error(`строка ${row}: год «${year}»`);
    return {
      id: `registry-${year}-${num}`,
      origin: 'registry',
      number: Number(num),
      title,
      year: Number(year),
      quarter,
      month,
      dateRaw,
      geography,
      country,
      city,
      topic,
      description,
      website: website || undefined,
      priceRaw,
      reliabilityLabel: reliability,
      stage,
      comment: comment || undefined,
      auditRaw: audit || undefined,
      auditUrl: firstUrl(audit),
      sourceRef: { sheet: 'Все конференции', row },
      raw: Object.fromEntries(COLS.map((c, i) => [c, cells[i]])),
    };
  });

  // Лист «Китай» — только сверка: записи уже есть на основном листе.
  let chinaMatched = 0;
  const chinaCountry = {};
  if (chinaHeader) {
    checkHeader(chinaHeader, 'Китай');
    const china = chinaRows.filter((r) => r.cells.some(Boolean));
    for (const { row, cells } of china) {
      chinaCountry[cells[6]] = (chinaCountry[cells[6]] ?? 0) + 1;
      const same = editions.filter((e) => norm(e.title) === norm(cells[8]));
      const eq = same.length === 1 && COLS.slice(1).every((c, i) => norm(same[0].raw[c]) === norm(cells[i + 1]));
      if (eq) {
        chinaMatched++;
        (same[0].duplicateRefs ??= []).push({ sheet: 'Китай', row });
      }
      else warnings.push(`Китай, строка ${row}: нет однозначного совпадения с основным листом`);
    }
    if (china.length === 0) warnings.push('лист «Китай» пуст');
  } else {
    warnings.push('лист «Китай» не найден');
  }

  const titles = count(editions, (e) => `${norm(e.title)}|${e.year}`);
  for (const [k, n] of Object.entries(titles)) if (n > 1) warnings.push(`повтор названия и года: ${k}`);

  const summary = {
    total: editions.length,
    geography: count(editions, (e) => e.geography),
    quarters: count(editions, (e) => e.quarter),
    reliability: count(editions, (e) => e.reliabilityLabel),
    stage: count(editions, (e) => e.stage),
    tbd: editions.filter((e) => norm(e.dateRaw) === 'tbd').length,
    priceUnknown: editions.filter((e) => norm(e.priceRaw) === 'стоимость уточняется').length,
    china: { rows: chinaRows.filter((r) => r.cells.some(Boolean)).length, matched: chinaMatched, countries: chinaCountry },
  };
  return { editions, summary, warnings };
}
