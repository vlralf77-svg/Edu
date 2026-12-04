// xlsx(OOXML) 읽기: 시트 · 스타일 · 테마 · 병합 · 조건부서식 · 유효성 · 차트 · 메모
import { parseA1, parseRangeA1, shiftFormula, errFromCode, Engine } from './formula.js';
import { BUILTIN_FORMATS } from './numfmt.js';

const parseXml = (s) => new DOMParser().parseFromString(s, 'application/xml');
const kids = (el, name) => {
  const out = [];
  if (!el) return out;
  for (let n = el.firstChild; n; n = n.nextSibling) if (n.nodeType === 1 && (!name || n.localName === name)) out.push(n);
  return out;
};
const kid = (el, name) => kids(el, name)[0] || null;
const all = (el, name) => (el ? Array.from(el.getElementsByTagNameNS('*', name)) : []);
const attr = (el, name) => (el ? el.getAttribute(name) : null);
const textOf = (el) => (el ? el.textContent : '');
const num = (v, d = null) => (v == null || v === '' ? d : Number(v));
const bool = (v) => v === '1' || v === 'true';

function resolvePath(base, target) {
  if (target.startsWith('/')) return target.slice(1);
  const parts = base.split('/');
  parts.pop();
  for (const seg of target.split('/')) {
    if (seg === '..') parts.pop();
    else if (seg !== '.') parts.push(seg);
  }
  return parts.join('/');
}
async function readRels(zip, partPath) {
  const dir = partPath.split('/');
  const file = dir.pop();
  const relPath = (dir.length ? dir.join('/') + '/' : '') + '_rels/' + file + '.rels';
  const f = zip.file(relPath);
  const map = new Map();
  if (!f) return map;
  const doc = parseXml(await f.async('string'));
  for (const r of all(doc, 'Relationship')) {
    map.set(attr(r, 'Id'), {
      type: (attr(r, 'Type') || '').split('/').pop(),
      target: attr(r, 'TargetMode') === 'External' ? null : resolvePath(partPath, attr(r, 'Target')),
    });
  }
  return map;
}

// ---------------------------------------------------------------- 색상
const INDEXED = ['000000', 'FFFFFF', 'FF0000', '00FF00', '0000FF', 'FFFF00', 'FF00FF', '00FFFF', '000000', 'FFFFFF', 'FF0000', '00FF00', '0000FF', 'FFFF00', 'FF00FF', '00FFFF', '800000', '008000', '000080', '808000', '800080', '008080', 'C0C0C0', '808080', '9999FF', '993366', 'FFFFCC', 'CCFFFF', '660066', 'FF8080', '0066CC', 'CCCCFF', '000080', 'FF00FF', 'FFFF00', '00FFFF', '800080', '800000', '008080', '0000FF', '00CCFF', 'CCFFFF', 'CCFFCC', 'FFFF99', '99CCFF', 'FF99CC', 'CC99FF', 'FFCC99', '3366FF', '33CCCC', '99CC00', 'FFCC00', 'FF9900', 'FF6600', '666699', '969696', '003366', '339966', '003300', '333300', '993300', '993366', '333399', '333333'];

function applyTint(hex, tint) {
  if (!tint) return hex;
  let r = parseInt(hex.slice(0, 2), 16) / 255, g = parseInt(hex.slice(2, 4), 16) / 255, b = parseInt(hex.slice(4, 6), 16) / 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  let h = 0, s = 0, l = (max + min) / 2;
  if (max !== min) {
    const d = max - min;
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
    h /= 6;
  }
  l = tint < 0 ? l * (1 + tint) : l * (1 - tint) + tint;
  const hue = (p, q, t) => { if (t < 0) t += 1; if (t > 1) t -= 1; if (t < 1 / 6) return p + (q - p) * 6 * t; if (t < 1 / 2) return q; if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6; return p; };
  if (s === 0) r = g = b = l;
  else {
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s, p = 2 * l - q;
    r = hue(p, q, h + 1 / 3); g = hue(p, q, h); b = hue(p, q, h - 1 / 3);
  }
  return [r, g, b].map((x) => Math.round(x * 255).toString(16).padStart(2, '0')).join('').toUpperCase();
}

