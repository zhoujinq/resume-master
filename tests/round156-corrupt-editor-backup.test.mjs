import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const KEY = 'resume-master-editor:2bf964c66a64388ff2c8';
const PREFIX = KEY + '.unreadable.';
const TRUNCATED = '{"schema":"resume-editor-state/v1","pages":[[{"id":"name","html":"用户改过的名字';

function startStaticServer() {
  const server = http.createServer((req, res) => {
    const file = req.url && req.url.startsWith('/runtime') ? null : path.join(ROOT, 'docs/editor.html');
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve({ server, baseUrl: 'http://127.0.0.1:' + server.address().port })));
}

async function launchBrowser() {
  const chrome = spawn('/usr/bin/google-chrome', ['--headless=new', '--no-sandbox', '--disable-gpu', '--remote-debugging-port=0', 'about:blank'], { stdio: ['ignore', 'pipe', 'pipe'] });
  const wsUrl = await new Promise((resolve, reject) => {
    let buf = '';
    chrome.stderr.on('data', chunk => {
      buf += chunk.toString();
      const match = buf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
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

async function snapshot(evalJs) {
  return JSON.parse(await evalJs(`(() => {
    const backups = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key && key.indexOf(${JSON.stringify(PREFIX)}) === 0) backups.push(localStorage.getItem(key));
    }
    return JSON.stringify({
      stored: localStorage.getItem(${JSON.stringify(KEY)}),
      backups,
      status: document.getElementById('status').textContent,
      download: Boolean(document.getElementById('unreadableBackupDownload') && !document.getElementById('unreadableBackupDownload').hidden)
    });
  })()`));
}

async function editOnce(evalJs) {
  await evalJs(`(() => {
    const el = document.querySelector('[contenteditable=true]');
    el.textContent = el.textContent + '改';
    el.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await delay(500);
}

test('覆盖无法读取的编辑数据前先备份原文', async t => {
  const { server, baseUrl } = await startStaticServer();
  const browser = await launchBrowser();
  t.after(() => { browser.close(); server.close(); });

  await browser.cdp('Page.navigate', { url: baseUrl });
  await delay(700);
  await browser.evalJs('localStorage.clear()');
  await browser.evalJs('localStorage.setItem(' + JSON.stringify(KEY) + ', ' + JSON.stringify(TRUNCATED) + ')');
  await browser.cdp('Page.reload');
  await delay(700);
  let snap = await snapshot(browser.evalJs);
  assert.equal(snap.stored, TRUNCATED);
  assert.equal(snap.backups.length, 0);
  assert.match(snap.status, /无法读取/);

  await editOnce(browser.evalJs);
  snap = await snapshot(browser.evalJs);
  assert.equal(snap.backups.length, 1);
  assert.equal(snap.backups[0], TRUNCATED);
  assert.notEqual(snap.stored, TRUNCATED);
  assert.match(snap.stored, /^\{/);
  JSON.parse(snap.stored);
  assert.equal(snap.download, true);

  await browser.evalJs('localStorage.clear()');
  await browser.cdp('Page.reload');
  await delay(700);
  await editOnce(browser.evalJs);
  snap = await snapshot(browser.evalJs);
  assert.equal(snap.backups.length, 0);
  JSON.parse(snap.stored);

  const valid = snap.stored;
  await browser.cdp('Page.reload');
  await delay(700);
  snap = await snapshot(browser.evalJs);
  assert.equal(snap.stored, valid);
  assert.equal(snap.backups.length, 0);
  assert.doesNotMatch(snap.status, /无法读取/);
});

test('备份失败时不覆盖无法读取的原文，重置同样停止', async t => {
  const { server, baseUrl } = await startStaticServer();
  const browser = await launchBrowser();
  t.after(() => { browser.close(); server.close(); });
  await browser.cdp('Page.navigate', { url: baseUrl });
  await delay(700);
  await browser.evalJs('localStorage.clear()');
  await browser.evalJs('localStorage.setItem(' + JSON.stringify(KEY) + ', ' + JSON.stringify(TRUNCATED) + ')');
  await browser.cdp('Page.reload');
  await delay(700);
  await browser.evalJs(`(() => {
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (String(key).indexOf(${JSON.stringify(PREFIX)}) === 0) throw new DOMException('quota', 'QuotaExceededError');
      return original.call(this, key, value);
    };
    window.confirm = () => true;
  })()`);
  await editOnce(browser.evalJs);
  let snap = await snapshot(browser.evalJs);
  assert.equal(snap.stored, TRUNCATED);
  assert.equal(snap.backups.length, 0);
  assert.match(snap.status, /停止覆盖/);

  await browser.evalJs(`document.getElementById('resetAll').click()`);
  await delay(500);
  snap = await snapshot(browser.evalJs);
  assert.equal(snap.stored, TRUNCATED);
  assert.equal(snap.backups.length, 0);
});

test('重置无法读取的编辑数据前先备份原文', async t => {
  const { server, baseUrl } = await startStaticServer();
  const browser = await launchBrowser();
  t.after(() => { browser.close(); server.close(); });
  await browser.cdp('Page.navigate', { url: baseUrl });
  await delay(700);
  await browser.evalJs('localStorage.clear()');
  await browser.evalJs('localStorage.setItem(' + JSON.stringify(KEY) + ', ' + JSON.stringify('[]') + ')');
  await browser.cdp('Page.reload');
  await delay(700);
  await browser.evalJs('window.confirm = () => true; document.getElementById("resetAll").click()');
  await delay(600);
  const snap = await snapshot(browser.evalJs);
  assert.equal(snap.backups.length, 1);
  assert.equal(snap.backups[0], '[]');
  assert.notEqual(snap.stored, '[]');
  JSON.parse(snap.stored);
});
