// 원본 xlsx 를 그대로 두고, 수정한 셀 값과 수식 계산값만 바꿔 넣어 새 xlsx 를 만듭니다.
// (서식 · 차트 · 조건부서식 · 유효성검사 · 메모 · 인쇄설정 등은 원본 그대로 유지)
import { isErr, numToCol, Engine } from './formula.js';

const esc = (s) => String(s)
  .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

const numStr = (v) => {
  if (!isFinite(v)) return '0';
  const s = String(v);
  return s.includes('e') ? s.toUpperCase() : s;
};

function parseAttrs(s) {
  const out = [];
  const re = /([\w:]+)\s*=\s*"([^"]*)"/g;
  let m;
  while ((m = re.exec(s))) out.push([m[1], m[2]]);
  return out;
}
const attrsToStr = (list) => list.map(([k, v]) => ` ${k}="${v}"`).join('');
const colOfRef = (ref) => {
  const m = /^([A-Z]+)/.exec(ref);
  let n = 0;
  for (const ch of m[1]) n = n * 26 + ch.charCodeAt(0) - 64;
  return n;
};

// 수정 값으로 셀 XML 만들기
function valueCell(ref, attrs, v) {
  const base = attrs.filter(([k]) => k !== 't' && k !== 'r' && k !== 'cm' && k !== 'vm');
  const head = `<c r="${ref}"${attrsToStr(base)}`;
  if (v === null || v === undefined || v === '') return head + '/>';
  if (typeof v === 'number') return `${head}><v>${numStr(v)}</v></c>`;
  if (typeof v === 'boolean') return `${head} t="b"><v>${v ? 1 : 0}</v></c>`;
  return `${head} t="inlineStr"><is><t xml:space="preserve">${esc(v)}</t></is></c>`;
}

// 수식 셀의 저장값(<v>) 갱신
function formulaCell(attrs, inner, v) {
  const fm = /<f\b[^>]*?(?:\/>|>[\s\S]*?<\/f>)/.exec(inner);
  if (!fm) return null;
  const base = attrs.filter(([k]) => k !== 't');
  let t = null, vx;
  if (typeof v === 'number') vx = numStr(v);
  else if (typeof v === 'boolean') { t = 'b'; vx = v ? '1' : '0'; }
  else if (isErr(v)) { t = 'e'; vx = esc(v.code); }
  else { t = 'str'; vx = esc(v ?? ''); }
  const sp = t === 'str' && /^\s|\s$/.test(vx) ? ' xml:space="preserve"' : '';
  return `<c${attrsToStr(base)}${t ? ` t="${t}"` : ''}>${fm[0]}<v${sp}>${vx}</v></c>`;
}

