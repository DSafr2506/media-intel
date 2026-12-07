#!/usr/bin/env node
// Импорт реестра «Конференции 2027» из XLSX в src/data/registry.json.
// Запуск: npm run import:registry -- [путь к xlsx]
// Без пути ищет *.xlsx с «Конференции» в имени в папке data/.
// Исходный файл не меняется. В сеть не ходит.

import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync, readdirSync, existsSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ExcelJS from 'exceljs';
import { parseRegistryRows } from './registry-core.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const outFile = join(root, 'src/data/registry.json');

function findInput() {
  const arg = process.argv[2];
  if (arg) return resolve(arg);
  const dir = join(root, 'data');
  if (!existsSync(dir)) return null;
  const f = readdirSync(dir).find((n) => n.toLowerCase().endsWith('.xlsx') && n.includes('Конференции'));
  return f ? join(dir, f) : null;
}

function writeEmpty(reason) {
  writeFileSync(outFile, JSON.stringify({ loaded: false, reason, editions: [], summary: null, warnings: [] }, null, 2) + '\n');
  console.error(`Реестр не загружен: ${reason}`);
  console.error('Демо запустится со сценарными данными и подписью «Снимок не загружен».');
  process.exitCode = 1;
}

function sheetRows(ws, firstRow) {
  const rows = [];
  for (let r = firstRow; r <= ws.rowCount; r++) {
    const row = ws.getRow(r);
    const cells = [];
    for (let c = 1; c <= 17; c++) cells.push(row.getCell(c).text?.trim() ?? '');
    rows.push({ row: r, cells });
  }
  return rows;
}

const input = findInput();
if (!input || !existsSync(input)) {
  writeEmpty('файл XLSX не найден');
} else {
  try {
    const bytes = readFileSync(input);
    const sha = createHash('sha256').update(bytes).digest('hex').toUpperCase();
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(bytes);
    const main = wb.getWorksheet('Все конференции');
    if (!main) throw new Error('нет листа «Все конференции»');
    const china = wb.getWorksheet('Китай');
    const result = parseRegistryRows({
      header: sheetRows(main, 7)[0].cells,
      rows: sheetRows(main, 8),
      chinaHeader: china ? sheetRows(china, 7)[0].cells : null,
      chinaRows: china ? sheetRows(china, 8) : [],
    });
    const out = { loaded: true, snapshotId: sha, file: input.split('/').pop(), ...result };
    writeFileSync(outFile, JSON.stringify(out, null, 1) + '\n');
    const s = result.summary;
    console.log(`Снимок ${sha.slice(0, 12)}…: ${s.total} записей`);
    console.log(`География: ${JSON.stringify(s.geography)}`);
    console.log(`Кварталы: ${JSON.stringify(s.quarters)}`);
    console.log(`Достоверность: ${JSON.stringify(s.reliability)}`);
    console.log(`Этап: ${JSON.stringify(s.stage)}`);
    console.log(`tbd: ${s.tbd}, стоимость уточняется: ${s.priceUnknown}`);
    console.log(`Китай: ${s.china.rows} строк, совпало с основным листом: ${s.china.matched}, добавлено: 0`);
    for (const w of result.warnings) console.warn(`Предупреждение: ${w}`);
  } catch (err) {
    writeEmpty(`ошибка чтения: ${err.message}`);
  }
}
