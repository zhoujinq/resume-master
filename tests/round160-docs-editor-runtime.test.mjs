import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import http from 'node:http';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const KEY = 'resume-master-editor:2bf964c66a64388ff2c8';

function embeddedRuntime(html) {
  const start = html.search(/\/\* resume-master v\d+\.\d+\.\d+ editor runtime/);
  assert.notEqual(start, -1, 'docs/editor.html 应内嵌编辑器运行时');
  const end = html.indexOf('</script>', start);
  return html.slice(start, end).replace(/\s+$/, '');
}

function loadDocsRuntime() {
  const html = fs.readFileSync(path.join(ROOT, 'docs/editor.html'), 'utf8');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'resume-docs-runtime-'));
  const file = path.join(dir, 'runtime.cjs');
  fs.writeFileSync(file, embeddedRuntime(html));
  return require(file);
}

test('在线微调样例 docs/editor.html 内嵌的运行时与 assets/editor-runtime.js 一致', () => {
  const html = fs.readFileSync(path.join(ROOT, 'docs/editor.html'), 'utf8');
  const source = fs.readFileSync(path.join(ROOT, 'assets/editor-runtime.js'), 'utf8').replace(/\s+$/, '');
  assert.equal(embeddedRuntime(html), source);
});

test('在线样例运行时保留被清空的段落，清空一段后已保存的编辑仍可恢复', () => {
  const editor = loadDocsRuntime();
  const html = fs.readFileSync(path.join(ROOT, 'docs/editor.html'), 'utf8');
  const k = html.indexOf('{"schema":"resume-editor-state/v1"');
  const initial = JSON.parse(html.slice(k, html.indexOf(';</script>', k)));
  const edited = JSON.parse(JSON.stringify(initial));
  const bullet = edited.pages[0].find(block => block.kind === 'bullet');
  bullet.html = '';
  const normalized = editor.normalizeState(edited);
  assert.equal(normalized.pages[0].length, initial.pages[0].length);
  assert.equal(normalized.pages[0].find(block => block.id === bullet.id).html, '');
});

test('在线样例运行时导出 DOCX 时剔除 XML 非法控制符', async () => {
  const editor = loadDocsRuntime();
  const JSZip = require(path.join(ROOT, 'assets/vendor/jszip.min.js'));
  assert.equal(editor.xmlEscape('a\u000bb'), 'ab');
  const state = {
    schema: 'resume-editor-state/v1',
    pages: [[{ id: 'name', kind: 'name', html: '林示例' }, { id: 'b1', kind: 'bullet', html: '粘贴\u000b文本' }]],
  };
  const result = await editor.buildDocx(state, JSZip, 'nodebuffer');
  const zip = await JSZip.loadAsync(result.data);
  const xml = await zip.file('word/document.xml').async('string');
  assert.equal(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(xml), false);
});

test('在线样例运行时转义残留的未闭合标签', () => {
  const editor = loadDocsRuntime();
  assert.equal(editor.sanitizeHtml('<img src=x onerror=alert(1)'), '&lt;img src=x onerror=alert(1)');
});

function startStaticServer() {
  const server = http.createServer((req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    fs.createReadStream(path.join(ROOT, 'docs/editor.html')).pipe(res);
  });
  return new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve({ server, baseUrl: 'http://127.0.0.1:' + server.address().port })));
}

async function launchBrowser() {
  const chrome = spawn('/usr/bin/google-chrome', ['--headless=new', '--no-sandbox', '--disable-gpu', '--remote-debugging-port=0', 'about:blank'], { stdio: ['ignore', 'pipe', 'pipe'] });
  const wsUrl = await new Promise((resolve, reject) => {
    chrome.stderr.on('data', chunk => {
      const match = chunk.toString().match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) resolve(match[1]);
    });
    chrome.on('exit', code => reject(new Error('Chrome exited ' + code)));
  });
  const targets = await (await fetch('http://127.0.0.1:' + new URL(wsUrl).port + '/json/list')).json();
  const ws = new WebSocket(targets.find(target => target.type === 'page').webSocketDebuggerUrl);
  await new Promise(resolve => ws.addEventListener('open', resolve, { once: true }));
  let msgId = 0;
  const pending = new Map();
  ws.addEventListener('message', event => {
    const data = JSON.parse(event.data);
    if (data.id && pending.has(data.id)) {
      const { resolve, reject } = pending.get(data.id);
      pending.delete(data.id);
      if (data.error) reject(new Error(JSON.stringify(data.error)));
      else resolve(data.result);
    }
  });
  const cdp = (method, params = {}) => {
    const id = ++msgId;
    ws.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
  };
  const evalJs = async expression => {
    const result = await cdp('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };
  await cdp('Page.enable');
  await cdp('Runtime.enable');
  return { cdp, evalJs, close() { ws.close(); chrome.kill(); } };
}

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const TARGET = 'b010-bullet';

async function openFresh(browser, baseUrl) {
  await browser.cdp('Page.navigate', { url: baseUrl });
  await delay(900);
  await browser.evalJs('localStorage.clear()');
  await browser.cdp('Page.reload');
  await delay(900);
}

async function clearBullet(evalJs) {
  await evalJs(`(() => {
    const el = document.querySelector('[data-id="${TARGET}"] .editable[contenteditable=true]');
    el.textContent = '';
    el.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await delay(600);
}

test('在线样例：清空一段落后刷新，清空结果和其它修改仍保留', async t => {
  const { server, baseUrl } = await startStaticServer();
  const browser = await launchBrowser();
  t.after(() => { browser.close(); server.close(); });
  await openFresh(browser, baseUrl);
  const before = await browser.evalJs("document.querySelectorAll('[data-block]').length");
  await clearBullet(browser.evalJs);
  await browser.cdp('Page.reload');
  await delay(900);
  const after = await browser.evalJs(`(() => {
    const backups = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key && key.indexOf(${JSON.stringify(KEY + '.unreadable.')}) === 0) backups.push(key);
    }
    const el = document.querySelector('[data-id="${TARGET}"] .editable[contenteditable=true]');
    return { blocks: document.querySelectorAll('[data-block]').length, text: el ? el.textContent : null, backups: backups.length, status: document.getElementById('status').textContent };
  })()`);
  assert.equal(after.blocks, before);
  assert.equal(after.text, '', '刷新后被清空的段落不应恢复成封板原文');
  assert.equal(after.backups, 0, '正常清空段落的保存不应被当成无法读取的数据备份');
});

test('在线样例：清空一段落后仍能导出 Word', async t => {
  const { server, baseUrl } = await startStaticServer();
  const browser = await launchBrowser();
  t.after(() => { browser.close(); server.close(); });
  await openFresh(browser, baseUrl);
  await browser.evalJs("window.__downloads = []; const orig = HTMLAnchorElement.prototype.click; HTMLAnchorElement.prototype.click = function () { if (this.download) window.__downloads.push(this.download); else orig.call(this); }; window.alert = () => {};");
  await clearBullet(browser.evalJs);
  await browser.evalJs("document.getElementById('exportDocx').click()");
  await delay(1800);
  const status = await browser.evalJs("document.getElementById('status').textContent");
  const downloads = await browser.evalJs('window.__downloads.length');
  assert.doesNotMatch(status, /导出失败/);
  assert.equal(downloads, 1, '清空段落后应生成 DOCX 下载');
});
