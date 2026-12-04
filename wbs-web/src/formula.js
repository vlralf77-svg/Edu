// 경량 엑셀 수식 엔진: 토크나이저 · 공유수식 이동 · 파서 · 계산기
import { formatValue, serialToDate, dateToSerial, todaySerial } from './numfmt.js';

export class XErr {
  constructor(code) { this.code = code; }
  toString() { return this.code; }
}
export const ERR = {
  NA: new XErr('#N/A'), VALUE: new XErr('#VALUE!'), REF: new XErr('#REF!'),
  DIV0: new XErr('#DIV/0!'), NUM: new XErr('#NUM!'), NAME: new XErr('#NAME?'), NULL: new XErr('#NULL!'),
};
const ERR_BY_CODE = Object.fromEntries(Object.values(ERR).map((e) => [e.code, e]));
export const errFromCode = (c) => ERR_BY_CODE[c] || new XErr(c);
export const isErr = (v) => v instanceof XErr;

export const MAX_ROWS = 1048576;
export function colToNum(s) {
  let n = 0;
  for (const ch of s.toUpperCase()) n = n * 26 + (ch.charCodeAt(0) - 64);
  return n;
}
export function numToCol(n) {
  let s = '';
  while (n > 0) { const m = (n - 1) % 26; s = String.fromCharCode(65 + m) + s; n = Math.floor((n - 1) / 26); }
  return s;
}
export function parseA1(a) {
  const m = /^\$?([A-Za-z]{1,3})\$?(\d+)$/.exec(a);
  return m ? { c: colToNum(m[1]), r: Number(m[2]) } : null;
}
export function parseRangeA1(s) {
  const [a, b] = s.split(':');
  const p = parseA1(a), q = b ? parseA1(b) : p;
  if (!p || !q) return null;
  return { r1: Math.min(p.r, q.r), c1: Math.min(p.c, q.c), r2: Math.max(p.r, q.r), c2: Math.max(p.c, q.c) };
}