function makeColorResolver(theme) {
  return (el) => {
    if (!el) return null;
    const tint = num(attr(el, 'tint'), 0);
    let hex = null;
    const rgb = attr(el, 'rgb');
    if (rgb) hex = rgb.length === 8 ? rgb.slice(2) : rgb;
    else if (attr(el, 'theme') != null) {
      const i = Number(attr(el, 'theme'));
      const map = [1, 0, 3, 2];
      hex = theme[i < 4 ? map[i] : i] || null;
    } else if (attr(el, 'indexed') != null) {
      const i = Number(attr(el, 'indexed'));
      if (i === 64 || i === 65) return null;
      hex = INDEXED[i] || null;
    } else return null;
    return hex ? '#' + applyTint(hex.toUpperCase(), tint) : null;
  };
}

function parseTheme(xml) {
  const doc = parseXml(xml);
  const scheme = all(doc, 'clrScheme')[0];
  if (!scheme) return [];
  return kids(scheme).map((c) => {
    const s = kid(c, 'srgbClr');
    if (s) return attr(s, 'val');
    const sys = kid(c, 'sysClr');
    return sys ? attr(sys, 'lastClr') || (attr(sys, 'val') === 'window' ? 'FFFFFF' : '000000') : null;
  });
}

// ---------------------------------------------------------------- 스타일
function parseFont(el, color) {
  if (!el) return null;
  const v = (n) => attr(kid(el, n), 'val');
  return {
    b: !!kid(el, 'b') && v('b') !== '0' && v('b') !== 'false',
    i: !!kid(el, 'i') && v('i') !== '0' && v('i') !== 'false',
    u: !!kid(el, 'u') && v('u') !== 'none',
    strike: !!kid(el, 'strike') && v('strike') !== '0',
    sz: num(v('sz')),
    name: v('name'),
    color: color(kid(el, 'color')),
  };
}
function parseFill(el, color, isDxf) {
  if (!el) return null;
  const pf = kid(el, 'patternFill');
  if (pf) {
    const type = attr(pf, 'patternType') || (isDxf ? 'solid' : 'none');
    if (type === 'none') return null;
    const fg = color(kid(pf, 'fgColor')), bg = color(kid(pf, 'bgColor'));
    return { color: isDxf ? bg || fg : type === 'solid' ? fg : fg || bg };
  }
  const gf = kid(el, 'gradientFill');
  if (gf) {
    const stops = kids(gf, 'stop').map((s) => color(kid(s, 'color'))).filter(Boolean);
    return stops.length ? { color: stops[0], gradient: stops } : null;
  }
  return null;
}
function parseBorder(el, color) {
  if (!el) return null;
  const side = (n) => {
    const s = kid(el, n);
    const st = attr(s, 'style');
    return st && st !== 'none' ? { style: st, color: color(kid(s, 'color')) || '#000000' } : null;
  };
  const b = { l: side('left') || side('start'), r: side('right') || side('end'), t: side('top'), b: side('bottom') };
  return b.l || b.r || b.t || b.b ? b : null;
}

