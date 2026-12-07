import JSZip from 'jszip';
import { loadWorkbook } from './xlsx.js';
import { Engine, Range, parseFormula, shiftFormula, tokenize, isErr, numToCol } from './formula.js';
import { formatValue, isDateFormat, dateToSerial, serialToDate } from './numfmt.js';
import { buildXlsx } from './save.js';

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const K = Engine.key;

const S = {
  model: null, engine: null, bytes: null, fileName: '', current: 0,
  edits: new Map(), undo: [], sel: null, editing: null, filter: '',
  outline: new Map(), // si -> {collapsed:Set}
  view: null, // 현재 렌더 정보
};

// ---------------------------------------------------------------- 공통
function toast(msg, kind = '') {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'show ' + kind;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.className = ''), kind === 'error' ? 4000 : 2400);
}
const storageKey = () => `wbs-web2:${S.fileName}`;
function persist() {
  try {
    if (S.edits.size) localStorage.setItem(storageKey(), JSON.stringify(snapshotEdits()));
    else localStorage.removeItem(storageKey());
  } catch { /* 저장 공간 없음 */ }
}
// 내가 고친 셀 목록: 시트 이름 기준 (파일이 다시 읽혀도 적용 가능)
function snapshotEdits() {
  return [...S.edits].map(([key, v]) => {
    const [si, k] = key.split(':').map(Number);
    const sh = S.model.sheets[si];
    const cell = sh.cells.get(k);
    return { name: sh.name, k, v, orig: cell ? (cell.orig !== undefined ? cell.orig : cell.v) ?? null : null };
  });
}
const sameVal = (a, b) => {
  a = a ?? null; b = b ?? null;
  if (a === '' ) a = null;
  if (b === '') b = null;
  if (typeof a === 'number' && typeof b === 'number') return Math.abs(a - b) < 1e-9;
  return a === b;
};
// 최신 파일 위에 내 수정 다시 적용 → 다른 사람이 같은 셀을 먼저 바꾼 경우 목록 반환
function applySnapshot(snap) {
  const conflicts = [];
  for (const e of snap) {
    const si = S.model.sheets.findIndex((x) => x.name === e.name);
    if (si < 0) continue;
    const cell = S.model.sheets[si].cells.get(e.k);
    if (cell?.f != null) continue;
    const latest = cell?.v ?? null;
    if (!sameVal(latest, e.orig) && !sameVal(latest, e.v)) conflicts.push({ ...e, si, latest });
    applyValue(`${si}:${e.k}`, e.v, false);
  }
  S.engine.invalidate();
  return conflicts;
}
function xfOf(sh, r, c) {
  const cell = sh.cells.get(K(r, c));
  const xfs = S.model.styles.xfs;
  if (cell) return xfs[cell.s] || xfs[0];
  const row = sh.rows.get(r);
  if (row && row.s != null) return xfs[row.s] || xfs[0];
  const col = sh.cols.find((x) => c >= x.min && c <= x.max);
  if (col && col.style != null) return xfs[col.style] || xfs[0];
  return xfs[0];
}
function styleIdOf(sh, r, c) {
  const cell = sh.cells.get(K(r, c));
  if (cell) return cell.s;
  const row = sh.rows.get(r);
  if (row && row.s != null) return row.s;
  const col = sh.cols.find((x) => c >= x.min && c <= x.max);
  return col?.style ?? 0;
}
const astCache = new Map();
function evalFormulaAt(si, f, r, c) {
  let ast = astCache.get(f);
  if (ast === undefined) { try { ast = parseFormula(f); } catch { ast = null; } astCache.set(f, ast); }
  if (!ast) return null;
  const ctx = { si, r, c };
  try { return S.engine.finalize(S.engine.evalNode(ast, ctx), ctx); } catch { return null; }
}
function refRange(f, si) {
  const t = tokenize(f).find((x) => x.t === 'ref');
  if (!t) return null;
  const rg = S.engine.resolveRef(t, { si });
  return rg instanceof Range ? rg : null;
}

// ---------------------------------------------------------------- 불러오기
async function openBytes(bytes, name, opts = {}) {
  const { handle = null, lastModified = null, restore = true, keepView = false } = opts;
  try {
    const prevSheet = keepView && S.model ? S.model.sheets[S.current]?.name : null;
    const prevScroll = keepView ? { x: $('#wrap').scrollLeft, y: $('#wrap').scrollTop } : null;
    const prevSel = keepView ? S.sel : null;
    const model = await loadWorkbook(JSZip, bytes);
    S.handle = handle;
    S.lastModified = lastModified;
    S.view = null;
    hideBanner();
    S.model = model;
    S.engine = new Engine(model.sheets);
    S.bytes = bytes;
    S.fileName = name;
    S.edits = new Map();
    S.undo = [];
    S.sel = null;
    if (!keepView) { S.filter = ''; S.outline = new Map(); }
    astCache.clear();
    buildCss();
    // 이전 작업 복원
    let saved = null;
    if (restore) {
      try { saved = JSON.parse(localStorage.getItem(storageKey()) || 'null'); } catch { saved = null; }
      if (!Array.isArray(saved) || (saved.length && typeof saved[0] !== 'object')) saved = null;
    }
    let conflicts = [];
    if (saved && saved.length && confirm(`이 파일에 저장하지 않은 내 수정 ${saved.length}건이 있습니다. 이어서 작업할까요?\n(취소를 누르면 파일 내용 그대로 시작합니다)`)) {
      conflicts = applySnapshot(saved);
    } else if (saved) localStorage.removeItem(storageKey());
    $('#app').classList.add('loaded');
    $('#app').classList.toggle('shared', !!handle);
    $('#fileName').textContent = name;
    $('#mode').textContent = handle ? '공유 파일 직접 저장' : (window.showOpenFilePicker ? '저장 시 다운로드 (공유 파일은 [엑셀 열기]로 여세요)' : '저장 시 다운로드');
    const fromHash = sheetFromHash();
    const vis = model.sheets.findIndex((s) => s.state === 'visible');
    const keepIdx = prevSheet ? model.sheets.findIndex((s) => s.name === prevSheet) : -1;
    S.current = keepIdx >= 0 ? keepIdx : fromHash ?? (model.sheets[model.activeTab]?.state === 'visible' ? model.activeTab : Math.max(0, vis));
    if (prevSel && keepIdx >= 0) S.sel = prevSel;
    renderTabs();
    renderSheet();
    if (prevScroll) $('#wrap').scrollTo(prevScroll.x, prevScroll.y);
    updateEditCount();
    if (conflicts.length) toast(`내 수정 중 ${conflicts.length}건은 그 사이 다른 사람도 고친 셀입니다. 저장하면 내 값으로 바뀝니다.`);
    return true;
  } catch (e) {
    console.error(e);
    toast('파일을 읽지 못했습니다: ' + e.message, 'error');
  }
}
function sheetFromHash() {
  const h = decodeURIComponent(location.hash.slice(1));
  if (!h || !S.model) return null;
  const i = S.model.sheets.findIndex((s) => s.name === h);
  return i < 0 ? null : i;
}
async function openFile(file) {
  if (!file) return;
  if (!/\.xlsx$/i.test(file.name)) { toast('xlsx 파일만 열 수 있습니다.', 'error'); return; }
  if (S.edits.size && !confirm('저장하지 않은 수정 내용이 있습니다. 다른 파일을 열까요?')) return;
  const buf = await file.arrayBuffer();
  await openBytes(buf, file.name);
}