export function patchSheetXml(xml, si, engine, edits, { updateCache = true } = {}) {
  const sdOpen = /<sheetData\b[^>]*?(\/>|>)/.exec(xml);
  if (!sdOpen) return xml;
  const innerStart = sdOpen.index + sdOpen[0].length;
  let innerEnd, tailStart;
  if (sdOpen[1] === '/>') { innerEnd = innerStart; tailStart = innerStart; }
  else { innerEnd = xml.indexOf('</sheetData>', innerStart); tailStart = innerEnd; }
  const inner = xml.slice(innerStart, innerEnd);

  // 이 시트의 수정 목록: key -> value
  const pending = new Map();
  for (const [k, v] of edits) pending.set(k, v);

  const rows = [];
  const rowRe = /<row\b([^>]*?)(?:\/>|>([\s\S]*?)<\/row>)/g;
  let m;
  while ((m = rowRe.exec(inner))) {
    const attrs = parseAttrs(m[1]);
    const r = Number(attrs.find(([k]) => k === 'r')?.[1]);
    rows.push({ r, attrs, body: m[2] ?? '' });
  }

  const cellRe = /<c\b([^>]*?)(?:\/>|>([\s\S]*?)<\/c>)/g;
  for (const row of rows) {
    let changed = false;
    row.body = row.body.replace(cellRe, (whole, a, cInner) => {
      const attrs = parseAttrs(a);
      const ref = attrs.find(([k]) => k === 'r')?.[1];
      if (!ref) return whole;
      const c = colOfRef(ref);
      const key = Engine.key(row.r, c);
      if (pending.has(key)) {
        const v = pending.get(key);
        pending.delete(key);
        changed = true;
        return valueCell(ref, attrs, v);
      }
      if (updateCache && cInner && cInner.includes('<f')) {
        const v = engine.getValue(si, row.r, c);
        if (isErr(v)) return whole; // 엔진이 계산하지 못한 값은 원본 유지
        return formulaCell(attrs, cInner, v) ?? whole;
      }
      return whole;
    });
    // 이 행에 아직 없는 셀 추가
    const add = [...pending.entries()].filter(([k, v]) => Math.floor(k / 16384) === row.r && v !== null && v !== '');
    if (add.length) {
      for (const [k, v] of add.sort((x, y) => x[0] - y[0])) {
        const c = k % 16384;
        const ref = numToCol(c) + row.r;
        const style = engine.sheets[si].cells.get(k)?.s;
        const cellXml = valueCell(ref, style ? [['s', String(style)]] : [], v);
        // 열 순서에 맞게 삽입
        let pos = row.body.length;
        cellRe.lastIndex = 0;
        let cm;
        while ((cm = cellRe.exec(row.body))) {
          const rr = parseAttrs(cm[1]).find(([kk]) => kk === 'r')?.[1];
          if (rr && colOfRef(rr) > c) { pos = cm.index; break; }
        }
        row.body = row.body.slice(0, pos) + cellXml + row.body.slice(pos);
        pending.delete(k);
      }
      changed = true;
    }
    if (changed) row.attrs = row.attrs.filter(([k]) => k !== 'spans');
  }
  // 행 자체가 없는 경우 새 행 추가
  const newRows = new Map();
  for (const [k, v] of pending) {
    if (v === null || v === '') continue;
    const r = Math.floor(k / 16384);
    if (!newRows.has(r)) newRows.set(r, []);
    newRows.get(r).push([k, v]);
  }
  for (const [r, list] of newRows) {
    const body = list.sort((a, b) => a[0] - b[0]).map(([k, v]) => {
      const style = engine.sheets[si].cells.get(k)?.s;
      return valueCell(numToCol(k % 16384) + r, style ? [['s', String(style)]] : [], v);
    }).join('');
    rows.push({ r, attrs: [['r', String(r)]], body });
  }
  rows.sort((a, b) => a.r - b.r);
  const out = rows.map((row) => (row.body ? `<row${attrsToStr(row.attrs)}>${row.body}</row>` : `<row${attrsToStr(row.attrs)}/>`)).join('');
  const head = sdOpen[1] === '/>' ? xml.slice(0, sdOpen.index) + '<sheetData>' : xml.slice(0, innerStart);
  const tail = sdOpen[1] === '/>' ? '</sheetData>' + xml.slice(tailStart) : xml.slice(tailStart);
  return head + out + tail;
}

export async function buildXlsx(JSZip, originalBytes, model, engine, edits) {
  const zip = await JSZip.loadAsync(originalBytes);
  for (let si = 0; si < model.sheets.length; si++) {
    const sh = model.sheets[si];
    const f = zip.file(sh.path);
    if (!f) continue;
    const sheetEdits = [];
    for (const [k, v] of edits) {
      const [s, key] = k.split(':').map(Number);
      if (s === si) sheetEdits.push([key, v]);
    }
    const xml = await f.async('string');
    zip.file(sh.path, patchSheetXml(xml, si, engine, sheetEdits));
  }
  // 엑셀에서 열 때 전체 재계산
  const wbf = zip.file('xl/workbook.xml');
  if (wbf) {
    let wb = await wbf.async('string');
    if (/<calcPr\b/.test(wb)) {
      wb = wb.replace(/<calcPr\b([^>]*?)(\/?)>/, (all, a, close) => `<calcPr${a.replace(/\s+fullCalcOnLoad="[^"]*"/, '')} fullCalcOnLoad="1"${close}>`);
    } else {
      wb = wb.replace(/(<\/sheets>(?:\s*<functionGroups[^>]*\/>)?(?:\s*<externalReferences>[\s\S]*?<\/externalReferences>)?(?:\s*<definedNames>[\s\S]*?<\/definedNames>)?)/, '$1<calcPr fullCalcOnLoad="1"/>');
    }
    zip.file('xl/workbook.xml', wb);
  }
  // 문서 속성: 수정 시각
  const core = zip.file('docProps/core.xml');
  if (core) {
    const iso = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
    const x = (await core.async('string')).replace(/(<dcterms:modified[^>]*>)[^<]*(<\/dcterms:modified>)/, `$1${iso}$2`);
    zip.file('docProps/core.xml', x);
  }
  return zip.generateAsync({
    type: 'blob',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    compression: 'DEFLATE',
    compressionOptions: { level: 6 },
  });
}