function parseStyles(xml, theme) {
  const doc = parseXml(xml);
  const color = makeColorResolver(theme);
  const numFmts = { ...BUILTIN_FORMATS };
  for (const n of all(doc, 'numFmt')) numFmts[attr(n, 'numFmtId')] = attr(n, 'formatCode');
  const fonts = kids(kid(doc.documentElement, 'fonts'), 'font').map((f) => parseFont(f, color));
  const fills = kids(kid(doc.documentElement, 'fills'), 'fill').map((f) => parseFill(f, color));
  const borders = kids(kid(doc.documentElement, 'borders'), 'border').map((b) => parseBorder(b, color));
  const xfs = kids(kid(doc.documentElement, 'cellXfs'), 'xf').map((x) => {
    const al = kid(x, 'alignment');
    return {
      numFmt: numFmts[attr(x, 'numFmtId') || '0'] ?? 'General',
      font: fonts[num(attr(x, 'fontId'), 0)] || fonts[0],
      fill: fills[num(attr(x, 'fillId'), 0)] || null,
      border: borders[num(attr(x, 'borderId'), 0)] || null,
      h: attr(al, 'horizontal'),
      v: attr(al, 'vertical'),
      wrap: bool(attr(al, 'wrapText')),
      indent: num(attr(al, 'indent'), 0),
      rot: num(attr(al, 'textRotation'), 0),
    };
  });
  const dxfs = kids(kid(doc.documentElement, 'dxfs'), 'dxf').map((d) => {
    const nf = kid(d, 'numFmt');
    return {
      font: parseFont(kid(d, 'font'), color),
      fill: parseFill(kid(d, 'fill'), color, true),
      border: parseBorder(kid(d, 'border'), color),
      numFmt: nf ? attr(nf, 'formatCode') : null,
    };
  });
  return { xfs, dxfs, fonts, color };
}

function parseSharedStrings(xml) {
  const doc = parseXml(xml);
  return kids(doc.documentElement, 'si').map((si) => all(si, 't').filter((t) => t.parentNode.localName !== 'rPh').map(textOf).join(''));
}

const parseSqref = (s) => (s || '').split(/\s+/).filter(Boolean).map(parseRangeA1).filter(Boolean);

// ---------------------------------------------------------------- 차트
function parseChart(xml) {
  const doc = parseXml(xml);
  const plot = all(doc, 'plotArea')[0];
  if (!plot) return null;
  const chartEl = kids(plot).find((k) => /Chart$/.test(k.localName));
  if (!chartEl) return null;
  const richText = (el) => all(el, 't').map(textOf).join('');
  const titleEl = kid(all(doc, 'chart')[0], 'title');
  const autoDel = attr(kid(all(doc, 'chart')[0], 'autoTitleDeleted'), 'val') === '1';
  const ref = (el) => {
    const f = all(el, 'f')[0];
    const cache = all(el, 'pt').map((p) => textOf(kid(p, 'v')));
    return { f: f ? textOf(f) : null, cache };
  };
  const chartDl = kid(chartEl, 'dLbls');
  const series = kids(chartEl, 'ser').map((s) => {
    const sp = kid(s, 'spPr');
    const clr = sp ? all(kid(sp, 'solidFill'), 'srgbClr')[0] : null;
    const dl = kid(s, 'dLbls') || chartDl;
    const tx = kid(s, 'tx');
    return {
      name: tx ? (all(tx, 'f')[0] ? { f: textOf(all(tx, 'f')[0]), cache: textOf(all(tx, 'v')[0]) } : { f: null, cache: textOf(all(tx, 'v')[0]) || richText(tx) }) : null,
      cat: kid(s, 'cat') ? ref(kid(s, 'cat')) : null,
      val: kid(s, 'val') ? ref(kid(s, 'val')) : null,
      color: clr ? '#' + attr(clr, 'val') : null,
      showVal: dl ? attr(kid(dl, 'showVal'), 'val') === '1' : false,
      dlColor: dl ? (all(kid(dl, 'txPr'), 'srgbClr')[0] ? '#' + attr(all(kid(dl, 'txPr'), 'srgbClr')[0], 'val') : null) : null,
      dlFmt: dl && kid(dl, 'numFmt') ? attr(kid(dl, 'numFmt'), 'formatCode') : null,
    };
  });
  const catAx = kid(plot, 'catAx');
  const valAx = kid(plot, 'valAx');
  const sc = kid(valAx, 'scaling');
  const vfmt = kid(valAx, 'numFmt');
  return {
    type: chartEl.localName,
    barDir: attr(kid(chartEl, 'barDir'), 'val') || 'col',
    grouping: attr(kid(chartEl, 'grouping'), 'val') || 'clustered',
    gapWidth: num(attr(kid(chartEl, 'gapWidth'), 'val'), 150),
    title: titleEl && !autoDel ? richText(titleEl) : null,
    legend: !!kid(all(doc, 'chart')[0], 'legend'),
    legendPos: attr(kid(kid(all(doc, 'chart')[0], 'legend'), 'legendPos'), 'val') || 'r',
    series,
    catReverse: attr(kid(kid(catAx, 'scaling'), 'orientation'), 'val') === 'maxMin',
    valMin: num(attr(kid(sc, 'min'), 'val')),
    valMax: num(attr(kid(sc, 'max'), 'val')),
    valFmt: vfmt && attr(vfmt, 'sourceLinked') !== '1' ? attr(vfmt, 'formatCode') : null,
    valTitle: kid(valAx, 'title') ? richText(kid(valAx, 'title')) : null,
    catTitle: kid(catAx, 'title') ? richText(kid(catAx, 'title')) : null,
  };
}