// ---------------------------------------------------------------- 토크나이저
const SHEET_RE = /^(?:'((?:[^']|'')+)'|([^\s!'"(),:;=<>&+\-*/^%{}#]+))!/;
const CELL_RE = /^(\$?)([A-Za-z]{1,3})(\$?)(\d+)(?::(\$?)([A-Za-z]{1,3})(\$?)(\d+))?(?![A-Za-z0-9_(.!])/;
const COL_RE = /^(\$?)([A-Za-z]{1,3}):(\$?)([A-Za-z]{1,3})(?![A-Za-z0-9_(.!])/;
const ROW_RE = /^(\$?)(\d+):(\$?)(\d+)(?![0-9.])/;
const NUM_RE = /^(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?/;
const IDENT_RE = /^[A-Za-z_\\][A-Za-z0-9_.]*/;
const ERR_RE = /^#(?:N\/A|VALUE!|REF!|DIV\/0!|NUM!|NAME\?|NULL!)/;

export function tokenize(s) {
  const toks = [];
  let i = 0;
  while (i < s.length) {
    const ch = s[i];
    const start = i;
    if (/\s/.test(ch)) { i++; continue; }
    if (ch === '"') {
      let j = i + 1, out = '';
      while (j < s.length) {
        if (s[j] === '"') { if (s[j + 1] === '"') { out += '"'; j += 2; continue; } break; }
        out += s[j++];
      }
      i = j + 1;
      toks.push({ t: 'str', v: out, start, end: i });
      continue;
    }
    const rest = s.slice(i);
    let m = ERR_RE.exec(rest);
    if (m) { i += m[0].length; toks.push({ t: 'err', v: m[0], start, end: i }); continue; }
    // (시트!)참조
    let sheet = null, sheetSrc = '', skip = 0;
    const sm = SHEET_RE.exec(rest);
    if (sm) { sheet = sm[1] !== undefined ? sm[1].replace(/''/g, "'") : sm[2]; sheetSrc = sm[0]; skip = sm[0].length; }
    const r2 = rest.slice(skip);
    if ((m = CELL_RE.exec(r2))) {
      const a = { cabs: !!m[1], c: colToNum(m[2]), rabs: !!m[3], r: Number(m[4]) };
      const b = m[6] ? { cabs: !!m[5], c: colToNum(m[6]), rabs: !!m[7], r: Number(m[8]) } : null;
      i += skip + m[0].length;
      toks.push({ t: 'ref', kind: 'cell', sheet, sheetSrc, a, b, start, end: i });
      continue;
    }
    if ((m = COL_RE.exec(r2))) {
      const a = { cabs: !!m[1], c: colToNum(m[2]) }, b = { cabs: !!m[3], c: colToNum(m[4]) };
      i += skip + m[0].length;
      toks.push({ t: 'ref', kind: 'col', sheet, sheetSrc, a, b, start, end: i });
      continue;
    }
    if (sheet && (m = ROW_RE.exec(r2))) {
      const a = { rabs: !!m[1], r: Number(m[2]) }, b = { rabs: !!m[3], r: Number(m[4]) };
      i += skip + m[0].length;
      toks.push({ t: 'ref', kind: 'row', sheet, sheetSrc, a, b, start, end: i });
      continue;
    }
    if (sheet) { i += skip; toks.push({ t: 'err', v: '#REF!', start, end: i }); continue; }
    if ((m = NUM_RE.exec(rest))) { i += m[0].length; toks.push({ t: 'num', v: Number(m[0]), start, end: i }); continue; }
    if ((m = IDENT_RE.exec(rest))) {
      i += m[0].length;
      let j = i;
      while (j < s.length && s[j] === ' ') j++;
      const name = m[0].replace(/^_xlfn\.|^_xlws\./i, '').toUpperCase();
      if (s[j] === '(') toks.push({ t: 'func', v: name, start, end: i });
      else if (name === 'TRUE' || name === 'FALSE') toks.push({ t: 'bool', v: name === 'TRUE', start, end: i });
      else toks.push({ t: 'name', v: m[0], start, end: i });
      continue;
    }
    const two = s.slice(i, i + 2);
    if (two === '<>' || two === '<=' || two === '>=') { i += 2; toks.push({ t: 'op', v: two, start, end: i }); continue; }
    if ('+-*/^&=<>%'.includes(ch)) { i++; toks.push({ t: 'op', v: ch, start, end: i }); continue; }
    if (ch === '(' || ch === ')' || ch === ',' || ch === ';' || ch === '{' || ch === '}') {
      i++; toks.push({ t: ch === ';' ? ',' : ch, start, end: i }); continue;
    }
    i++; toks.push({ t: 'unknown', v: ch, start, end: i });
  }
  return toks;
}

// 공유 수식(shared formula)을 dr 행, dc 열만큼 이동한 수식 문자열
export function shiftFormula(f, dr, dc) {
  if (!dr && !dc) return f;
  const toks = tokenize(f);
  let out = '', pos = 0;
  const cell = (p) => {
    let c = p.c, r = p.r;
    if (!p.cabs) c += dc;
    if (!p.rabs) r += dr;
    if (c < 1 || r < 1) return null;
    return (p.cabs ? '$' : '') + numToCol(c) + (p.rabs ? '$' : '') + r;
  };
  const col = (p) => { const c = p.cabs ? p.c : p.c + dc; return c < 1 ? null : (p.cabs ? '$' : '') + numToCol(c); };
  const row = (p) => { const r = p.rabs ? p.r : p.r + dr; return r < 1 ? null : (p.rabs ? '$' : '') + r; };
  for (const t of toks) {
    if (t.t !== 'ref') continue;
    out += f.slice(pos, t.start);
    let txt;
    if (t.kind === 'cell') { const a = cell(t.a), b = t.b ? cell(t.b) : ''; txt = a == null || b == null ? '#REF!' : a + (t.b ? ':' + b : ''); }
    else if (t.kind === 'col') { const a = col(t.a), b = col(t.b); txt = a == null || b == null ? '#REF!' : a + ':' + b; }
    else { const a = row(t.a), b = row(t.b); txt = a == null || b == null ? '#REF!' : a + ':' + b; }
    out += t.sheetSrc + txt;
    pos = t.end;
  }
  return out + f.slice(pos);
}

// ---------------------------------------------------------------- 파서
const BIN = { '=': 1, '<>': 1, '<': 1, '>': 1, '<=': 1, '>=': 1, '&': 2, '+': 3, '-': 3, '*': 4, '/': 4, '^': 5 };

export function parseFormula(src) {
  const toks = tokenize(src.startsWith('=') ? src.slice(1) : src);
  let p = 0;
  const peek = () => toks[p];
  const fail = (msg) => { throw new Error('수식 해석 오류: ' + msg + ' — ' + src); };
  function expr(minPrec) {
    let left = unary();
    for (;;) {
      const t = peek();
      if (!t || t.t !== 'op') break;
      const prec = BIN[t.v];
      if (prec === undefined || prec < minPrec) break;
      p++;
      const right = expr(prec + 1);
      left = { k: 'bin', op: t.v, a: left, b: right };
    }
    return left;
  }
  function unary() {
    const t = peek();
    if (t && t.t === 'op' && (t.v === '-' || t.v === '+')) {
      p++;
      const a = unary();
      return t.v === '-' ? { k: 'neg', a } : a;
    }
    return postfix(primary());
  }
  function postfix(node) {
    while (peek() && peek().t === 'op' && peek().v === '%') { p++; node = { k: 'pct', a: node }; }
    return node;
  }
  function primary() {
    const t = toks[p++];
    if (!t) fail('예상치 못한 끝');
    switch (t.t) {
      case 'num': return { k: 'lit', v: t.v };
      case 'str': return { k: 'lit', v: t.v };
      case 'bool': return { k: 'lit', v: t.v };
      case 'err': return { k: 'lit', v: errFromCode(t.v) };
      case 'ref': return { k: 'ref', t };
      case 'name': return { k: 'lit', v: ERR.NAME };
      case '(': { const e = expr(1); if (!peek() || peek().t !== ')') fail(') 누락'); p++; return e; }
      case '{': {
        // 배열 상수 {1,2;3,4} — 단순 지원(1행)
        const row = [];
        while (peek() && peek().t !== '}') { if (peek().t === ',') { p++; continue; } row.push(primary().v); }
        p++;
        return { k: 'lit', v: [row] };
      }
      case 'func': {
        p++; // '('
        const args = [];
        if (peek() && peek().t === ')') { p++; return { k: 'fn', name: t.v, args }; }
        for (;;) {
          if (peek() && (peek().t === ',' || peek().t === ')')) args.push({ k: 'missing' });
          else args.push(expr(1));
          const n = toks[p++];
          if (!n) fail(') 누락');
          if (n.t === ')') break;
          if (n.t !== ',') fail('인수 구분 오류');
        }
        return { k: 'fn', name: t.v, args };
      }
      default: fail('알 수 없는 토큰 ' + (t.v ?? t.t));
    }
  }
  const ast = expr(1);
  if (p < toks.length) fail('남는 토큰');
  return ast;
}

// ---------------------------------------------------------------- 계산
export class Range {
  constructor(si, r1, c1, r2, c2) { this.si = si; this.r1 = r1; this.c1 = c1; this.r2 = r2; this.c2 = c2; }
  get rows() { return this.r2 - this.r1 + 1; }
  get cols() { return this.c2 - this.c1 + 1; }
}

const toNumber = (v) => {
  if (v === null || v === undefined) return 0;
  if (typeof v === 'number') return v;
  if (typeof v === 'boolean') return v ? 1 : 0;
  if (isErr(v)) return v;
  if (typeof v === 'string') {
    const s = v.trim();
    if (s === '') return ERR.VALUE;
    const pct = s.endsWith('%');
    const n = Number((pct ? s.slice(0, -1) : s).replace(/,/g, ''));
    if (!isNaN(n)) return pct ? n / 100 : n;
    const dm = /^(\d{4})[-./](\d{1,2})[-./](\d{1,2})$/.exec(s);
    if (dm) return dateToSerial(+dm[1], +dm[2], +dm[3]);
    return ERR.VALUE;
  }
  return ERR.VALUE;
};
const toText = (v) => {
  if (v === null || v === undefined) return '';
  if (typeof v === 'boolean') return v ? 'TRUE' : 'FALSE';
  if (typeof v === 'number') return String(Number(v.toPrecision(15)));
  return String(v);
};
const toBool = (v) => {
  if (v === null || v === undefined) return false;
  if (typeof v === 'boolean') return v;
  if (typeof v === 'number') return v !== 0;
  if (isErr(v)) return v;
  const u = String(v).toUpperCase();
  if (u === 'TRUE') return true;
  if (u === 'FALSE') return false;
  return ERR.VALUE;
};
const typeRank = (v) => (typeof v === 'number' ? 0 : typeof v === 'string' ? 1 : 2);
function compare(a, b) {
  if (a === null || a === undefined) a = typeof b === 'string' ? '' : typeof b === 'boolean' ? false : 0;
  if (b === null || b === undefined) b = typeof a === 'string' ? '' : typeof a === 'boolean' ? false : 0;
  const ra = typeRank(a), rb = typeRank(b);
  if (ra !== rb) return ra - rb;
  if (typeof a === 'string') { const x = a.toLowerCase(), y = b.toLowerCase(); return x < y ? -1 : x > y ? 1 : 0; }
  if (typeof a === 'number') {
    if (a === b) return 0;
    const d = Math.abs(a - b);
    if (d <= 1e-12 * Math.max(Math.abs(a), Math.abs(b))) return 0;
    return a < b ? -1 : 1;
  }
  return (a ? 1 : 0) - (b ? 1 : 0);
}
function roundX(x, d) {
  const f = Math.pow(10, d);
  const y = Number((Math.abs(x) * f).toPrecision(15));
  return (Math.sign(x) * Math.round(y)) / f;
}
function wildcardRe(s) {
  let re = '';
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (ch === '~' && i + 1 < s.length) { re += s[++i].replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); continue; }
    if (ch === '*') re += '[\\s\\S]*';
    else if (ch === '?') re += '[\\s\\S]';
    else re += ch.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }
  return new RegExp('^' + re + '$', 'i');
}
function makeCriteria(crit) {
  if (isErr(crit)) return () => false;
  if (crit === null || crit === undefined) crit = '';
  if (typeof crit === 'number') return (v) => typeof v === 'number' && compare(v, crit) === 0;
  if (typeof crit === 'boolean') return (v) => v === crit;
  const m = /^(<=|>=|<>|<|>|=)?([\s\S]*)$/.exec(crit);
  const op = m[1] || '=';
  const operand = m[2];
  const n = operand.trim() === '' ? NaN : Number(operand);
  const up = operand.toUpperCase();
  let target;
  if (!isNaN(n)) target = n;
  else if (up === 'TRUE' || up === 'FALSE') target = up === 'TRUE';
  else {
    const dm = /^(\d{4})[-./](\d{1,2})[-./](\d{1,2})$/.exec(operand.trim());
    target = dm ? dateToSerial(+dm[1], +dm[2], +dm[3]) : operand;
  }
  if (operand === '') {
    if (op === '=') return (v) => v === null || v === undefined || v === '';
    if (op === '<>') return (v) => !(v === null || v === undefined || v === '');
  }
  if (typeof target === 'string' && (op === '=' || op === '<>')) {
    const re = /[*?~]/.test(target) ? wildcardRe(target) : null;
    const eq = (v) => typeof v === 'string' && (re ? re.test(v) : v.toLowerCase() === target.toLowerCase());
    return op === '=' ? eq : (v) => !eq(v);
  }
  return (v) => {
    if (v === null || v === undefined || isErr(v)) return op === '<>';
    if (typeRank(v) !== typeRank(target)) return op === '<>';
    const c = compare(v, target);
    switch (op) {
      case '=': return c === 0;
      case '<>': return c !== 0;
      case '<': return c < 0;
      case '>': return c > 0;
      case '<=': return c <= 0;
      case '>=': return c >= 0;
    }
    return false;
  };
}

function networkdays(s, e, holidays) {
  s = Math.floor(s); e = Math.floor(e);
  let sign = 1;
  if (s > e) { [s, e] = [e, s]; sign = -1; }
  const wd = (x) => serialToDate(x).getUTCDay(); // 0=일
  const days = e - s + 1;
  const full = Math.floor(days / 7);
  let count = full * 5;
  for (let x = s + full * 7; x <= e; x++) { const d = wd(x); if (d !== 0 && d !== 6) count++; }
  if (holidays) {
    const seen = new Set();
    for (const h of holidays) {
      if (typeof h !== 'number') continue;
      const hd = Math.floor(h);
      if (hd < s || hd > e || seen.has(hd)) continue;
      seen.add(hd);
      const d = wd(hd);
      if (d !== 0 && d !== 6) count--;
    }
  }
  return sign * count;
}

const LIFT = {
  ISNUMBER: [0], ISTEXT: [0], ISBLANK: [0], ISERROR: [0], ISNA: [0], N: [0], NOT: [0], VALUE: [0],
  LEFT: [0, 1], RIGHT: [0, 1], MID: [0, 1, 2], LEN: [0], TRIM: [0], UPPER: [0], LOWER: [0], TEXT: [0, 1],
  ROUND: [0, 1], ROUNDUP: [0, 1], ROUNDDOWN: [0, 1], ABS: [0], INT: [0], MOD: [0, 1], MATCH: [0],
  IF: [0, 1, 2], IFERROR: [0, 1], YEAR: [0], MONTH: [0], DAY: [0], WEEKDAY: [0],
};

export class Engine {
  // sheets: [{name, cells: Map(key->{r,c,v,f}), maxRow, maxCol}]
  constructor(sheets) {
    this.sheets = sheets;
    this.byName = new Map(sheets.map((s, i) => [s.name.toLowerCase(), i]));
    this.cache = sheets.map(() => new Map());
    this.computing = new Set();
    this.today = null; // 고정 기준일(테스트용). null 이면 실제 오늘
  }
  static key(r, c) { return r * 16384 + c; }
  invalidate() { this.cache = this.sheets.map(() => new Map()); }
  todaySerial() { return this.today ?? todaySerial(); }

  getCell(si, r, c) { return this.sheets[si]?.cells.get(Engine.key(r, c)); }

  getValue(si, r, c) {
    const cell = this.getCell(si, r, c);
    if (!cell) return null;
    if (cell.f == null) return cell.v ?? null;
    const k = Engine.key(r, c);
    const cache = this.cache[si];
    if (cache.has(k)) return cache.get(k);
    const ck = si + ':' + k;
    if (this.computing.has(ck)) return 0; // 순환 참조
    this.computing.add(ck);
    let v;
    try {
      if (cell.ast === undefined) {
        try { cell.ast = parseFormula(cell.f); } catch (e) { cell.ast = null; cell.parseError = e.message; }
      }
      v = cell.ast ? this.finalize(this.evalNode(cell.ast, { si, r, c }), { si, r, c }) : ERR.NAME;
    } catch (e) {
      if (e instanceof RangeError) { this.computing.delete(ck); throw e; }
      v = ERR.VALUE;
    }
    this.computing.delete(ck);
    cache.set(k, v);
    return v;
  }

  // 모든 수식 셀 계산 (얕은 재귀부터 차례로 채워 스택 넘침 방지)
  computeAll() {
    for (let pass = 0; pass < 4; pass++) {
      let overflow = false;
      this.sheets.forEach((sh, si) => {
        const keys = [...sh.cells.keys()].sort((a, b) => a - b);
        for (const k of keys) {
          const cell = sh.cells.get(k);
          if (cell.f == null) continue;
          try { this.getValue(si, cell.r, cell.c); } catch (e) { if (e instanceof RangeError) { overflow = true; this.computing.clear(); } else throw e; }
        }
      });
      if (!overflow) break;
    }
  }

  finalize(v, ctx) {
    if (v instanceof Range) v = this.intersect(v, ctx);
    if (Array.isArray(v)) v = v[0]?.[0] ?? null;
    if (v === null || v === undefined) return 0;
    if (typeof v === 'number' && !isFinite(v)) return ERR.NUM;
    return v;
  }

  intersect(rg, ctx) {
    if (rg.rows === 1 && rg.cols === 1) return this.getValue(rg.si, rg.r1, rg.c1);
    if (rg.cols === 1 && ctx.si === rg.si && ctx.r >= rg.r1 && ctx.r <= rg.r2) return this.getValue(rg.si, ctx.r, rg.c1);
    if (rg.rows === 1 && ctx.si === rg.si && ctx.c >= rg.c1 && ctx.c <= rg.c2) return this.getValue(rg.si, rg.r1, ctx.c);
    if (rg.cols === 1 && ctx.si !== rg.si && ctx.r >= rg.r1 && ctx.r <= rg.r2) return this.getValue(rg.si, ctx.r, rg.c1);
    return ERR.VALUE;
  }

  rangeValues(rg) {
    const out = [];
    for (let r = rg.r1; r <= rg.r2; r++) {
      const row = [];
      for (let c = rg.c1; c <= rg.c2; c++) row.push(this.getValue(rg.si, r, c));
      out.push(row);
    }
    return out;
  }

  // 인수 → 2차원 배열
  toArray(x) {
    if (x instanceof Range) return this.rangeValues(x);
    if (Array.isArray(x)) return x;
    return [[x]];
  }
  // 인수 → 평탄화된 값 목록 (참조 여부 표시)
  flat(x) {
    if (x instanceof Range) return { ref: true, vals: this.rangeValues(x).flat() };
    if (Array.isArray(x)) return { ref: true, vals: x.flat() };
    return { ref: false, vals: [x] };
  }
  scalar(x, ctx) {
    if (x instanceof Range) return this.intersect(x, ctx);
    if (Array.isArray(x)) return x[0]?.[0] ?? null;
    return x;
  }

  resolveRef(t, ctx) {
    let si = ctx.si;
    if (t.sheet != null) {
      const idx = this.byName.get(t.sheet.toLowerCase());
      if (idx === undefined) return ERR.REF;
      si = idx;
    }
    const sh = this.sheets[si];
    if (t.kind === 'cell') {
      const b = t.b || t.a;
      return new Range(si, Math.min(t.a.r, b.r), Math.min(t.a.c, b.c), Math.max(t.a.r, b.r), Math.max(t.a.c, b.c));
    }
    if (t.kind === 'col') {
      return new Range(si, 1, Math.min(t.a.c, t.b.c), Math.max(1, sh.maxRow), Math.max(t.a.c, t.b.c));
    }
    return new Range(si, Math.min(t.a.r, t.b.r), 1, Math.max(t.a.r, t.b.r), Math.max(1, sh.maxCol));
  }

  lift2(a, b, fn) {
    const A = Array.isArray(a), B = Array.isArray(b);
    if (!A && !B) return fn(a, b);
    const rows = Math.max(A ? a.length : 1, B ? b.length : 1);
    const cols = Math.max(A ? a[0].length : 1, B ? b[0].length : 1);
    const get = (x, isA, r, c) => {
      if (!isA) return x;
      const rr = x.length === 1 ? 0 : r, cc = x[0].length === 1 ? 0 : c;
      if (rr >= x.length || cc >= x[0].length) return ERR.NA;
      return x[rr][cc];
    };
    const out = [];
    for (let r = 0; r < rows; r++) {
      const row = [];
      for (let c = 0; c < cols; c++) row.push(fn(get(a, A, r, c), get(b, B, r, c)));
      out.push(row);
    }
    return out;
  }
  lift1(a, fn) { return Array.isArray(a) ? a.map((row) => row.map(fn)) : fn(a); }

  operand(x, ctx) {
    if (x instanceof Range) return x.rows === 1 && x.cols === 1 ? this.getValue(x.si, x.r1, x.c1) : this.rangeValues(x);
    return x;
  }

  evalNode(n, ctx) {
    switch (n.k) {
      case 'lit': return n.v;
      case 'val': return n.v;
      case 'missing': return null;
      case 'ref': return this.resolveRef(n.t, ctx);
      case 'neg': return this.lift1(this.operand(this.evalNode(n.a, ctx), ctx), (v) => { const x = toNumber(v); return isErr(x) ? x : -x; });
      case 'pct': return this.lift1(this.operand(this.evalNode(n.a, ctx), ctx), (v) => { const x = toNumber(v); return isErr(x) ? x : x / 100; });
      case 'bin': return this.evalBin(n, ctx);
      case 'fn': return this.evalFn(n, ctx);
    }
    return ERR.VALUE;
  }

  evalBin(n, ctx) {
    const a = this.operand(this.evalNode(n.a, ctx), ctx);
    const b = this.operand(this.evalNode(n.b, ctx), ctx);
    const op = n.op;
    return this.lift2(a, b, (x, y) => {
      if (isErr(x)) return x;
      if (isErr(y)) return y;
      if (op === '&') return toText(x) + toText(y);
      if (op === '=' || op === '<>' || op === '<' || op === '>' || op === '<=' || op === '>=') {
        const c = compare(x, y);
        switch (op) {
          case '=': return c === 0; case '<>': return c !== 0; case '<': return c < 0;
          case '>': return c > 0; case '<=': return c <= 0; default: return c >= 0;
        }
      }
      const p = toNumber(x); if (isErr(p)) return p;
      const q = toNumber(y); if (isErr(q)) return q;
      switch (op) {
        case '+': return p + q;
        case '-': return p - q;
        case '*': return p * q;
        case '/': return q === 0 ? ERR.DIV0 : p / q;
        case '^': { const r = Math.pow(p, q); return isFinite(r) ? r : ERR.NUM; }
      }
      return ERR.VALUE;
    });
  }

  evalFn(n, ctx) {
    const name = n.name;
    // 배열 문맥(SUMPRODUCT 인수 등)에서는 스칼라 함수를 원소별로 계산
    const lift = ctx.array && LIFT[name];
    if (lift) {
      const vals = n.args.map((a) => this.evalNode(a, ctx));
      const isMulti = (v) => (v instanceof Range && (v.rows > 1 || v.cols > 1)) || (Array.isArray(v) && (v.length > 1 || v[0].length > 1));
      if (lift.some((i) => isMulti(vals[i]))) {
        const arrs = vals.map((v, i) => (lift.includes(i) ? this.operand(v, ctx) : v));
        let R = 1, C = 1;
        lift.forEach((i) => { if (Array.isArray(arrs[i])) { R = Math.max(R, arrs[i].length); C = Math.max(C, arrs[i][0].length); } });
        const out = [];
        for (let r = 0; r < R; r++) {
          const row = [];
          for (let c = 0; c < C; c++) {
            const args = arrs.map((v, i) => {
              if (!lift.includes(i) || !Array.isArray(v)) return { k: 'val', v };
              const rr = v.length === 1 ? 0 : r, cc = v[0].length === 1 ? 0 : c;
              return { k: 'val', v: v[rr]?.[cc] ?? ERR.NA };
            });
            row.push(this.scalar(this.evalFn({ k: 'fn', name, args }, { ...ctx, array: false }), ctx));
          }
          out.push(row);
        }
        return out;
      }
      n = { k: 'fn', name, args: vals.map((v) => ({ k: 'val', v })) };
    }
    if (name === 'SUMPRODUCT' && !ctx.array) ctx = { ...ctx, array: true };
    const ev = (i) => (i < n.args.length ? this.evalNode(n.args[i], ctx) : undefined);
    const sc = (i) => this.scalar(ev(i), ctx);
    const num = (i) => toNumber(sc(i));
    // 지연 평가가 필요한 함수
    if (name === 'IF') {
      const c = toBool(sc(0));
      if (isErr(c)) return c;
      if (c) return n.args.length > 1 ? (n.args[1].k === 'missing' ? 0 : ev(1)) : true;
      return n.args.length > 2 ? (n.args[2].k === 'missing' ? 0 : ev(2)) : false;
    }
    if (name === 'IFERROR' || name === 'IFNA') {
      const v = sc(0);
      if (name === 'IFERROR' ? isErr(v) : v === ERR.NA) return n.args[1]?.k === 'missing' ? 0 : ev(1);
      return v;
    }
    if (name === 'CHOOSE') {
      const i = Math.floor(num(0));
      if (isErr(i)) return i;
      if (i < 1 || i >= n.args.length) return ERR.VALUE;
      return ev(i);
    }
    const args = n.args.map((a) => this.evalNode(a, ctx));
    const firstErr = (vals) => vals.find(isErr);
    switch (name) {
      case 'TODAY': return this.todaySerial();
      case 'NOW': return this.todaySerial() + (Date.now() % 86400000) / 86400000;
      case 'ROW': return args.length && args[0] instanceof Range ? args[0].r1 : ctx.r;
      case 'COLUMN': return args.length && args[0] instanceof Range ? args[0].c1 : ctx.c;
      case 'ROWS': return args[0] instanceof Range ? args[0].rows : this.toArray(args[0]).length;
      case 'COLUMNS': return args[0] instanceof Range ? args[0].cols : this.toArray(args[0])[0].length;
      case 'SUM': case 'AVERAGE': case 'MIN': case 'MAX': case 'COUNT': case 'COUNTA': case 'PRODUCT': {
        const nums = [];
        let counta = 0;
        for (const a of args) {
          const { ref, vals } = this.flat(a);
          for (const v of vals) {
            if (v !== null && v !== undefined && !(ref && v === '' && false)) counta++;
            if (ref) {
              if (isErr(v)) { if (name !== 'COUNT' && name !== 'COUNTA') return v; continue; }
              if (typeof v === 'number') nums.push(v);
            } else {
              if (name === 'COUNTA') continue;
              const x = toNumber(v);
              if (isErr(x)) { if (name === 'COUNT') continue; return x; }
              if (v === null) continue;
              nums.push(x);
            }
          }
        }
        if (name === 'COUNT') return nums.length;
        if (name === 'COUNTA') return counta;
        if (name === 'SUM') return nums.reduce((s, x) => s + x, 0);
        if (name === 'PRODUCT') return nums.reduce((s, x) => s * x, 1);
        if (name === 'AVERAGE') return nums.length ? nums.reduce((s, x) => s + x, 0) / nums.length : ERR.DIV0;
        if (!nums.length) return 0;
        return name === 'MIN' ? Math.min(...nums) : Math.max(...nums);
      }
      case 'SUMPRODUCT': {
        const arrs = args.map((a) => this.toArray(a));
        const R = arrs[0].length, C = arrs[0][0].length;
        if (arrs.some((a) => a.length !== R || a[0].length !== C)) return ERR.VALUE;
        let s = 0;
        for (let r = 0; r < R; r++) for (let c = 0; c < C; c++) {
          let p = 1;
          for (const a of arrs) {
            const v = a[r][c];
            if (isErr(v)) return v;
            p *= typeof v === 'number' ? v : 0;
          }
          s += p;
        }
        return s;
      }
      case 'COUNTIF': case 'SUMIF': case 'AVERAGEIF': {
        if (!(args[0] instanceof Range) && !Array.isArray(args[0])) return ERR.VALUE;
        const test = makeCriteria(this.scalar(args[1], ctx));
        const rv = this.toArray(args[0]);
        let sv = rv;
        if (name !== 'COUNTIF' && args[2] !== undefined) {
          const sr = args[2];
          sv = sr instanceof Range ? this.rangeValues(new Range(sr.si, sr.r1, sr.c1, sr.r1 + rv.length - 1, sr.c1 + rv[0].length - 1)) : this.toArray(sr);
        }
        let cnt = 0, sum = 0;
        rv.forEach((row, r) => row.forEach((v, c) => {
          if (!test(v)) return;
          cnt++;
          const x = sv[r]?.[c];
          if (typeof x === 'number') sum += x;
        }));
        return name === 'COUNTIF' ? cnt : name === 'SUMIF' ? sum : cnt ? sum / cnt : ERR.DIV0;
      }
      case 'COUNTIFS': case 'SUMIFS': case 'AVERAGEIFS': {
        const off = name === 'COUNTIFS' ? 0 : 1;
        const pairs = [];
        for (let i = off; i + 1 < args.length; i += 2) pairs.push([this.toArray(args[i]), makeCriteria(this.scalar(args[i + 1], ctx))]);
        if (!pairs.length) return ERR.VALUE;
        const R = pairs[0][0].length, C = pairs[0][0][0].length;
        if (pairs.some(([a]) => a.length !== R || a[0].length !== C)) return ERR.VALUE;
        const sv = off ? this.toArray(args[0]) : null;
        let cnt = 0, sum = 0;
        for (let r = 0; r < R; r++) for (let c = 0; c < C; c++) {
          if (!pairs.every(([a, t]) => t(a[r][c]))) continue;
          cnt++;
          const x = sv?.[r]?.[c];
          if (typeof x === 'number') sum += x;
        }
        return name === 'COUNTIFS' ? cnt : name === 'SUMIFS' ? sum : cnt ? sum / cnt : ERR.DIV0;
      }
      case 'AND': case 'OR': case 'XOR': {
        const bs = [];
        for (const a of args) {
          const { ref, vals } = this.flat(a);
          for (const v of vals) {
            if (isErr(v)) return v;
            if (ref) { if (typeof v === 'boolean') bs.push(v); else if (typeof v === 'number') bs.push(v !== 0); }
            else { const b = toBool(v); if (isErr(b)) return b; bs.push(b); }
          }
        }
        if (!bs.length) return ERR.VALUE;
        if (name === 'AND') return bs.every(Boolean);
        if (name === 'OR') return bs.some(Boolean);
        return bs.filter(Boolean).length % 2 === 1;
      }
      case 'NOT': { const b = toBool(this.scalar(args[0], ctx)); return isErr(b) ? b : !b; }
      case 'TRUE': return true;
      case 'FALSE': return false;
      case 'ISNUMBER': return typeof this.scalar(args[0], ctx) === 'number';
      case 'ISTEXT': return typeof this.scalar(args[0], ctx) === 'string';
      case 'ISBLANK': { const v = this.scalar(args[0], ctx); return v === null || v === undefined; }
      case 'ISERROR': return isErr(this.scalar(args[0], ctx));
      case 'ISNA': return this.scalar(args[0], ctx) === ERR.NA;
      case 'N': {
        const v = this.scalar(args[0], ctx);
        if (typeof v === 'number') return v;
        if (typeof v === 'boolean') return v ? 1 : 0;
        if (isErr(v)) return v;
        return 0;
      }
      case 'ROUND': case 'ROUNDUP': case 'ROUNDDOWN': {
        const x = num(0); if (isErr(x)) return x;
        const d = args.length > 1 ? num(1) : 0; if (isErr(d)) return d;
        const di = Math.trunc(d);
        if (name === 'ROUND') return roundX(x, di);
        const f = Math.pow(10, di);
        const y = Number((Math.abs(x) * f).toPrecision(15));
        return (Math.sign(x) * (name === 'ROUNDUP' ? Math.ceil(y) : Math.floor(y))) / f;
      }
      case 'INT': { const x = num(0); return isErr(x) ? x : Math.floor(x); }
      case 'ABS': { const x = num(0); return isErr(x) ? x : Math.abs(x); }
      case 'MOD': { const x = num(0), y = num(1); if (isErr(x)) return x; if (isErr(y)) return y; if (y === 0) return ERR.DIV0; return x - y * Math.floor(x / y); }
      case 'INDEX': {
        const a = args[0];
        let r = args.length > 1 ? toNumber(this.scalar(args[1], ctx)) : 0;
        let c = args.length > 2 ? toNumber(this.scalar(args[2], ctx)) : 0;
        if (isErr(r)) return r;
        if (isErr(c)) return c;
        r = Math.trunc(r); c = Math.trunc(c);
        if (a instanceof Range) {
          if (args.length <= 2) { if (a.cols === 1) c = 1; else if (a.rows === 1) { c = r; r = 1; } }
          if (r < 0 || c < 0 || r > a.rows || c > a.cols) return ERR.REF;
          if (r === 0 && c === 0) return a;
          if (r === 0) return new Range(a.si, a.r1, a.c1 + c - 1, a.r2, a.c1 + c - 1);
          if (c === 0) return new Range(a.si, a.r1 + r - 1, a.c1, a.r1 + r - 1, a.c2);
          return new Range(a.si, a.r1 + r - 1, a.c1 + c - 1, a.r1 + r - 1, a.c1 + c - 1);
        }
        const arr = this.toArray(a);
        if (args.length <= 2) { if (arr[0].length === 1) c = 1; else if (arr.length === 1) { c = r; r = 1; } }
        const v = arr[(r || 1) - 1]?.[(c || 1) - 1];
        return v === undefined ? ERR.REF : v;
      }
      case 'MATCH': {
        const look = this.scalar(args[0], ctx);
        if (isErr(look)) return look;
        const type = args.length > 2 ? toNumber(this.scalar(args[2], ctx)) : 1;
        const vals = this.toArray(args[1]).flat();
        if (type === 0) {
          const re = typeof look === 'string' && /[*?~]/.test(look) ? wildcardRe(look) : null;
          for (let i = 0; i < vals.length; i++) {
            const v = vals[i];
            if (v === null || v === undefined) continue;
            if (re ? typeof v === 'string' && re.test(v) : typeRank(v) === typeRank(look) && compare(v, look) === 0) return i + 1;
          }
          return ERR.NA;
        }
        let best = -1;
        for (let i = 0; i < vals.length; i++) {
          const v = vals[i];
          if (v === null || v === undefined || typeRank(v) !== typeRank(look)) continue;
          const c = compare(v, look);
          if (type > 0 ? c <= 0 : c >= 0) best = i; else break;
        }
        return best < 0 ? ERR.NA : best + 1;
      }
      case 'VLOOKUP': case 'HLOOKUP': {
        const look = this.scalar(args[0], ctx);
        const tbl = this.toArray(args[1]);
        const idx = Math.trunc(toNumber(this.scalar(args[2], ctx)));
        const approx = args.length > 3 ? toBool(this.scalar(args[3], ctx)) : true;
        const keys = name === 'VLOOKUP' ? tbl.map((r) => r[0]) : tbl[0];
        let hit = -1;
        for (let i = 0; i < keys.length; i++) {
          const v = keys[i];
          if (v === null || typeRank(v) !== typeRank(look)) continue;
          const c = compare(v, look);
          if (c === 0) { hit = i; break; }
          if (approx && c < 0) hit = i;
          if (approx && c > 0) break;
        }
        if (hit < 0) return ERR.NA;
        const v = name === 'VLOOKUP' ? tbl[hit][idx - 1] : tbl[idx - 1]?.[hit];
        return v === undefined ? ERR.REF : v;
      }
      case 'LEFT': case 'RIGHT': {
        const s = toText(this.scalar(args[0], ctx));
        const k = args.length > 1 ? num(1) : 1;
        if (isErr(k)) return k;
        return name === 'LEFT' ? s.slice(0, k) : (k <= 0 ? '' : s.slice(-k));
      }
      case 'MID': { const s = toText(sc(0)); const st = num(1), k = num(2); if (isErr(st)) return st; if (isErr(k)) return k; return s.substr(st - 1, k); }
      case 'LEN': { const v = sc(0); return isErr(v) ? v : toText(v).length; }
      case 'TRIM': { const v = sc(0); return isErr(v) ? v : toText(v).trim().replace(/ +/g, ' '); }
      case 'UPPER': return toText(sc(0)).toUpperCase();
      case 'LOWER': return toText(sc(0)).toLowerCase();
      case 'CONCATENATE': case 'CONCAT': {
        let s = '';
        for (const a of args) for (const v of this.flat(a).vals) { if (isErr(v)) return v; s += toText(v); }
        return s;
      }
      case 'VALUE': return toNumber(sc(0));
      case 'TEXT': {
        const v = this.scalar(args[0], ctx);
        if (isErr(v)) return v;
        const f = toText(this.scalar(args[1], ctx));
        const x = typeof v === 'string' ? toNumber(v) : v;
        return formatValue(isErr(x) ? v : x ?? 0, f);
      }
      case 'DATE': {
        const y = num(0), m = num(1), d = num(2);
        for (const x of [y, m, d]) if (isErr(x)) return x;
        const yy = y < 1900 ? y + 1900 : y;
        return Date.UTC(yy, m - 1, d) / 86400000 + 25569;
      }
      case 'YEAR': case 'MONTH': case 'DAY': {
        const x = num(0); if (isErr(x)) return x;
        const d = serialToDate(x);
        return name === 'YEAR' ? d.getUTCFullYear() : name === 'MONTH' ? d.getUTCMonth() + 1 : d.getUTCDate();
      }
      case 'WEEKDAY': {
        const x = num(0); if (isErr(x)) return x;
        const t = args.length > 1 ? num(1) : 1;
        const d = serialToDate(Math.floor(x)).getUTCDay(); // 0=일
        if (t === 2) return d === 0 ? 7 : d;
        if (t === 3) return d === 0 ? 6 : d - 1;
        return d + 1;
      }
      case 'NETWORKDAYS': {
        const s = num(0), e = num(1);
        if (isErr(s)) return s;
        if (isErr(e)) return e;
        const hol = args.length > 2 ? this.flat(args[2]).vals : null;
        return networkdays(s, e, hol);
      }
      case 'EDATE': {
        const x = num(0), m = num(1); if (isErr(x)) return x; if (isErr(m)) return m;
        const d = serialToDate(x);
        return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + Math.trunc(m), d.getUTCDate()) / 86400000 + 25569;
      }
      case 'DAYS': { const e = num(0), s = num(1); if (isErr(e)) return e; if (isErr(s)) return s; return Math.floor(e) - Math.floor(s); }
      case 'NA': return ERR.NA;
    }
    return ERR.NAME;
  }
}
