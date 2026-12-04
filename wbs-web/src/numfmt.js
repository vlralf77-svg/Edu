// 엑셀 표시 형식(number format) 해석기 — 이 통합문서에 쓰이는 형식과 흔한 형식을 지원합니다.

export const BUILTIN_FORMATS = {
  0: 'General', 1: '0', 2: '0.00', 3: '#,##0', 4: '#,##0.00',
  9: '0%', 10: '0.00%', 11: '0.00E+00', 12: 'General', 13: 'General',
  14: 'yyyy-mm-dd', 15: 'd-mmm-yy', 16: 'd-mmm', 17: 'mmm-yy',
  18: 'h:mm AM/PM', 19: 'h:mm:ss AM/PM', 20: 'h:mm', 21: 'h:mm:ss',
  22: 'yyyy-mm-dd h:mm', 37: '#,##0 ;(#,##0)', 38: '#,##0 ;[Red](#,##0)',
  39: '#,##0.00;(#,##0.00)', 40: '#,##0.00;[Red](#,##0.00)',
  45: 'mm:ss', 46: '[h]:mm:ss', 47: 'mm:ss.0', 48: '##0.0E+0', 49: '@',
};

const DAY_MS = 86400000;
// 1900 날짜 체계: 25569 = 1970-01-01
export function serialToDate(serial) {
  return new Date(Math.round((serial - 25569) * DAY_MS));
}
export function dateToSerial(y, m, d) {
  return Date.UTC(y, m - 1, d) / DAY_MS + 25569;
}
export function todaySerial(now = new Date()) {
  return dateToSerial(now.getFullYear(), now.getMonth() + 1, now.getDate());
}

const cache = new Map();

function splitSections(fmt) {
  const out = [];
  let cur = '';
  let inQ = false, inB = false;
  for (let i = 0; i < fmt.length; i++) {
    const ch = fmt[i];
    if (ch === '\\' && !inQ) { cur += ch + (fmt[i + 1] ?? ''); i++; continue; }
    if (ch === '"') inQ = !inQ;
    else if (!inQ && ch === '[') inB = true;
    else if (!inQ && ch === ']') inB = false;
    if (ch === ';' && !inQ && !inB) { out.push(cur); cur = ''; continue; }
    cur += ch;
  }
  out.push(cur);
  return out;
}

