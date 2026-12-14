#!/usr/bin/env node
// Импорт реестра «Конференции 2027» из XLSX в src/data/registry.json.
// Запуск: npm run import:registry -- [путь к xlsx]
// По умолчанию берём основной файл и дополнительный выпуск из прежнего реестра.
// Исходный файл не меняется. В сеть не ходит.

import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync, renameSync, existsSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ExcelJS from 'exceljs';
import { parseRegistryRows } from './registry-core.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const outFile = join(root, 'src/data/registry.json');

const primary = join(root, '../data/conferences-2027-source.xlsx');
const supplement = join(root, 'data/Конференции_2027_итоговый_реестр.xlsx');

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

const input = process.argv[2] ? resolve(process.argv[2]) : primary;
if (!input || !existsSync(input)) {
  throw new Error('файл XLSX не найден');
} else {
  try {
    const bytes = readFileSync(input);
    const sha = createHash('sha256').update(bytes).digest('hex').toUpperCase();
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(bytes);
    const main = wb.getWorksheet('Все конференции');
    if (!main) throw new Error('нет листа «Все конференции»');
    const china = wb.getWorksheet('Китай');
    const rows = sheetRows(main, 8);
    let extra;
    if (input === primary) {
      const legacy = new ExcelJS.Workbook();
      const bytes = readFileSync(supplement);
      await legacy.xlsx.load(bytes);
      const title = 'HighLoad++ 2027';
      const row = sheetRows(legacy.getWorksheet('Все конференции'), 8).find(r => r.cells[8] === title);
      if (!row) throw new Error('не найден дополнительный выпуск HighLoad++');
      if (!rows.some(r => r.cells[8] === title)) {
        rows.push(row);
        extra = { file: supplement.split('/').pop(), snapshotId: createHash('sha256').update(bytes).digest('hex').toUpperCase() };
      }
    }
    const result = parseRegistryRows({
      header: sheetRows(main, 7)[0].cells,
      rows,
      chinaHeader: china ? sheetRows(china, 7)[0].cells : null,
      chinaRows: china ? sheetRows(china, 8) : [],
    });
    if (!result.editions.length || result.summary.china.rows !== result.summary.china.matched)
      throw new Error('пустой реестр или неоднозначные строки на листе «Китай»');
    if (extra) Object.assign(result.editions.at(-1).sourceRef, extra);
    const out = { loaded: true, snapshotId: sha, file: input.split('/').pop(), ...result };
    writeFileSync(outFile + ".tmp", JSON.stringify(out, null, 1) + '\n');
    renameSync(outFile + ".tmp", outFile);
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
    console.error(err.message); process.exitCode = 1;
  }
}
