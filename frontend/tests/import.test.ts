import { describe, it, expect } from 'vitest';
// @ts-expect-error — чистый ESM-модуль скрипта без типов
import { parseRegistryRows, HEADERS } from '../scripts/registry-core.mjs';

function row(n: number, title: string, over: Partial<Record<number, string>> = {}) {
  const cells = [String(n), '2027', 'Q2', 'Май', 'tbd', 'РФ', 'Россия', 'Москва', title, 'ИИ', 'Описание', 'https://ex.ru', 'стоимость уточняется', 'Официальные данные', 'Анонсирована', '', 'https://ex.ru/audit'];
  for (const [i, v] of Object.entries(over)) cells[Number(i)] = v as string;
  return { row: n + 7, cells };
}

describe('импорт реестра', () => {
  it('строит записи с ID, ссылкой на строку и сводкой', () => {
    const r = parseRegistryRows({ header: HEADERS, rows: [row(1, 'Форум КВАНТ 2027'), row(2, 'Другой', { 4: '15-17', 12: 'от 10 000 ₽' })], chinaHeader: null, chinaRows: [] });
    expect(r.editions[0]).toMatchObject({ id: 'registry-2027-1', sourceRef: { sheet: 'Все конференции', row: 8 }, dateRaw: 'tbd' });
    expect(r.summary).toMatchObject({ total: 2, tbd: 1, priceUnknown: 1 });
  });
  it('лист «Китай» сверяется, но не добавляет записи', () => {
    const main = [row(1, 'Shanghai AI', { 6: 'Китай', 5: 'Зарубеж' })];
    const china = [row(1, 'Shanghai AI', { 6: 'Китай', 5: 'Зарубеж' })];
    const r = parseRegistryRows({ header: HEADERS, rows: main, chinaHeader: HEADERS, chinaRows: china });
    expect(r.editions).toHaveLength(1);
    expect(r.editions[0].duplicateRefs).toEqual([{ sheet: 'Китай', row: 8 }]);
    expect(r.summary.china).toMatchObject({ rows: 1, matched: 1 });
  });
  it('падает при изменённом заголовке и повторе №', () => {
    expect(() => parseRegistryRows({ header: ['x', ...HEADERS.slice(1)], rows: [], chinaHeader: null, chinaRows: [] })).toThrow(/заголовок/);
    expect(() => parseRegistryRows({ header: HEADERS, rows: [row(1, 'a'), row(1, 'b')], chinaHeader: null, chinaRows: [] })).toThrow(/повтор/);
  });
});