async function parseDrawing(zip, path) {
  const doc = parseXml(await zip.file(path).async('string'));
  const rels = await readRels(zip, path);
  const charts = [];
  const anchors = kids(doc.documentElement).filter((a) => /Anchor$/.test(a.localName));
  for (const a of anchors) {
    const cref = all(a, 'chart')[0];
    if (!cref) continue;
    const rid = cref.getAttributeNS('http://schemas.openxmlformats.org/officeDocument/2006/relationships', 'id') || attr(cref, 'r:id');
    const rel = rels.get(rid);
    if (!rel || !zip.file(rel.target)) continue;
    const pos = (el) => el && { col: num(textOf(kid(el, 'col'))), colOff: num(textOf(kid(el, 'colOff'))), row: num(textOf(kid(el, 'row'))), rowOff: num(textOf(kid(el, 'rowOff'))) };
    const ext = kid(a, 'ext');
    const chart = parseChart(await zip.file(rel.target).async('string'));
    if (!chart) continue;
    charts.push({
      from: pos(kid(a, 'from')),
      to: pos(kid(a, 'to')),
      cx: ext ? num(attr(ext, 'cx')) : null,
      cy: ext ? num(attr(ext, 'cy')) : null,
      abs: a.localName === 'absoluteAnchor' ? { x: num(attr(kid(a, 'pos'), 'x')), y: num(attr(kid(a, 'pos'), 'y')) } : null,
      chart,
    });
  }
  return charts;
}