// ---------------------------------------------------------------- 공유 폴더 파일 (File System Access API: Edge/Chrome)
const canFS = typeof window.showOpenFilePicker === 'function';
async function ensurePerm(h, mode) {
  const o = { mode };
  try {
    if ((await h.queryPermission(o)) === 'granted') return true;
    return (await h.requestPermission(o)) === 'granted';
  } catch { return false; }
}
async function pickFile() {
  if (!canFS) { $('#fileInput').click(); return; }
  try {
    const [h] = await window.showOpenFilePicker({
      types: [{ description: 'Excel 통합 문서', accept: { 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'] } }],
    });
    await openHandle(h);
  } catch (e) {
    if (e.name !== 'AbortError') toast('파일을 열지 못했습니다: ' + e.message, 'error');
  }
}
async function openHandle(h) {
  if (!/\.xlsx$/i.test(h.name)) { toast('xlsx 파일만 열 수 있습니다.', 'error'); return; }
  if (S.edits.size && h !== S.handle && !confirm('저장하지 않은 수정 내용이 있습니다. 다른 파일을 열까요?')) return;
  if (!(await ensurePerm(h, 'read'))) { toast('파일 읽기 권한이 없습니다.', 'error'); return; }
  const f = await h.getFile();
  const ok = await openBytes(await f.arrayBuffer(), f.name, { handle: h, lastModified: f.lastModified });
  if (ok) kvSet('lastHandle', h);
}
// 공유 파일의 최신 내용을 다시 읽고 내 수정을 그 위에 다시 적용
async function reloadLatest(file) {
  const snap = snapshotEdits();
  await openBytes(await file.arrayBuffer(), S.fileName, { handle: S.handle, lastModified: file.lastModified, restore: false, keepView: true });
  const conflicts = applySnapshot(snap);
  persist();
  afterChange();
  return conflicts;
}
async function refreshLatest() {
  if (!S.handle) return;
  if (!commitEdit(true)) return;
  try {
    const f = await S.handle.getFile();
    const conflicts = await reloadLatest(f);
    toast(conflicts.length ? `최신 내용을 불러왔습니다. 내 수정 중 ${conflicts.length}건은 다른 사람도 고친 셀입니다(내 값 유지 중).` : '최신 내용을 불러왔습니다.');
  } catch (e) {
    toast('파일을 다시 읽지 못했습니다: ' + e.message, 'error');
  }
}
async function saveShared() {
  if (!commitEdit(true)) return;
  const h = S.handle;
  const btn = $('#btnSave');
  if (!(await ensurePerm(h, 'readwrite'))) { toast('파일 쓰기 권한이 없어 저장하지 못했습니다.', 'error'); return; }
  btn.disabled = true;
  btn.textContent = '저장 중…';
  try {
    // 1) 저장 직전 최신 파일 확인 — 그 사이 다른 사람이 저장했으면 그 위에 내 수정만 다시 적용
    const f = await h.getFile();
    let conflicts = [];
    if (f.lastModified !== S.lastModified) conflicts = await reloadLatest(f);
    if (conflicts.length) {
      const list = conflicts.slice(0, 8).map((c) => `· ${c.name}!${numToCol(c.k % 16384)}${Math.floor(c.k / 16384)}: 다른 사람 값 [${showVal(c.latest)}] / 내 값 [${showVal(c.v)}]`).join('\n');
      const mine = confirm(`그 사이 다른 사람이 같은 셀을 먼저 저장했습니다 (${conflicts.length}건).\n${list}${conflicts.length > 8 ? '\n…' : ''}\n\n[확인] 내 값으로 저장\n[취소] 이 셀들은 다른 사람 값을 유지하고 나머지만 저장`);
      if (!mine) for (const c of conflicts) applyValue(`${c.si}:${c.k}`, c.latest, false);
      S.engine.invalidate();
    }
    if (!S.edits.size) {
      persist();
      afterChange();
      toast(f.lastModified !== S.lastModified || conflicts.length ? '최신 내용을 불러왔습니다. 저장할 내 수정은 없습니다.' : '저장할 수정 내용이 없습니다.');
      return;
    }
    const n = S.edits.size;
    const blob = await buildXlsx(JSZip, S.bytes, S.model, S.engine, S.edits);
    // 2) 공유 파일에 덮어쓰기
    const w = await h.createWritable();
    await w.write(blob);
    await w.close();
    const nf = await h.getFile();
    try { localStorage.removeItem(storageKey()); } catch { /* */ }
    await openBytes(await blob.arrayBuffer(), S.fileName, { handle: h, lastModified: nf.lastModified, restore: false, keepView: true });
    toast(`공유 파일에 저장했습니다 (수정 ${n}건).`);
  } catch (e) {
    console.error(e);
    const locked = /NoModificationAllowed|InvalidState|NotReadable/.test(e.name);
    toast(locked ? '다른 사람이 엑셀 프로그램으로 이 파일을 열어 두어 저장할 수 없습니다. 엑셀을 닫은 뒤 다시 저장하세요.' : '저장 실패: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '엑셀 저장';
    updateEditCount();
  }
}
function showVal(v) {
  if (v === null || v === undefined || v === '') return '빈칸';
  if (typeof v === 'number' && v > 40000 && v < 60000 && Number.isInteger(v)) return formatValue(v, 'yyyy-mm-dd');
  return formatValue(v, 'General');
}
// 다른 사람이 저장했는지 주기적으로 확인
function showBanner() { $('#banner').classList.add('on'); }
function hideBanner() { $('#banner')?.classList.remove('on'); }
async function watchFile() {
  if (!S.handle || document.hidden || S.busy) return;
  try {
    const f = await S.handle.getFile();
    if (S.lastModified && f.lastModified !== S.lastModified) {
      if (!S.edits.size && !S.editing) {
        S.busy = true;
        await reloadLatest(f);
        S.busy = false;
        toast('다른 사람이 저장한 최신 내용으로 갱신했습니다.');
      } else showBanner();
    }
  } catch { S.busy = false; }
}
// 최근 연 공유 파일 기억 (IndexedDB)
function idb() {
  return new Promise((res, rej) => {
    const r = indexedDB.open('wbs-web', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('kv');
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  });
}
async function kvSet(k, v) {
  try { const db = await idb(); await new Promise((res) => { const t = db.transaction('kv', 'readwrite'); t.objectStore('kv').put(v, k); t.oncomplete = res; t.onerror = res; }); } catch { /* */ }
}
async function kvGet(k) {
  try { const db = await idb(); return await new Promise((res) => { const t = db.transaction('kv'); const q = t.objectStore('kv').get(k); q.onsuccess = () => res(q.result); q.onerror = () => res(null); }); } catch { return null; }
}

// ---------------------------------------------------------------- 스타일 → CSS
function borderCss(b) {
  if (!b) return null;
  const map = {
    thin: '1px solid', hair: '1px solid', dotted: '1px dotted', dashed: '1px dashed', dashDot: '1px dashed', dashDotDot: '1px dotted',
    medium: '2px solid', mediumDashed: '2px dashed', mediumDashDot: '2px dashed', mediumDashDotDot: '2px dashed', slantDashDot: '2px dashed',
    thick: '3px solid', double: '3px double',
  };
  return `${map[b.style] || '1px solid'} ${b.color || '#000'}`;
}
function fontFamily(name) {
  const base = "'Malgun Gothic','맑은 고딕','Apple SD Gothic Neo','Noto Sans KR',sans-serif";
  if (!name) return base;
  return `'${name.replace(/'/g, '')}',${base}`;
}
function buildCss() {
  const { xfs } = S.model.styles;
  const def = xfs[0]?.font || { sz: 11 };
  let css = `.grid{font-family:${fontFamily(def.name)};font-size:${def.sz || 11}pt}\n`;
  xfs.forEach((x, i) => {
    const f = x.font || {};
    let s = '';
    if (f.b) s += 'font-weight:700;';
    if (f.i) s += 'font-style:italic;';
    if (f.u || f.strike) s += `text-decoration:${[f.u && 'underline', f.strike && 'line-through'].filter(Boolean).join(' ')};`;
    if (f.sz) s += `font-size:${f.sz}pt;`;
    if (f.color) s += `color:${f.color};`;
    if (f.name && f.name !== def.name) s += `font-family:${fontFamily(f.name)};`;
    if (x.fill?.color) s += `background:${x.fill.color};`;
    if (x.v === 'center' || x.v === 'distributed' || x.v === 'justify') s += 'vertical-align:middle;';
    else if (x.v === 'top') s += 'vertical-align:top;';
    if (x.wrap) s += 'white-space:pre-wrap;overflow-wrap:anywhere;';
    if (x.indent) s += `padding-left:${3 + x.indent * 9}px;`;
    if (s) css += `.grid .x${i}{${s}}\n`;
  });
  let el = document.getElementById('xfcss');
  if (!el) { el = document.createElement('style'); el.id = 'xfcss'; document.head.appendChild(el); }
  el.textContent = css;
}

// ---------------------------------------------------------------- 탭
function renderTabs() {
  const tabs = $('#tabs');
  tabs.innerHTML = S.model.sheets.map((s, i) => {
    const hidden = s.state !== 'visible';
    const n = [...S.edits.keys()].filter((k) => k.startsWith(i + ':')).length;
    return `<button class="tab${i === S.current ? ' active' : ''}${hidden ? ' hidden-sheet' : ''}" data-i="${i}" title="${hidden ? '엑셀에서 숨김 처리된 시트' : ''}">${esc(s.name)}${hidden ? ' <small>(숨김)</small>' : ''}${n ? ` <span class="dot">${n}</span>` : ''}</button>`;
  }).join('');
}
function selectSheet(i) {
  if (i === S.current && S.view) return;
  commitEdit(false);
  S.current = i;
  S.sel = null;
  S.filter = '';
  renderTabs();
  renderSheet();
  $('#wrap').scrollTo(0, 0);
}

// ---------------------------------------------------------------- 개요(그룹)
function outlineInfo(sh, lastRow) {
  const levels = new Array(lastRow + 2).fill(0);
  let maxLevel = 0;
  for (let r = 1; r <= lastRow; r++) { levels[r] = sh.rows.get(r)?.level || 0; maxLevel = Math.max(maxLevel, levels[r]); }
  const parent = new Array(lastRow + 2).fill(0);
  const isParent = new Set();
  if (maxLevel) {
    if (!sh.summaryBelow) {
      const stack = [];
      for (let r = 1; r <= lastRow; r++) {
        while (stack.length && levels[stack[stack.length - 1]] >= levels[r]) stack.pop();
        if (levels[r] > 0 && stack.length) { parent[r] = stack[stack.length - 1]; isParent.add(parent[r]); }
        stack.push(r);
      }
    } else {
      const stack = [];
      for (let r = lastRow; r >= 1; r--) {
        while (stack.length && levels[stack[stack.length - 1]] >= levels[r]) stack.pop();
        if (levels[r] > 0 && stack.length) { parent[r] = stack[stack.length - 1]; isParent.add(parent[r]); }
        stack.push(r);
      }
    }
  }
  return { levels, parent, isParent, maxLevel };
}
function outlineState(si, sh, info, lastRow) {
  let st = S.outline.get(si);
  if (!st) {
    const collapsed = new Set();
    const manual = new Set();
    // 원본의 접힘 상태 복원: 첫 자식이 숨겨져 있으면 접힌 그룹
    const firstChild = new Map();
    for (let r = 1; r <= lastRow; r++) { const p = info.parent[r]; if (p && !firstChild.has(p)) firstChild.set(p, r); }
    for (const [p, ch] of firstChild) if (sh.rows.get(ch)?.hidden) collapsed.add(p);
    for (let r = 1; r <= lastRow; r++) {
      if (!sh.rows.get(r)?.hidden) continue;
      let p = info.parent[r], byOutline = false;
      while (p) { if (collapsed.has(p)) { byOutline = true; break; } p = info.parent[p]; }
      if (!byOutline) manual.add(r);
    }
    st = { collapsed, manual };
    S.outline.set(si, st);
  }
  return st;
}

// ---------------------------------------------------------------- 조건부 서식
function cfEvaluator(si, sh) {
  const blocks = sh.cfs.map((b) => ({ ...b, rules: b.rules.map((r) => ({ ...r })) }));
  const testCache = new Map();
  const dataBarRange = new Map();
  const shifted = (f, base, r, c) => shiftFormula(f, r - base.r1, c - base.c1);
  return (r, c, value) => {
    const hits = [];
    for (const b of blocks) {
      if (!b.ranges.some((g) => r >= g.r1 && r <= g.r2 && c >= g.c1 && c <= g.c2)) continue;
      for (const rule of b.rules) {
        if (rule.type === 'dataBar') {
          if (typeof value !== 'number') continue;
          let mm = dataBarRange.get(rule);
          if (!mm) {
            const vals = [];
            for (const g of b.ranges) for (let rr = g.r1; rr <= g.r2; rr++) for (let cc = g.c1; cc <= g.c2; cc++) {
              const v = S.engine.getValue(si, rr, cc);
              if (typeof v === 'number') vals.push(v);
            }
            const pick = (cfvo, isMin) => {
              const v = Number(cfvo?.val);
              if (cfvo?.type === 'num') return v;
              if (cfvo?.type === 'percent') { const lo = Math.min(...vals), hi = Math.max(...vals); return lo + ((hi - lo) * v) / 100; }
              return isMin ? Math.min(0, ...vals) : Math.max(...vals);
            };
            mm = { min: pick(rule.dataBar.cfvo[0], true), max: pick(rule.dataBar.cfvo[1], false) };
            dataBarRange.set(rule, mm);
          }
          const pct = mm.max > mm.min ? Math.max(0, Math.min(1, (value - mm.min) / (mm.max - mm.min))) : 0;
          hits.push({ priority: rule.priority, dataBar: { pct, color: '#' + (rule.dataBar.color || 'FF638EC6').slice(-6) } });
          continue;
        }
        let ok = false;
        if (rule.type === 'cellIs') {
          const a = evalFormulaAt(si, shifted(rule.formulas[0] || '0', b.base, r, c), r, c);
          const bb = rule.formulas[1] != null ? evalFormulaAt(si, shifted(rule.formulas[1], b.base, r, c), r, c) : null;
          const v = value ?? (typeof a === 'string' ? '' : 0);
          const cmp = (x, y) => {
            if (typeof x === 'number' && typeof y === 'number') return x - y;
            const xs = String(x ?? '').toLowerCase(), ys = String(y ?? '').toLowerCase();
            if (typeof x !== typeof y) return typeof x === 'number' ? -1 : 1;
            return xs < ys ? -1 : xs > ys ? 1 : 0;
          };
          switch (rule.op) {
            case 'equal': ok = cmp(v, a) === 0; break;
            case 'notEqual': ok = cmp(v, a) !== 0; break;
            case 'greaterThan': ok = cmp(v, a) > 0; break;
            case 'lessThan': ok = cmp(v, a) < 0; break;
            case 'greaterThanOrEqual': ok = cmp(v, a) >= 0; break;
            case 'lessThanOrEqual': ok = cmp(v, a) <= 0; break;
            case 'between': ok = cmp(v, a) >= 0 && cmp(v, bb) <= 0; break;
            case 'notBetween': ok = cmp(v, a) < 0 || cmp(v, bb) > 0; break;
          }
          if (typeof value === 'string' && typeof a === 'number') ok = rule.op === 'notEqual';
        } else if (rule.type === 'expression') {
          const f = shifted(rule.formulas[0] || 'FALSE', b.base, r, c);
          const key = f;
          let v = testCache.get(key);
          if (v === undefined) { v = evalFormulaAt(si, f, r, c); testCache.set(key, v); }
          ok = v === true || (typeof v === 'number' && v !== 0);
        } else if (rule.type === 'containsText') ok = typeof value === 'string' && value.toLowerCase().includes((rule.text || '').toLowerCase());
        else if (rule.type === 'notContainsText') ok = !(typeof value === 'string' && value.toLowerCase().includes((rule.text || '').toLowerCase()));
        else if (rule.type === 'containsBlanks') ok = value === null || value === '';
        else if (rule.type === 'notContainsBlanks') ok = !(value === null || value === '');
        else if (rule.type === 'containsErrors') ok = isErr(value);
        if (ok) hits.push({ priority: rule.priority, dxf: S.model.styles.dxfs[rule.dxf], stop: rule.stop });
      }
    }
    if (!hits.length) return null;
    hits.sort((a, b) => a.priority - b.priority);
    const out = {};
    for (const h of hits) {
      if (h.dataBar && !out.dataBar) out.dataBar = h.dataBar;
      const d = h.dxf;
      if (d) {
        if (d.fill?.color && !out.bg) out.bg = d.fill.color;
        if (d.font?.color && !out.color) out.color = d.font.color;
        if (d.font?.b && out.b == null) out.b = true;
        if (d.font?.i && out.i == null) out.i = true;
        if (d.font?.strike && out.strike == null) out.strike = true;
        if (d.numFmt && !out.numFmt) out.numFmt = d.numFmt;
      }
      if (h.stop) break;
    }
    return out;
  };
}

// ---------------------------------------------------------------- 시트 그리기
const colPx = (sh, c) => {
  const col = sh.cols.find((x) => c >= x.min && c <= x.max);
  if (col && col.hidden) return 0;
  const w = col?.width ?? sh.defaultColWidth ?? 8.43;
  return Math.max(0, Math.round(w * 7 + 5));
};
const rowPx = (sh, r) => {
  const ht = sh.rows.get(r)?.ht ?? sh.defaultRowHeight ?? 15;
  return Math.round((ht * 4) / 3);
};

function sheetExtent(sh) {
  let lastRow = sh.maxRow, lastCol = sh.maxCol;
  const xfs = S.model.styles.xfs;
  for (const cell of sh.cells.values()) {
    const x = xfs[cell.s];
    if (x && (x.fill || x.border)) { lastRow = Math.max(lastRow, cell.r); lastCol = Math.max(lastCol, cell.c); }
  }
  for (const m of sh.merges) { lastRow = Math.max(lastRow, m.r2); lastCol = Math.max(lastCol, m.c2); }
  for (const ch of sh.charts) {
    if (ch.to) { lastRow = Math.max(lastRow, ch.to.row + 1); lastCol = Math.max(lastCol, ch.to.col + 1); }
    else if (ch.from) {
      let c = ch.from.col + 1, w = (ch.cx || 0) / 9525 + (ch.from.colOff || 0) / 9525;
      while (w > 0 && c < 200) { w -= colPx(sh, c) || 0; c++; }
      let r = ch.from.row + 1, h = (ch.cy || 0) / 9525;
      while (h > 0 && r < 5000) { h -= rowPx(sh, r); r++; }
      lastRow = Math.max(lastRow, r); lastCol = Math.max(lastCol, c);
    }
  }
  return { lastRow: Math.max(1, Math.min(lastRow, 20000)), lastCol: Math.max(1, Math.min(lastCol, 200)) };
}

function renderSheet() {
  const si = S.current;
  const sh = S.model.sheets[si];
  const xfs = S.model.styles.xfs;
  const { lastRow, lastCol } = sheetExtent(sh);
  const info = outlineInfo(sh, lastRow);
  const ost = outlineState(si, sh, info, lastRow);

  // 보이는 행/열
  const visCols = [];
  for (let c = 1; c <= lastCol; c++) if (colPx(sh, c) > 0) visCols.push(c);
  const headerRow = sh.autoFilter ? sh.autoFilter.r1 : sh.freeze.rows;
  const q = S.filter.trim().toLowerCase();
  const ancestorsOpen = (r) => { let p = info.parent[r]; while (p) { if (ost.collapsed.has(p)) return false; p = info.parent[p]; } return true; };
  const display = new Map(); // key -> {v, text, xf}
  const getDisp = (r, c) => {
    const k = K(r, c);
    let d = display.get(k);
    if (!d) {
      const cell = sh.cells.get(k);
      const v = cell ? S.engine.getValue(si, r, c) : null;
      const xf = xfOf(sh, r, c);
      d = { v, xf, text: formatValue(v, xf.numFmt) };
      display.set(k, d);
    }
    return d;
  };
  const visRows = [];
  for (let r = 1; r <= lastRow; r++) {
    if (q && r > headerRow) {
      let hit = false;
      for (const c of visCols) { if (getDisp(r, c).text.toLowerCase().includes(q)) { hit = true; break; } }
      if (!hit) continue;
    } else {
      if (ost.manual.has(r)) continue;
      if (!ancestorsOpen(r)) continue;
    }
    visRows.push(r);
  }
  const visRowSet = new Set(visRows), visColSet = new Set(visCols);

  // 병합 셀
  const mergeTop = new Map(), covered = new Set();
  for (const m of sh.merges) {
    let rs = 0, cs = 0;
    for (let r = m.r1; r <= m.r2; r++) if (visRowSet.has(r)) rs++;
    for (let c = m.c1; c <= m.c2; c++) if (visColSet.has(c)) cs++;
    if (!rs || !cs) continue;
    const fr = [...Array(m.r2 - m.r1 + 1).keys()].map((i) => m.r1 + i).find((r) => visRowSet.has(r));
    const fc = [...Array(m.c2 - m.c1 + 1).keys()].map((i) => m.c1 + i).find((c) => visColSet.has(c));
    mergeTop.set(K(fr, fc), { rs, cs, m });
    for (let r = m.r1; r <= m.r2; r++) for (let c = m.c1; c <= m.c2; c++) if (r !== fr || c !== fc) covered.add(K(r, c));
  }
  const cf = sh.cfs.length ? cfEvaluator(si, sh) : null;
  const dvAt = (r, c) => sh.dvs.find((d) => d.ranges.some((g) => r >= g.r1 && r <= g.r2 && c >= g.c1 && c <= g.c2));
  const grid = sh.showGridLines ? '1px solid #e3e3e3' : null;
  const bOf = (r, c) => (r < 1 || c < 1 ? null : xfOf(sh, r, c).border);

  const tableW = 44 + visCols.reduce((a, c) => a + colPx(sh, c), 0);
  let html = `<table class="grid${sh.showGridLines ? ' gl' : ''}" style="width:${tableW}px"><colgroup><col style="width:44px">`;
  for (const c of visCols) html += `<col style="width:${colPx(sh, c)}px">`;
  html += '</colgroup><thead><tr><th class="corner"></th>';
  for (const c of visCols) html += `<th class="ch" data-c="${c}">${numToCol(c)}</th>`;
  html += '</tr></thead><tbody>';
  for (let ri = 0; ri < visRows.length; ri++) {
    const r = visRows[ri];
    const h = rowPx(sh, r);
    let rh = `<th class="rh" data-r="${r}">`;
    if (info.isParent.has(r) && !q) {
      const col = ost.collapsed.has(r);
      rh += `<button class="ol" data-r="${r}" title="${col ? '펼치기' : '접기'}">${col ? '+' : '−'}</button>`;
    }
    rh += `${r}</th>`;
    html += `<tr data-r="${r}" style="height:${h}px">${rh}`;
    for (let ci = 0; ci < visCols.length; ci++) {
      const c = visCols[ci];
      const k = K(r, c);
      if (covered.has(k)) continue;
      const d = getDisp(r, c);
      let mt = mergeTop.get(k);
      const xfId = styleIdOf(sh, r, c);
      // 고정(sticky) 행에서는 셀끼리 겹쳐 그려지므로, 긴 글자는 빈 이웃 셀로 colspan 확장해 표시
      if (!mt && r <= sh.freeze.rows && d.text && !d.xf.wrap && typeof d.v === 'string' && (!d.xf.h || d.xf.h === 'general' || d.xf.h === 'left')) {
        const fontPx = ((d.xf.font?.sz || 11) * 4) / 3;
        const need = [...d.text].reduce((a, ch2) => a + (ch2.charCodeAt(0) > 0x2e80 ? 1 : 0.58), 0) * fontPx + 8;
        let have = colPx(sh, c), n = 0;
        while (have < need && ci + n + 1 < visCols.length) {
          const nc = visCols[ci + n + 1], nk = K(r, nc);
          const ncell = sh.cells.get(nk);
          if (covered.has(nk) || mergeTop.has(nk) || (ncell && (ncell.f != null || (ncell.v !== null && ncell.v !== '')))) break;
          const nx = xfOf(sh, r, nc);
          if (nx.fill || nx.border) break;
          have += colPx(sh, nc);
          n++;
        }
        if (n) {
          for (let j = 1; j <= n; j++) covered.add(K(r, visCols[ci + j]));
          mt = { rs: 1, cs: n + 1, m: { r1: r, c1: c, r2: r, c2: visCols[ci + n] } };
        }
      }
      const x = d.xf;
      const cell = sh.cells.get(k);
      let text = d.text;
      const fx = cf ? cf(r, c, d.v) : null;
      if (fx?.numFmt) text = formatValue(d.v, fx.numFmt);
      // 정렬
      let align = x.h;
      if (!align || align === 'general') align = typeof d.v === 'number' ? 'right' : typeof d.v === 'boolean' || isErr(d.v) ? 'center' : 'left';
      if (align === 'centerContinuous' || align === 'distributed') align = 'center';
      if (align === 'fill' || align === 'justify') align = 'left';
      let style = `text-align:${align};`;
      // 테두리 (이웃 셀 테두리 포함)
      const lastR = mt ? mt.m.r2 : r, lastC = mt ? mt.m.c2 : c;
      const own = x.border || {};
      const right = (mt ? bOf(r, lastC)?.r : own.r) || bOf(r, lastC + 1)?.l;
      const bottom = (mt ? bOf(lastR, c)?.b : own.b) || bOf(lastR + 1, c)?.t;
      const left = own.l || bOf(r, c - 1)?.r;
      const top = own.t || bOf(r - 1, c)?.b;
      if (top) style += `border-top:${borderCss(top)};`; else if (grid) style += `border-top:${grid};`;
      if (left) style += `border-left:${borderCss(left)};`; else if (grid) style += `border-left:${grid};`;
      if (right) style += `border-right:${borderCss(right)};`; else if (grid) style += `border-right:${grid};`;
      if (bottom) style += `border-bottom:${borderCss(bottom)};`; else if (grid) style += `border-bottom:${grid};`;
      if (fx) {
        if (fx.bg) style += `background:${fx.bg};`;
        if (fx.color) style += `color:${fx.color};`;
        if (fx.b) style += 'font-weight:700;';
        if (fx.i) style += 'font-style:italic;';
        if (fx.strike) style += 'text-decoration:line-through;';
        if (fx.dataBar) {
          const p = (fx.dataBar.pct * 100).toFixed(1);
          style += `background-image:linear-gradient(90deg,${fx.dataBar.color}cc 0,${fx.dataBar.color}55 ${p}%,transparent ${p}%);background-size:100% 70%;background-repeat:no-repeat;background-position:0 50%;`;
        }
      }
      let cls = `x${xfId}`;
      if (!x.wrap && text && align === 'left' && ci + 1 < visCols.length) {
        const nk = K(r, visCols[ci + 1]);
        const nd = sh.cells.get(nk);
        if (covered.has(nk) || (nd && getDisp(r, visCols[ci + 1]).text !== '')) cls += ' clip';
      }
      if (!x.wrap && text.includes('\n')) text = text.replace(/\n/g, ' ');
      if (cell?.f != null) cls += ' f';
      else if (cell || true) cls += ' e';
      if (S.edits.has(`${si}:${k}`)) cls += ' ed';
      const comment = sh.comments.get(k);
      if (comment) cls += ' cm';
      if (dvAt(r, c)) cls += ' dv';
      const span = mt ? `${mt.rs > 1 ? ` rowspan="${mt.rs}"` : ''}${mt.cs > 1 ? ` colspan="${mt.cs}"` : ''}` : '';
      html += `<td class="${cls}" data-r="${r}" data-c="${c}"${span} style="${style}"${comment ? ` title="${esc(comment)}"` : ''}>${esc(text)}</td>`;
    }
    html += '</tr>';
  }
  html += '</tbody></table>';

  const wrap = $('#wrap');
  const keepScroll = S.view && S.view.si === si ? { x: wrap.scrollLeft, y: wrap.scrollTop } : null;
  const fz = document.getElementById('freezecss');
  if (fz) fz.textContent = ''; // 측정 전에 고정(sticky) 해제 — 스크롤 위치가 측정값에 섞이지 않도록
  wrap.innerHTML = `<div class="sheet" id="sheet">${html}<div class="charts"></div></div>`;
  S.view = { si, visRows, visCols, info, ost, lastRow, lastCol, getDisp };
  renderCharts(si, sh, visRows);
  applyFreeze(sh, visRows, visCols);
  renderSheetBar(sh, info);
  if (keepScroll) wrap.scrollTo(keepScroll.x, keepScroll.y);
  if (S.sel) markSel();
  updateFormulaBar();
}

function applyFreeze(sh, visRows, visCols) {
  const table = $('#sheet table');
  let css = '';
  const head = table.tHead.rows[0];
  const headH = head.offsetHeight;
  const viewH = $('#wrap').clientHeight || 600;
  if (sh.freeze.rows) {
    const rows = visRows.filter((r) => r <= sh.freeze.rows);
    const trs = rows.map((r) => table.querySelector(`tr[data-r="${r}"]`)).filter(Boolean);
    const total = trs.reduce((s, tr) => s + tr.offsetHeight, 0);
    if (total < viewH * 0.55) {
      for (const tr of trs) css += `.grid tr[data-r="${tr.dataset.r}"]>*{position:sticky;top:${tr.offsetTop}px;z-index:3}\n`;
      const last = trs[trs.length - 1];
      if (last) css += `.grid tr[data-r="${last.dataset.r}"]>*{box-shadow:inset 0 -2px 0 #b9c4d0}\n`;
    }
  }
  if (sh.freeze.cols) {
    const cols = visCols.filter((c) => c <= sh.freeze.cols);
    const viewW = $('#wrap').clientWidth || 1000;
    const ths = cols.map((c) => head.querySelector(`th[data-c="${c}"]`)).filter(Boolean);
    const total = ths.reduce((s, th) => s + th.offsetWidth, 0);
    if (total < viewW * 0.5) {
      for (const th of ths) css += `.grid [data-c="${th.dataset.c}"]{position:sticky;left:${th.offsetLeft}px;z-index:2}\n`;
      if (sh.freeze.rows) for (const th of ths) css += `.grid tr[data-r]:is(${visRows.filter((r) => r <= sh.freeze.rows).map((r) => `[data-r="${r}"]`).join(',') || '[data-r="0"]'})>[data-c="${th.dataset.c}"]{z-index:4}\n`;
      const last = ths[ths.length - 1];
      if (last) css += `.grid td[data-c="${last.dataset.c}"]{box-shadow:inset -2px 0 0 #b9c4d0}\n`;
    }
  }
  let el = document.getElementById('freezecss');
  if (!el) { el = document.createElement('style'); el.id = 'freezecss'; document.head.appendChild(el); }
  el.textContent = css;
}

// ---------------------------------------------------------------- 차트
function niceStep(range) {
  const raw = range / 5;
  const p = Math.pow(10, Math.floor(Math.log10(raw || 1)));
  const m = raw / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
}
function chartData(si, ch) {
  const vals = (ref) => {
    if (!ref?.f) return (ref?.cache || []).map((x) => ({ v: x, text: x }));
    const rg = refRange(ref.f, si);
    if (!rg) return [];
    const out = [];
    const sh = S.model.sheets[rg.si];
    for (let r = rg.r1; r <= rg.r2; r++) for (let c = rg.c1; c <= rg.c2; c++) {
      const v = S.engine.getValue(rg.si, r, c);
      const xf = xfOf(sh, r, c);
      out.push({ v, text: formatValue(v, xf.numFmt), fmt: xf.numFmt });
    }
    return out;
  };
  const series = ch.series.map((s, i) => {
    let name = s.name?.cache || `계열${i + 1}`;
    if (s.name?.f) { const rg = refRange(s.name.f, si); if (rg) name = formatValue(S.engine.getValue(rg.si, rg.r1, rg.c1), 'General'); }
    return { ...s, label: String(name).replace(/\n/g, ' '), points: vals(s.val), cats: vals(s.cat) };
  });
  return series;
}
const PALETTE = ['#4472C4', '#ED7D31', '#A5A5A5', '#FFC000', '#5B9BD5', '#70AD47'];
function barChartSvg(ch, series, W, H) {
  const horiz = ch.barDir === 'bar';
  const cats = (series[0]?.cats || []).map((c) => c.text);
  const n = Math.max(cats.length, ...series.map((s) => s.points.length));
  const allVals = series.flatMap((s) => s.points.map((p) => (typeof p.v === 'number' ? p.v : 0)));
  let min = ch.valMin ?? Math.min(0, ...allVals);
  let max = ch.valMax ?? Math.max(0, ...allVals);
  if (ch.valMax == null) { const st = niceStep(max - min || 1); max = Math.ceil(max / st) * st || st; }
  const step = niceStep(max - min || 1);
  const valFmt = ch.valFmt || series[0]?.points[0]?.fmt || 'General';
  const fmtV = (v, f) => formatValue(v, f && f !== 'General' ? f : valFmt);
  const pad = 10, titleH = ch.title ? 24 : 0, legendH = ch.legend ? 22 : 0;
  const tickFont = 11;
  const catLabelW = horiz ? Math.min(W * 0.38, 14 + Math.max(...cats.map((c) => [...String(c)].reduce((s, ch2) => s + (ch2.charCodeAt(0) > 255 ? 12 : 7), 0)), 10)) : 0;
  const catTitleW = horiz && ch.catTitle ? 18 : 0;
  const valTitleH = ch.valTitle ? 16 : 0;
  const L = pad + catTitleW + catLabelW, R = W - pad - 8, T = pad + titleH;
  const B = H - pad - legendH - valTitleH - (horiz ? 16 : 30);
  let svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" font-family="Malgun Gothic, Apple SD Gothic Neo, sans-serif">`;
  svg += `<rect width="${W}" height="${H}" fill="#fff" stroke="#d9d9d9"/>`;
  if (ch.title) svg += `<text x="${W / 2}" y="${pad + 14}" text-anchor="middle" font-size="14" font-weight="700" fill="#333">${esc(ch.title)}</text>`;
  const span = max - min || 1;
  const vpos = (v) => (horiz ? L + ((v - min) / span) * (R - L) : B - ((v - min) / span) * (B - T));
  for (let t = min; t <= max + 1e-9; t += step) {
    const p = vpos(t);
    if (horiz) {
      svg += `<line x1="${p}" y1="${T}" x2="${p}" y2="${B}" stroke="#e5e5e5"/>`;
      svg += `<text x="${p}" y="${B + 14}" text-anchor="middle" font-size="${tickFont}" fill="#595959">${esc(fmtV(t))}</text>`;
    } else {
      svg += `<line x1="${L}" y1="${p}" x2="${R}" y2="${p}" stroke="#e5e5e5"/>`;
    }
  }
  const band = (horiz ? B - T : R - L) / Math.max(1, n);
  const ns = series.length || 1;
  const bw = band / (ns + ch.gapWidth / 100);
  const off0 = (band - bw * ns) / 2;
  for (let i = 0; i < n; i++) {
    const slot = horiz ? (ch.catReverse ? i : n - 1 - i) : i;
    const b0 = (horiz ? T : L) + slot * band;
    if (horiz) svg += `<text x="${L - 6}" y="${b0 + band / 2 + 4}" text-anchor="end" font-size="${tickFont + 1}" fill="#333">${esc(cats[i] ?? '')}</text>`;
    else svg += `<text x="${b0 + band / 2}" y="${B + 14}" text-anchor="middle" font-size="${tickFont}" fill="#333">${esc(cats[i] ?? '')}</text>`;
    series.forEach((s, si2) => {
      const p = s.points[i];
      const v = typeof p?.v === 'number' ? p.v : 0;
      const order = horiz ? (ch.catReverse ? si2 : ns - 1 - si2) : si2;
      const o = b0 + off0 + order * bw;
      const color = s.color || PALETTE[si2 % PALETTE.length];
      const a = vpos(Math.max(min, Math.min(0, max))), z = vpos(Math.max(min, Math.min(v, max)));
      if (horiz) svg += `<rect x="${Math.min(a, z)}" y="${o}" width="${Math.abs(z - a)}" height="${bw}" fill="${color}"><title>${esc(s.label)} · ${esc(cats[i] ?? '')}: ${esc(p?.text ?? '')}</title></rect>`;
      else svg += `<rect x="${o}" y="${Math.min(a, z)}" width="${bw}" height="${Math.abs(z - a)}" fill="${color}"><title>${esc(s.label)} · ${esc(cats[i] ?? '')}: ${esc(p?.text ?? '')}</title></rect>`;
      if (s.showVal && p) {
        const label = s.dlFmt ? formatValue(p.v, s.dlFmt) : p.text;
        if (horiz) svg += `<text x="${Math.max(a, z) + 4}" y="${o + bw / 2 + 4}" font-size="10" fill="${s.dlColor && s.dlColor !== '#FFFFFF' ? s.dlColor : '#333'}">${esc(label)}</text>`;
        else svg += `<text x="${o + bw / 2}" y="${Math.min(a, z) - 4}" text-anchor="middle" font-size="10" fill="#333">${esc(label)}</text>`;
      }
    });
  }
  svg += horiz ? `<line x1="${vpos(Math.max(min, 0))}" y1="${T}" x2="${vpos(Math.max(min, 0))}" y2="${B}" stroke="#bfbfbf"/>` : `<line x1="${L}" y1="${B}" x2="${R}" y2="${B}" stroke="#bfbfbf"/>`;
  if (ch.valTitle) svg += `<text x="${(L + R) / 2}" y="${B + 16 + valTitleH}" text-anchor="middle" font-size="11" font-weight="700" fill="#333">${esc(ch.valTitle)}</text>`;
  if (catTitleW) svg += `<text transform="translate(${pad + 12},${(T + B) / 2}) rotate(-90)" text-anchor="middle" font-size="11" font-weight="700" fill="#333">${esc(ch.catTitle)}</text>`;
  if (ch.legend) {
    const items = series.map((s, i) => ({ label: s.label, color: s.color || PALETTE[i % PALETTE.length] }));
    const widths = items.map((it) => 18 + [...it.label].reduce((s, c2) => s + (c2.charCodeAt(0) > 255 ? 12 : 7), 0) + 14);
    let x = (W - widths.reduce((a, b) => a + b, 0)) / 2;
    const y = H - pad - 6;
    items.forEach((it, i) => {
      svg += `<rect x="${x}" y="${y - 9}" width="11" height="11" fill="${it.color}"/><text x="${x + 16}" y="${y}" font-size="11" fill="#333">${esc(it.label)}</text>`;
      x += widths[i];
    });
  }
  return svg + '</svg>';
}
function renderCharts(si, sh, visRows) {
  const box = $('#sheet .charts');
  if (!sh.charts.length) { box.innerHTML = ''; return; }
  const table = $('#sheet table');
  const head = table.tHead.rows[0];
  const colLeft = (c) => {
    const th = head.querySelector(`th[data-c="${c}"]`);
    if (th) return th.offsetLeft;
    let x = head.lastElementChild.offsetLeft + head.lastElementChild.offsetWidth;
    const lastC = Number(head.lastElementChild.dataset.c || 0);
    for (let k = lastC + 1; k < c; k++) x += colPx(sh, k);
    return x;
  };
  const rowTop = (r) => {
    const tr = table.querySelector(`tbody tr[data-r="${r}"]`);
    if (tr) return tr.offsetTop;
    const next = visRows.find((x) => x > r);
    if (next) return table.querySelector(`tbody tr[data-r="${next}"]`).offsetTop;
    return table.offsetHeight;
  };
  let html = '';
  for (const a of sh.charts) {
    const x = a.abs ? a.abs.x / 9525 : colLeft(a.from.col + 1) + a.from.colOff / 9525;
    const y = a.abs ? a.abs.y / 9525 : rowTop(a.from.row + 1) + a.from.rowOff / 9525;
    let w = a.cx != null ? a.cx / 9525 : 0, h = a.cy != null ? a.cy / 9525 : 0;
    if (a.to) { w = colLeft(a.to.col + 1) + a.to.colOff / 9525 - x; h = rowTop(a.to.row + 1) + a.to.rowOff / 9525 - y; }
    w = Math.max(160, Math.round(w)); h = Math.max(120, Math.round(h));
    const ch = a.chart;
    let inner;
    if (ch.type === 'barChart' || ch.type === 'bar3DChart') inner = barChartSvg(ch, chartData(si, ch), w, h);
    else inner = `<div class="nochart">차트(${esc(ch.type)})는 웹 미리보기를 지원하지 않습니다.<br>엑셀 저장 시 원본 그대로 유지됩니다.</div>`;
    html += `<div class="chart" style="left:${Math.round(x)}px;top:${Math.round(y)}px;width:${w}px;height:${h}px">${inner}</div>`;
  }
  box.innerHTML = html;
}

// ---------------------------------------------------------------- 시트 도구막대
function renderSheetBar(sh, info) {
  const bar = $('#sheetbar');
  let html = '';
  if (info.maxLevel && !S.filter) {
    html += '<div class="olbtns" title="엑셀의 그룹(개요) 수준"><span>단계</span>';
    for (let k = 1; k <= info.maxLevel + 1; k++) html += `<button data-level="${k}">${k}</button>`;
    html += '<button data-level="all">전체 펼치기</button></div>';
  }
  html += `<div class="search"><input id="filter" type="search" placeholder="이 시트에서 검색 (행 필터)" value="${esc(S.filter)}"></div>`;
  const nEdit = [...S.edits.keys()].filter((k) => k.startsWith(S.current + ':')).length;
  html += `<div class="hint">${sh.state !== 'visible' ? '<b>숨김 시트</b> · ' : ''}값 셀을 더블클릭(또는 Enter)하면 수정 · 수식 셀은 자동 계산${nEdit ? ` · 이 시트 수정 <b>${nEdit}</b>건` : ''}</div>`;
  bar.innerHTML = html;
  const f = $('#filter');
  f.addEventListener('input', () => {
    S.filter = f.value;
    clearTimeout(f._t);
    f._t = setTimeout(() => {
      const pos = f.selectionStart;
      renderSheet();
      const nf = $('#filter');
      nf.focus();
      nf.setSelectionRange(pos, pos);
    }, 180);
  });
}

// ---------------------------------------------------------------- 선택 · 편집
function cellTd(r, c) {
  return $(`#sheet td[data-r="${r}"][data-c="${c}"]`);
}
function findTd(r, c) {
  let td = cellTd(r, c);
  if (td) return td;
  const sh = S.model.sheets[S.current];
  const m = sh.merges.find((g) => r >= g.r1 && r <= g.r2 && c >= g.c1 && c <= g.c2);
  if (m) for (let rr = m.r1; rr <= m.r2; rr++) for (let cc = m.c1; cc <= m.c2; cc++) { td = cellTd(rr, cc); if (td) return td; }
  return null;
}
function markSel() {
  document.querySelectorAll('#sheet .sel').forEach((x) => x.classList.remove('sel'));
  if (!S.sel) return;
  const td = findTd(S.sel.r, S.sel.c);
  if (td) td.classList.add('sel');
}
function select(r, c, scroll = true) {
  commitEdit(false);
  S.sel = { r, c };
  markSel();
  updateFormulaBar();
  if (scroll) {
    const td = findTd(r, c);
    if (td) {
      const wrap = $('#wrap');
      const wr = wrap.getBoundingClientRect(), tr = td.getBoundingClientRect();
      const topPad = 60, leftPad = 50;
      if (tr.top < wr.top + topPad) wrap.scrollTop -= wr.top + topPad - tr.top;
      else if (tr.bottom > wr.bottom - 16) wrap.scrollTop += tr.bottom - wr.bottom + 16;
      if (tr.left < wr.left + leftPad) wrap.scrollLeft -= wr.left + leftPad - tr.left;
      else if (tr.right > wr.right - 16) wrap.scrollLeft += tr.right - wr.right + 16;
    }
  }
}
function rawEditText(si, r, c) {
  const sh = S.model.sheets[si];
  const cell = sh.cells.get(K(r, c));
  if (!cell) return '';
  if (cell.f != null) return '=' + cell.f;
  const v = cell.v;
  if (v === null || v === undefined) return '';
  const xf = xfOf(sh, r, c);
  if (typeof v === 'number' && isDateFormat(xf.numFmt)) return formatValue(v, 'yyyy-mm-dd');
  if (typeof v === 'number' && /%/.test(xf.numFmt.replace(/"[^"]*"/g, ''))) return formatValue(v * 100, 'General') + '%';
  if (typeof v === 'boolean') return v ? 'TRUE' : 'FALSE';
  if (isErr(v)) return v.code;
  return typeof v === 'number' ? formatValue(v, 'General') : String(v);
}
function updateFormulaBar() {
  const addr = $('#addr'), fin = $('#fin'), hint = $('#dvhint');
  if (!S.sel || !S.model) { addr.textContent = ''; fin.value = ''; fin.readOnly = true; hint.textContent = ''; return; }
  const { r, c } = S.sel;
  const sh = S.model.sheets[S.current];
  const cell = sh.cells.get(K(r, c));
  addr.textContent = numToCol(c) + r;
  fin.value = rawEditText(S.current, r, c);
  fin.readOnly = cell?.f != null;
  fin.classList.toggle('formula', cell?.f != null);
  const dv = sh.dvs.find((d) => d.ranges.some((g) => r >= g.r1 && r <= g.r2 && c >= g.c1 && c <= g.c2));
  hint.textContent = cell?.f != null ? '수식 셀 — 자동 계산됩니다' : dv?.prompt ? (dv.promptTitle ? dv.promptTitle + ': ' : '') + dv.prompt : '';
}

function dvFor(sh, r, c) {
  return sh.dvs.find((d) => d.ranges.some((g) => r >= g.r1 && r <= g.r2 && c >= g.c1 && c <= g.c2));
}
function listOptions(si, dv, r, c) {
  const f = dv.f1 || '';
  if (/^".*"$/.test(f)) return f.slice(1, -1).split(',').map((s) => s.trim());
  const rg = refRange(f, si);
  if (rg) return S.engine.rangeValues(rg).flat().filter((v) => v !== null && v !== '').map((v) => formatValue(v, 'General'));
  const v = evalFormulaAt(si, f, r, c);
  return v != null ? String(v).split(',') : [];
}

function startEdit(initial) {
  if (!S.sel) return;
  const si = S.current, sh = S.model.sheets[si];
  const { r, c } = S.sel;
  const cell = sh.cells.get(K(r, c));
  if (cell?.f != null) { toast('수식 셀은 자동 계산되어 직접 수정할 수 없습니다.'); return; }
  const td = findTd(r, c);
  if (!td) return;
  const dv = dvFor(sh, r, c);
  const sheetEl = $('#sheet');
  const box = sheetEl.getBoundingClientRect(), tr = td.getBoundingClientRect();
  let el;
  if (dv && dv.type === 'list') {
    const opts = listOptions(si, dv, r, c);
    const cur = rawEditText(si, r, c);
    el = document.createElement('select');
    el.innerHTML = `<option value="">(비움)</option>` + opts.map((o) => `<option${o === cur ? ' selected' : ''}>${esc(o)}</option>`).join('');
    el.addEventListener('change', () => commitEdit(true));
  } else {
    el = document.createElement('input');
    el.type = 'text';
    el.value = initial ?? rawEditText(si, r, c);
    const xf = xfOf(sh, r, c);
    if (isDateFormat(xf.numFmt) || dv?.type === 'date') el.placeholder = 'yyyy-mm-dd';
  }
  el.className = 'editor';
  el.style.left = tr.left - box.left + 'px';
  el.style.top = tr.top - box.top + 'px';
  el.style.minWidth = Math.max(tr.width, 120) + 'px';
  el.style.height = Math.max(tr.height, 26) + 'px';
  sheetEl.appendChild(el);
  el.focus();
  if (el.tagName === 'INPUT' && initial == null) el.select();
  S.editing = { el, si, r, c };
  el.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); if (commitEdit(true)) move(e.shiftKey ? -1 : 1, 0); }
    else if (e.key === 'Tab') { e.preventDefault(); if (commitEdit(true)) move(0, e.shiftKey ? -1 : 1); }
    else if (e.key === 'Escape') { e.preventDefault(); cancelEdit(); }
    e.stopPropagation();
  });
  el.addEventListener('blur', () => setTimeout(() => { if (S.editing?.el === el) commitEdit(true); }, 0));
}
function cancelEdit() {
  if (!S.editing) return;
  S.editing.el.remove();
  S.editing = null;
  $('#wrap').focus();
}

function parseInput(text, sh, r, c) {
  const xf = xfOf(sh, r, c);
  const dv = dvFor(sh, r, c);
  const t = text.trim();
  if (t === '') return { value: null };
  if (t.startsWith('=')) return { error: '웹에서는 수식 입력을 지원하지 않습니다. 값만 입력하세요.' };
  if (xf.numFmt === '@') return { value: text };
  const dm = /^(\d{4})[-./년\s]+(\d{1,2})[-./월\s]+(\d{1,2})일?$/.exec(t) || /^(\d{2})[-./](\d{1,2})[-./](\d{1,2})$/.exec(t);
  const md = /^(\d{1,2})[-./](\d{1,2})$/.exec(t);
  const wantsDate = isDateFormat(xf.numFmt) || dv?.type === 'date';
  if (dm) {
    let y = +dm[1];
    if (y < 100) y += 2000;
    const m = +dm[2], d = +dm[3];
    const dt = new Date(Date.UTC(y, m - 1, d));
    if (dt.getUTCMonth() !== m - 1) return { error: '올바른 날짜가 아닙니다.' };
    return { value: dateToSerial(y, m, d) };
  }
  if (md && wantsDate) {
    const y = new Date().getFullYear();
    return { value: dateToSerial(y, +md[1], +md[2]) };
  }
  if (wantsDate && !/^\d+(\.\d+)?$/.test(t)) return { error: '날짜는 yyyy-mm-dd 형식으로 입력하세요. (예: 2026-12-02)' };
  const nm = /^([+-]?)([\d,]*\.?\d+)(%?)$/.exec(t.replace(/\s/g, ''));
  if (nm && /^\d{1,3}(,\d{3})*(\.\d+)?$|^\d*\.?\d+$/.test(nm[2])) {
    let v = Number(nm[2].replace(/,/g, ''));
    if (nm[1] === '-') v = -v;
    if (nm[3]) v /= 100;
    return { value: v };
  }
  const up = t.toUpperCase();
  if (up === 'TRUE' || up === 'FALSE') return { value: up === 'TRUE' };
  return { value: text };
}
function validate(sh, si, r, c, v) {
  const dv = dvFor(sh, r, c);
  if (!dv || !dv.showError) return null;
  if (v === null) return dv.allowBlank ? null : '빈 값은 입력할 수 없습니다.';
  const msg = dv.error || null;
  if (dv.type === 'list') {
    const opts = listOptions(si, dv, r, c);
    return opts.includes(formatValue(v, 'General')) ? null : msg || `목록 값만 입력할 수 있습니다: ${opts.join(', ')}`;
  }
  if (dv.type === 'decimal' || dv.type === 'whole' || dv.type === 'date') {
    if (typeof v !== 'number') return msg || (dv.type === 'date' ? '날짜를 입력하세요.' : '숫자를 입력하세요.');
    if (dv.type === 'whole' && !Number.isInteger(v)) return msg || '정수를 입력하세요.';
    const a = dv.f1 ? evalFormulaAt(si, dv.f1, r, c) : null;
    const b = dv.f2 ? evalFormulaAt(si, dv.f2, r, c) : null;
    const show = (x) => (dv.type === 'date' ? formatValue(x, 'yyyy-mm-dd') : formatValue(x, 'General'));
    let ok = true;
    switch (dv.op) {
      case 'between': ok = v >= a && v <= b; break;
      case 'notBetween': ok = v < a || v > b; break;
      case 'equal': ok = v === a; break;
      case 'notEqual': ok = v !== a; break;
      case 'greaterThan': ok = v > a; break;
      case 'lessThan': ok = v < a; break;
      case 'greaterThanOrEqual': ok = v >= a; break;
      case 'lessThanOrEqual': ok = v <= a; break;
    }
    if (!ok) return msg || (dv.op === 'between' ? `${show(a)} ~ ${show(b)} 사이 값을 입력하세요.` : '허용되지 않는 값입니다.');
  }
  return null;
}

// 값 적용 (편집 기록 포함)
function applyValue(editKey, value, record = true) {
  const [si, k] = editKey.split(':').map(Number);
  const sh = S.model.sheets[si];
  let cell = sh.cells.get(k);
  const prev = cell ? cell.v : null;
  if (record) S.undo.push({ editKey, prev, had: S.edits.has(editKey), prevEdit: S.edits.get(editKey), existed: !!cell });
  if (!cell) {
    const r = Math.floor(k / 16384), c = k % 16384;
    cell = { r, c, s: styleIdOf(sh, r, c), t: 'n', v: null, f: null };
    sh.cells.set(k, cell);
    sh.maxRow = Math.max(sh.maxRow, r);
    sh.maxCol = Math.max(sh.maxCol, c);
  }
  cell.v = value;
  if (cell.orig === undefined) cell.orig = prev;
  if (cell.orig === value || (cell.orig == null && value == null)) S.edits.delete(editKey);
  else S.edits.set(editKey, value);
  S.engine.invalidate();
}
function commitEdit(apply) {
  const ed = S.editing;
  if (!ed) return true;
  if (!apply) { cancelEdit(); return true; }
  const sh = S.model.sheets[ed.si];
  const text = ed.el.value;
  const res = parseInput(text, sh, ed.r, ed.c);
  if (res.error) { toast(res.error, 'error'); ed.el.focus(); return false; }
  const err = validate(sh, ed.si, ed.r, ed.c, res.value);
  if (err) { toast(err, 'error'); ed.el.focus(); return false; }
  S.editing = null;
  ed.el.remove();
  const k = `${ed.si}:${K(ed.r, ed.c)}`;
  const cur = sh.cells.get(K(ed.r, ed.c))?.v ?? null;
  if (cur !== res.value) {
    applyValue(k, res.value);
    persist();
    afterChange();
  }
  $('#wrap').focus();
  return true;
}
function setSelectedValue(text) {
  if (!S.sel) return;
  const si = S.current, sh = S.model.sheets[si];
  const { r, c } = S.sel;
  if (sh.cells.get(K(r, c))?.f != null) return;
  const res = parseInput(text, sh, r, c);
  if (res.error) { toast(res.error, 'error'); return; }
  const err = validate(sh, si, r, c, res.value);
  if (err) { toast(err, 'error'); return; }
  applyValue(`${si}:${K(r, c)}`, res.value);
  persist();
  afterChange();
}
function afterChange() {
  renderSheet();
  renderTabs();
  updateEditCount();
}
function undo() {
  const u = S.undo.pop();
  if (!u) { toast('되돌릴 작업이 없습니다.'); return; }
  const [si, k] = u.editKey.split(':').map(Number);
  const sh = S.model.sheets[si];
  const cell = sh.cells.get(k);
  if (cell) cell.v = u.prev;
  if (u.had) S.edits.set(u.editKey, u.prevEdit); else S.edits.delete(u.editKey);
  S.engine.invalidate();
  persist();
  if (si !== S.current) { S.current = si; S.sel = null; }
  S.sel = { r: Math.floor(k / 16384), c: k % 16384 };
  afterChange();
  toast('되돌렸습니다.');
}
function updateEditCount() {
  const n = S.edits.size;
  $('#editCount').textContent = n ? `수정 ${n}건` : '';
  $('#editCount').classList.toggle('on', n > 0);
  $('#btnUndo').disabled = !S.undo.length;
  $('#btnReset').disabled = !n;
}
function move(dr, dc) {
  if (!S.sel || !S.view) return;
  const { visRows, visCols } = S.view;
  let ri = visRows.indexOf(S.sel.r), ci = visCols.indexOf(S.sel.c);
  if (ri < 0) ri = 0;
  if (ci < 0) ci = 0;
  // 병합 셀 건너뛰기
  const sh = S.model.sheets[S.current];
  const m = sh.merges.find((g) => S.sel.r >= g.r1 && S.sel.r <= g.r2 && S.sel.c >= g.c1 && S.sel.c <= g.c2);
  if (m && dr > 0) ri = Math.max(ri, visRows.filter((r) => r <= m.r2).length - 1);
  if (m && dc > 0) ci = Math.max(ci, visCols.filter((c) => c <= m.c2).length - 1);
  ri = Math.max(0, Math.min(visRows.length - 1, ri + dr));
  ci = Math.max(0, Math.min(visCols.length - 1, ci + dc));
  select(visRows[ri], visCols[ci]);
}

// ---------------------------------------------------------------- 저장
function outName() {
  const d = new Date();
  const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const base = S.fileName || 'WBS.xlsx';
  if (/^\d{4}-\d{2}-\d{2}/.test(base)) return base.replace(/^\d{4}-\d{2}-\d{2}/, today);
  return `${today}_${base}`;
}
async function save() {
  if (!S.model) return;
  if (!commitEdit(true)) return;
  const btn = $('#btnSave');
  btn.disabled = true;
  btn.textContent = '저장 중…';
  try {
    const blob = await buildXlsx(JSZip, S.bytes, S.model, S.engine, S.edits);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = outName();
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
    toast(`'${a.download}' 로 저장했습니다.`);
  } catch (e) {
    console.error(e);
    toast('저장 실패: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '엑셀 저장';
  }
}

// ---------------------------------------------------------------- 이벤트
function bind() {
  $('#tabs').addEventListener('click', (e) => {
    const b = e.target.closest('.tab');
    if (!b) return;
    const name = S.model.sheets[Number(b.dataset.i)].name;
    if (decodeURIComponent(location.hash.slice(1)) === name) selectSheet(Number(b.dataset.i));
    else location.hash = encodeURIComponent(name);
  });
  window.addEventListener('hashchange', () => { const i = sheetFromHash(); if (i != null) selectSheet(i); });
  $('#sheetbar').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-level]');
    if (!b) return;
    const v = S.view;
    const lv = b.dataset.level;
    v.ost.collapsed.clear();
    if (lv !== 'all') {
      const k = Number(lv);
      for (const p of v.info.isParent) if (v.info.levels[p] >= k - 1) v.ost.collapsed.add(p);
    }
    renderSheet();
  });
  const wrap = $('#wrap');
  wrap.addEventListener('mousedown', (e) => {
    if (e.target.closest('.editor')) return;
    const ol = e.target.closest('button.ol');
    if (ol) {
      e.preventDefault();
      const r = Number(ol.dataset.r);
      const st = S.view.ost;
      if (st.collapsed.has(r)) st.collapsed.delete(r); else st.collapsed.add(r);
      // 펼칠 때 하위 그룹은 접힌 채로 둠
      renderSheet();
      return;
    }
    const td = e.target.closest('td[data-r]');
    if (td) { select(Number(td.dataset.r), Number(td.dataset.c), false); wrap.focus({ preventScroll: true }); }
  });
  wrap.addEventListener('dblclick', (e) => {
    const td = e.target.closest('td[data-r]');
    if (td) { select(Number(td.dataset.r), Number(td.dataset.c), false); startEdit(); }
  });
  wrap.addEventListener('keydown', (e) => {
    if (!S.model || S.editing) return;
    const map = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    if (map[e.key]) { e.preventDefault(); if (!S.sel) select(S.view.visRows[0], S.view.visCols[0]); else move(...map[e.key]); return; }
    if (!S.sel) return;
    if (e.key === 'Enter' || e.key === 'F2') { e.preventDefault(); startEdit(); return; }
    if (e.key === 'Tab') { e.preventDefault(); move(0, e.shiftKey ? -1 : 1); return; }
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); setSelectedValue(''); return; }
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const sh = S.model.sheets[S.current];
      if (sh.cells.get(K(S.sel.r, S.sel.c))?.f != null) return;
      if (dvFor(sh, S.sel.r, S.sel.c)?.type === 'list') { e.preventDefault(); startEdit(); return; }
      e.preventDefault();
      startEdit(e.key);
    }
  });
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); S.handle ? saveShared() : save(); }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !S.editing && document.activeElement?.id !== 'fin' && document.activeElement?.id !== 'filter') { e.preventDefault(); undo(); }
  });
  const fin = $('#fin');
  fin.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !fin.readOnly) { e.preventDefault(); setSelectedValue(fin.value); wrap.focus(); }
    if (e.key === 'Escape') { updateFormulaBar(); wrap.focus(); }
  });
  $('#btnSave').addEventListener('click', () => (S.handle ? saveShared() : save()));
  $('#btnDownload').addEventListener('click', save);
  $('#btnRefresh').addEventListener('click', refreshLatest);
  $('#bannerBtn').addEventListener('click', refreshLatest);
  $('#btnOpen').addEventListener('click', pickFile);
  $('#btnUndo').addEventListener('click', undo);
  $('#btnReset').addEventListener('click', () => {
    if (!S.edits.size || !confirm(`수정한 ${S.edits.size}건을 모두 취소하고 원본으로 되돌릴까요?`)) return;
    try { localStorage.removeItem(storageKey()); } catch { /* */ }
    openBytes(S.bytes, S.fileName, { handle: S.handle, lastModified: S.lastModified, restore: false, keepView: true });
  });
  const input = $('#fileInput');
  input.addEventListener('change', () => { openFile(input.files[0]); input.value = ''; });
  $('#openBig')?.addEventListener('click', pickFile);
  $('#openRecent')?.addEventListener('click', async () => { const h = await kvGet('lastHandle'); if (h) openHandle(h); });
  let dragN = 0;
  window.addEventListener('dragenter', (e) => { e.preventDefault(); dragN++; document.body.classList.add('dragging'); });
  window.addEventListener('dragleave', () => { if (--dragN <= 0) { dragN = 0; document.body.classList.remove('dragging'); } });
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    dragN = 0;
    document.body.classList.remove('dragging');
    const file = e.dataTransfer.files[0];
    const item = [...e.dataTransfer.items].find((i) => i.kind === 'file');
    const hp = item && item.getAsFileSystemHandle ? item.getAsFileSystemHandle() : null;
    if (hp) hp.then((h) => (h && h.kind === 'file' ? openHandle(h) : openFile(file))).catch(() => openFile(file));
    else openFile(file);
  });
  setInterval(watchFile, 15000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) watchFile(); });
  window.addEventListener('beforeunload', (e) => { if (S.edits.size) { e.preventDefault(); e.returnValue = ''; } });
  let rt;
  window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => S.model && renderSheet(), 200); });
}

bind();
kvGet('lastHandle').then((h) => {
  if (h && h.name && $('#openRecent')) { $('#openRecent').textContent = `최근 파일 다시 열기: ${h.name}`; $('#openRecent').hidden = false; }
});
const tpl = window.__WBS_TEMPLATE__;
if (tpl && tpl.data) {
  const bin = atob(tpl.data);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  openBytes(bytes.buffer, tpl.name || 'WBS.xlsx');
}
// 디버그/테스트용
window.__wbs = { S, save, saveShared, openHandle, refreshLatest, watchFile, buildXlsx, serialToDate };