// 섹션을 토큰 목록으로: {k:'lit',v} | {k:'num',...} | {k:'date',v} | {k:'text'} | {k:'pct'}
function compileSection(sec) {
  const toks = [];
  let isDate = false, hasNum = false, hasText = false, isGeneral = false;
  let i = 0;
  const lit = (v) => {
    const last = toks[toks.length - 1];
    if (last && last.k === 'lit') last.v += v; else toks.push({ k: 'lit', v });
  };
  const numPh = [];
  while (i < sec.length) {
    const ch = sec[i];
    const rest = sec.slice(i);
    if (ch === '"') {
      const j = sec.indexOf('"', i + 1);
      lit(sec.slice(i + 1, j < 0 ? sec.length : j));
      i = j < 0 ? sec.length : j + 1; continue;
    }
    if (ch === '\\') { lit(sec[i + 1] ?? ''); i += 2; continue; }
    if (ch === '_') { lit(' '); i += 2; continue; }
    if (ch === '*') { i += 2; continue; }
    if (ch === '[') {
      const j = sec.indexOf(']', i);
      const inner = sec.slice(i + 1, j);
      if (/^h+$|^m+$|^s+$/i.test(inner)) { toks.push({ k: 'date', v: '[' + inner.toLowerCase() + ']' }); isDate = true; }
      i = j < 0 ? sec.length : j + 1; continue;
    }
    if (/^general/i.test(rest)) { isGeneral = true; toks.push({ k: 'general' }); i += 7; continue; }
    if (/^(AM\/PM|A\/P|오전\/오후)/i.test(rest)) {
      const m = /^(AM\/PM|A\/P|오전\/오후)/i.exec(rest)[0];
      toks.push({ k: 'date', v: 'ampm' }); isDate = true; i += m.length; continue;
    }
    const dm = /^(y+|m+|d+|h+|s+|e+|g+)/i.exec(rest);
    if (dm && !/^e[+-]/i.test(rest)) {
      toks.push({ k: 'date', v: dm[0].toLowerCase() }); isDate = true; i += dm[0].length; continue;
    }
    if ('0#?.,'.includes(ch)) {
      // 숫자 자리표시 묶음
      let j = i;
      while (j < sec.length && '0#?.,'.includes(sec[j])) j++;
      let grp = sec.slice(i, j);
      const em = /^[eE][+-]0+/.exec(sec.slice(j));
      let exp = null;
      if (em) { exp = em[0].length - 2; j += em[0].length; }
      numPh.push({ grp, exp });
      toks.push({ k: 'num', grp, exp });
      hasNum = true; i = j; continue;
    }
    if (ch === '%') { toks.push({ k: 'pct' }); i++; continue; }
    if (ch === '@') { toks.push({ k: 'text' }); hasText = true; i++; continue; }
    lit(ch); i++;
  }
  // 숫자 스펙 합치기 (첫 자리표시 위치에 숫자 출력)
  let spec = null;
  if (hasNum && !isDate) {
    const all = numPh.map((p) => p.grp).join('');
    const dot = all.indexOf('.');
    const intPart = dot < 0 ? all : all.slice(0, dot);
    const fracPart = dot < 0 ? '' : all.slice(dot + 1).replace(/,/g, '');
    let scale = 0;
    const trailing = /,+$/.exec(intPart);
    let ip = intPart;
    if (trailing) { scale = trailing[0].length; ip = intPart.slice(0, -scale); }
    spec = {
      minInt: (ip.match(/0/g) || []).length,
      thousands: ip.includes(','),
      fracMin: (fracPart.match(/0/g) || []).length,
      fracMax: (fracPart.match(/[0#?]/g) || []).length,
      scale,
      exp: numPh.find((p) => p.exp != null)?.exp ?? null,
      pct: toks.filter((t) => t.k === 'pct').length,
    };
  }
  // 날짜에서 m 이 분(minute)인지 판정
  if (isDate) {
    const dts = toks.filter((t) => t.k === 'date');
    dts.forEach((t, idx) => {
      if (t.v[0] !== 'm' || t.v.length > 2) return;
      const prev = dts[idx - 1], next = dts[idx + 1];
      if ((prev && prev.v[0] === 'h') || (prev && prev.v.startsWith('[h')) || (next && next.v[0] === 's')) t.minute = true;
    });
  }
  return { toks, isDate, hasNum, hasText, isGeneral, spec };
}

function compile(fmt) {
  let c = cache.get(fmt);
  if (!c) {
    const secs = splitSections(fmt || 'General').map(compileSection);
    c = { secs, isDate: secs[0].isDate };
    cache.set(fmt, c);
  }
  return c;
}

export function isDateFormat(fmt) {
  return !!fmt && compile(fmt).isDate;
}

export function formatGeneral(v) {
  if (!isFinite(v)) return String(v);
  if (Number.isInteger(v) && Math.abs(v) < 1e11) return String(v);
  const a = Math.abs(v);
  if (a !== 0 && (a >= 1e11 || a < 1e-9)) {
    return v.toExponential(5).replace(/\.?0+e/, 'E').replace('E+', 'E+').toUpperCase();
  }
  // 엑셀 General: 최대 10자리 안팎
  const intDigits = Math.max(1, Math.floor(Math.log10(a || 1)) + 1);
  const dec = Math.max(0, 10 - intDigits);
  let s = v.toFixed(dec);
  if (s.includes('.')) s = s.replace(/0+$/, '').replace(/\.$/, '');
  return s === '-0' ? '0' : s;
}

function roundHalfAway(x, d) {
  const f = Math.pow(10, d);
  const y = Number((Math.abs(x) * f).toPrecision(15));
  return Math.sign(x) * Math.round(y) / f;
}

function fmtNumber(v, spec) {
  let x = v * Math.pow(100, spec.pct) / Math.pow(1000, spec.scale);
  if (spec.exp != null) {
    const s = Math.abs(x).toExponential(spec.fracMax);
    const [m, e] = s.split('e');
    const en = Number(e);
    return m + 'E' + (en < 0 ? '-' : '+') + String(Math.abs(en)).padStart(spec.exp, '0');
  }
  x = Math.abs(roundHalfAway(x, spec.fracMax));
  let [ip, fp = ''] = x.toFixed(spec.fracMax).split('.');
  if (ip === '0' && spec.minInt === 0) ip = '';
  ip = ip.padStart(spec.minInt, '0');
  if (spec.thousands) ip = ip.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  if (fp) {
    while (fp.length > spec.fracMin && fp.endsWith('0')) fp = fp.slice(0, -1);
  }
  return fp.length ? ip + '.' + fp : (spec.fracMax > 0 && spec.fracMin === 0 ? ip + '.' : ip);
}

const MON = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const DOW = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const DOW_KO = ['일', '월', '화', '수', '목', '금', '토'];

function fmtDate(v, sec) {
  const d = serialToDate(v);
  const Y = d.getUTCFullYear(), M = d.getUTCMonth(), D = d.getUTCDate();
  const h = d.getUTCHours(), mi = d.getUTCMinutes(), s = d.getUTCSeconds();
  const hasAmPm = sec.toks.some((t) => t.v === 'ampm');
  let out = '';
  for (const t of sec.toks) {
    if (t.k === 'lit') { out += t.v; continue; }
    if (t.k === 'num') { out += t.grp; continue; }
    if (t.k !== 'date') continue;
    const v2 = t.v;
    if (v2 === 'ampm') { out += h < 12 ? 'AM' : 'PM'; continue; }
    if (v2[0] === 'y') { out += v2.length <= 2 ? String(Y).slice(-2) : String(Y); continue; }
    if (v2[0] === 'e') { out += String(Y); continue; }
    if (v2[0] === 'g') continue;
    if (v2[0] === 'm') {
      if (t.minute) { out += v2.length === 2 ? String(mi).padStart(2, '0') : String(mi); continue; }
      if (v2.length === 1) out += String(M + 1);
      else if (v2.length === 2) out += String(M + 1).padStart(2, '0');
      else if (v2.length === 3) out += MON[M].slice(0, 3);
      else out += MON[M];
      continue;
    }
    if (v2[0] === 'd') {
      if (v2.length === 1) out += String(D);
      else if (v2.length === 2) out += String(D).padStart(2, '0');
      else if (v2.length === 3) out += DOW[d.getUTCDay()].slice(0, 3);
      else out += DOW[d.getUTCDay()];
      continue;
    }
    if (v2[0] === 'a') { out += DOW_KO[d.getUTCDay()]; continue; }
    if (v2[0] === 'h') { const hh = hasAmPm ? ((h % 12) || 12) : h; out += v2.length === 2 ? String(hh).padStart(2, '0') : String(hh); continue; }
    if (v2[0] === 's') { out += v2.length === 2 ? String(s).padStart(2, '0') : String(s); continue; }
    if (v2.startsWith('[h')) { out += String(Math.floor(v * 24)); continue; }
  }
  return out;
}

// 값 v 를 형식 fmt 로 표시 문자열로 변환
export function formatValue(v, fmt) {
  if (v === null || v === undefined) return '';
  if (typeof v === 'boolean') return v ? 'TRUE' : 'FALSE';
  if (typeof v === 'object' && v.code) return v.code; // 오류값
  const c = compile(fmt || 'General');
  if (typeof v === 'string') {
    const sec = c.secs[3] || (c.secs.length === 1 && c.secs[0].hasText ? c.secs[0] : null);
    if (!sec) return v;
    return sec.toks.map((t) => (t.k === 'lit' ? t.v : t.k === 'text' ? v : '')).join('');
  }
  if (typeof v !== 'number' || !isFinite(v)) return String(v);
  let sec = c.secs[0];
  let val = v;
  let neg = false;
  if (v < 0 && c.secs.length > 1 && c.secs[1].toks.length) { sec = c.secs[1]; val = -v; }
  else if (v === 0 && c.secs.length > 2) sec = c.secs[2];
  else if (v < 0) { neg = true; val = -v; }
  if (sec.isGeneral && !sec.hasNum) {
    let out = '';
    for (const t of sec.toks) out += t.k === 'lit' ? t.v : t.k === 'general' ? formatGeneral(val) : '';
    return (neg ? '-' : '') + out;
  }
  if (sec.isDate) return fmtDate(v, sec);
  if (!sec.hasNum) {
    return sec.toks.map((t) => (t.k === 'lit' ? t.v : t.k === 'pct' ? '%' : t.k === 'text' ? String(v) : '')).join('');
  }
  const numStr = fmtNumber(val, sec.spec);
  let out = '';
  let placed = false;
  for (const t of sec.toks) {
    if (t.k === 'lit') out += t.v;
    else if (t.k === 'pct') out += '%';
    else if (t.k === 'num') { if (!placed) { out += numStr; placed = true; } }
  }
  return (neg ? '-' : '') + out;
}