// ---------------------------------------------------------------- 시트
async function parseSheet(zip, path, name, sst) {
  const xml = await zip.file(path).async('string');
  const doc = parseXml(xml);
  const root = doc.documentElement;
  const sheet = {
    name, path, cells: new Map(), rows: new Map(), cols: [], merges: [], cfs: [], dvs: [], charts: [], comments: new Map(),
    maxRow: 0, maxCol: 0, defaultColWidth: null, defaultRowHeight: 15, showGridLines: true, freeze: { rows: 0, cols: 0 },
    autoFilter: null, summaryBelow: true, tabColor: null,
  };
  const sheetPr = kid(root, 'sheetPr');
  const op = kid(sheetPr, 'outlinePr');
  if (op && attr(op, 'summaryBelow') === '0') sheet.summaryBelow = false;
  const sv = kid(kid(root, 'sheetViews'), 'sheetView');
  if (sv) {
    if (attr(sv, 'showGridLines') === '0') sheet.showGridLines = false;
    const pane = kid(sv, 'pane');
    if (pane && (attr(pane, 'state') === 'frozen' || attr(pane, 'state') === 'frozenSplit')) {
      sheet.freeze = { rows: num(attr(pane, 'ySplit'), 0), cols: num(attr(pane, 'xSplit'), 0) };
    }
  }
  const fp = kid(root, 'sheetFormatPr');
  if (fp) {
    sheet.defaultColWidth = num(attr(fp, 'defaultColWidth'));
    if (sheet.defaultColWidth == null && attr(fp, 'baseColWidth')) sheet.defaultColWidth = num(attr(fp, 'baseColWidth')) + 0.71;
    sheet.defaultRowHeight = num(attr(fp, 'defaultRowHeight'), 15);
  }
  for (const c of kids(kid(root, 'cols'), 'col')) {
    sheet.cols.push({ min: num(attr(c, 'min')), max: num(attr(c, 'max')), width: num(attr(c, 'width')), hidden: bool(attr(c, 'hidden')), style: num(attr(c, 'style')) });
  }
  const shared = new Map();
  let rIdx = 0;
  for (const row of kids(kid(root, 'sheetData'), 'row')) {
    const r = num(attr(row, 'r')) ?? rIdx + 1;
    rIdx = r;
    sheet.rows.set(r, { ht: num(attr(row, 'ht')), hidden: bool(attr(row, 'hidden')), level: num(attr(row, 'outlineLevel'), 0), s: attr(row, 'customFormat') === '1' ? num(attr(row, 's')) : null });
    let cIdx = 0;
    for (const c of kids(row, 'c')) {
      const ref = attr(c, 'r');
      const p = ref ? parseA1(ref) : { r, c: cIdx + 1 };
      cIdx = p.c;
      const t = attr(c, 't') || 'n';
      const vEl = kid(c, 'v');
      const fEl = kid(c, 'f');
      let v = null;
      if (t === 's') v = vEl ? sst[Number(textOf(vEl))] ?? '' : null;
      else if (t === 'str') v = vEl ? textOf(vEl) : '';
      else if (t === 'inlineStr') v = all(kid(c, 'is'), 't').map(textOf).join('');
      else if (t === 'b') v = vEl ? textOf(vEl) === '1' : null;
      else if (t === 'e') v = vEl ? errFromCode(textOf(vEl)) : null;
      else if (t === 'd') { const d = new Date(textOf(vEl)); v = isNaN(d) ? null : d.getTime() / 86400000 + 25569; }
      else v = vEl && textOf(vEl) !== '' ? Number(textOf(vEl)) : null;
      let f = null;
      if (fEl) {
        const ft = attr(fEl, 't');
        const txt = textOf(fEl);
        if (ft === 'shared') {
          const si = attr(fEl, 'si');
          if (txt) { shared.set(si, { f: txt, r: p.r, c: p.c }); f = txt; }
          else { const m = shared.get(si); f = m ? shiftFormula(m.f, p.r - m.r, p.c - m.c) : null; }
        } else if (txt) f = txt;
      }
      const s = num(attr(c, 's'), 0);
      if (v === null && f === null && !s) continue;
      sheet.cells.set(Engine.key(p.r, p.c), { r: p.r, c: p.c, s, t, v: f != null ? null : v, cached: f != null ? v : undefined, f });
      if (v !== null || f !== null) { sheet.maxRow = Math.max(sheet.maxRow, p.r); sheet.maxCol = Math.max(sheet.maxCol, p.c); }
    }
  }
  sheet.styledMaxRow = Math.max(sheet.maxRow, ...[...sheet.cells.values()].map((c) => c.r));
  for (const m of all(kid(root, 'mergeCells'), 'mergeCell')) {
    const rg = parseRangeA1(attr(m, 'ref'));
    if (rg) sheet.merges.push(rg);
  }
  for (const cf of kids(root, 'conditionalFormatting')) {
    const ranges = parseSqref(attr(cf, 'sqref'));
    const rules = kids(cf, 'cfRule').map((r) => {
      const db = kid(r, 'dataBar');
      return {
        type: attr(r, 'type'), op: attr(r, 'operator'), dxf: num(attr(r, 'dxfId')), priority: num(attr(r, 'priority'), 0),
        stop: bool(attr(r, 'stopIfTrue')), formulas: kids(r, 'formula').map(textOf), text: attr(r, 'text'),
        dataBar: db ? { cfvo: kids(db, 'cfvo').map((v) => ({ type: attr(v, 'type'), val: attr(v, 'val') })), color: attr(kid(db, 'color'), 'rgb') } : null,
      };
    });
    sheet.cfs.push({ ranges, rules, base: ranges[0] });
  }
  for (const dv of all(kid(root, 'dataValidations'), 'dataValidation')) {
    sheet.dvs.push({
      ranges: parseSqref(attr(dv, 'sqref')), type: attr(dv, 'type'), op: attr(dv, 'operator') || 'between',
      f1: textOf(kid(dv, 'formula1')), f2: textOf(kid(dv, 'formula2')), allowBlank: bool(attr(dv, 'allowBlank')),
      prompt: attr(dv, 'prompt'), promptTitle: attr(dv, 'promptTitle'), error: attr(dv, 'error'), showError: attr(dv, 'showErrorMessage') !== '0',
    });
  }
  const af = kid(root, 'autoFilter');
  if (af) sheet.autoFilter = parseRangeA1(attr(af, 'ref'));
  // 관계: 드로잉(차트), 메모
  const rels = await readRels(zip, path);
  const dr = kid(root, 'drawing');
  if (dr) {
    const rid = dr.getAttributeNS('http://schemas.openxmlformats.org/officeDocument/2006/relationships', 'id') || attr(dr, 'r:id');
    const rel = rels.get(rid);
    if (rel && zip.file(rel.target)) sheet.charts = await parseDrawing(zip, rel.target);
  }
  for (const rel of rels.values()) {
    if (rel.type === 'comments' && rel.target && zip.file(rel.target)) {
      const cdoc = parseXml(await zip.file(rel.target).async('string'));
      for (const cm of all(cdoc, 'comment')) {
        const p = parseA1(attr(cm, 'ref'));
        if (p) sheet.comments.set(Engine.key(p.r, p.c), all(kid(cm, 'text'), 't').map(textOf).join('').replace(/^=+\s*\n?ID#\S+\s*\n?/, '').trim());
      }
    }
  }
  return sheet;
}

export async function loadWorkbook(JSZip, data) {
  const zip = await JSZip.loadAsync(data);
  const wbPath = 'xl/workbook.xml';
  const wbFile = zip.file(wbPath);
  if (!wbFile) throw new Error('엑셀(xlsx) 통합문서가 아닙니다.');
  const wbDoc = parseXml(await wbFile.async('string'));
  const rels = await readRels(zip, wbPath);
  let theme = [];
  let stylesXml = null, sst = [];
  for (const rel of rels.values()) {
    if (!rel.target || !zip.file(rel.target)) continue;
    if (rel.type === 'theme') theme = parseTheme(await zip.file(rel.target).async('string'));
    if (rel.type === 'styles') stylesXml = await zip.file(rel.target).async('string');
    if (rel.type === 'sharedStrings') sst = parseSharedStrings(await zip.file(rel.target).async('string'));
  }
  const styles = stylesXml ? parseStyles(stylesXml, theme) : { xfs: [{ numFmt: 'General', font: { sz: 11 } }], dxfs: [], color: () => null };
  const sheets = [];
  const wbView = kid(kid(wbDoc.documentElement, 'bookViews'), 'workbookView');
  const activeTab = num(attr(wbView, 'activeTab'), 0);
  for (const s of all(wbDoc, 'sheet')) {
    const rid = s.getAttributeNS('http://schemas.openxmlformats.org/officeDocument/2006/relationships', 'id') || attr(s, 'r:id');
    const rel = rels.get(rid);
    if (!rel || rel.type !== 'worksheet' || !zip.file(rel.target)) continue;
    const sh = await parseSheet(zip, rel.target, attr(s, 'name'), sst);
    sh.state = attr(s, 'state') || 'visible';
    sheets.push(sh);
  }
  const date1904 = attr(kid(wbDoc.documentElement, 'workbookPr'), 'date1904');
  return { sheets, styles, activeTab, date1904: bool(date1904) };
}
