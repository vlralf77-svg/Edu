// 단일 HTML 파일로 빌드: node build.mjs [--template 파일.xlsx] [--name 저장이름.xlsx] [--out 경로]
import fs from 'node:fs';
import path from 'node:path';
import { build } from 'esbuild';

const args = process.argv.slice(2);
const opt = (k) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : null; };
const dir = path.dirname(new URL(import.meta.url).pathname);
const out = opt('--out') || path.join(dir, 'index.html');
const res = await build({ entryPoints: [path.join(dir, 'src/main.js')], bundle: true, minify: true, format: 'iife', write: false, target: 'es2020', legalComments: 'inline' });
const js = res.outputFiles[0].text.replace(/<\/script/gi, '<\\/script');
const css = fs.readFileSync(path.join(dir, 'src/style.css'), 'utf8');
let tpl = 'null';
if (opt('--template')) {
  const data = fs.readFileSync(opt('--template')).toString('base64');
  tpl = JSON.stringify({ name: opt('--name') || path.basename(opt('--template')), data });
}
const html = fs.readFileSync(path.join(dir, 'src/index.html'), 'utf8')
  .replace('/*__CSS__*/', () => css)
  .replace('/*__TEMPLATE__*/null', () => tpl)
  .replace('/*__JS__*/', () => js);
fs.writeFileSync(out, html);
console.log('빌드 완료:', out, (html.length / 1024).toFixed(0) + ' KB');
