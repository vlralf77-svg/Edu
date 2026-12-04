// 사용법: node tests/validate.mjs <xlsx> [기준일 yyyy-mm-dd]
// 원본 엑셀에 저장된 계산값과 웹 수식 엔진의 결과를 비교합니다.
import fs from 'node:fs';
import JSZip from 'jszip';
import { DOMParser } from '@xmldom/xmldom';
import { loadWorkbook } from '../src/xlsx.js';
import { Engine, isErr, numToCol } from '../src/formula.js';
import { dateToSerial } from '../src/numfmt.js';

globalThis.DOMParser = DOMParser;
const [file, day] = process.argv.slice(2);
const wb = await loadWorkbook(JSZip, fs.readFileSync(file));
const engine = new Engine(wb.sheets);
if (day) { const [y, m, d] = day.split('-').map(Number); engine.today = dateToSerial(y, m, d); }
let t = Date.now();
engine.computeAll();
console.log('계산 시간', Date.now() - t, 'ms');
let total = 0, bad = 0;
wb.sheets.forEach((sh, si) => {
  for (const cell of sh.cells.values()) {
    if (cell.f == null) continue;
    total++;
    const got = engine.getValue(si, cell.r, cell.c);
    let exp = cell.cached;
    if (exp === null || exp === undefined) exp = 0;
    let ok;
    if (typeof exp === 'number' && typeof got === 'number') ok = Math.abs(exp - got) <= 1e-9 * Math.max(1, Math.abs(exp));
    else if (isErr(exp) || isErr(got)) ok = String(exp) === String(got);
    else ok = exp === got;
    if (!ok) { bad++; if (bad <= 40) console.log(`${sh.name}!${numToCol(cell.c)}${cell.r}`, JSON.stringify(exp), '≠', JSON.stringify(isErr(got) ? got.code : got), ' ', cell.f.slice(0, 110)); }
  }
});
console.log(`수식 ${total}개 중 불일치 ${bad}개`);
