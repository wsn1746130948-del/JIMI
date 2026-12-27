// Execute the host-owned SDK with isolated ports/timers: no WebView, network or account data.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/androidMain/kotlin/com/jimi/liquidglass/NativeFunctionSdk.kt'), 'utf8');
const sdk = source.match(/"""([\s\S]*?)"""/)[1].replaceAll('__NONCE__', JSON.stringify('test-nonce'));

function fixture() {
  const listeners = new Map(), timers = new Map(), messages = [];
  let timerId = 0;
  const window = {addEventListener(name, fn) { listeners.set(name, fn); }, dispatchEvent() {}};
  const port = {postMessage(message) { messages.push(JSON.parse(message)); }, start() {}, close() { this.closed = true; }};
  vm.runInNewContext(sdk, {window, TextEncoder, Event: class {constructor(type) {this.type = type;}},
    setTimeout(fn) {const id = ++timerId; timers.set(id, fn); return id;}, clearTimeout(id) {timers.delete(id);}});
  return {window, port, timers, messages, ready() {listeners.get('message')({data: 'jimi-port:test-nonce', ports: [port]});},
    close() {listeners.get('pagehide')();}};
}

(async () => {
  const f = fixture();
  const call = f.window.JIMI.request('account.get', {});
  assert.equal(f.messages.length, 0);
  f.ready();
  assert.equal(f.messages.length, 1);
  f.port.onmessage({data: JSON.stringify({id: f.messages[0].id, result: {nickname: '测试'}})});
  assert.equal((await call).nickname, '测试');
  assert.equal(f.timers.size, 0);
  await assert.rejects(f.window.JIMI.request('storage.set', {value: '你'.repeat(6000)}), {code: 'request_too_large'});
  await assert.rejects(f.window.JIMI.request('storage.set', []), {code: 'invalid_arguments'});
  const refused = f.window.JIMI.request('chat.messages.list', {});
  f.port.onmessage({data: JSON.stringify({id: f.messages[1].id, error: {code: 'permission_denied', message: '你拒绝了权限'}})});
  await assert.rejects(refused, {code: 'permission_denied'});
  const waiting = Array.from({length: 8}, () => f.window.JIMI.request('account.get', {}));
  const closedChecks = waiting.map(p => assert.rejects(p, {code: 'closed'}));
  await assert.rejects(f.window.JIMI.request('account.get', {}), {code: 'busy'});
  f.close();
  await Promise.all(closedChecks);
  assert.equal(f.timers.size, 0);
  assert.equal(f.port.closed, true);
  await assert.rejects(f.window.JIMI.request('account.get'), {code: 'closed'});
  const timeoutFixture = fixture();
  const stalled = timeoutFixture.window.JIMI.request('account.get');
  for (const expire of [...timeoutFixture.timers.values()]) expire();
  await assert.rejects(stalled, {code: 'timeout'});
  timeoutFixture.ready();
  assert.equal(timeoutFixture.messages.length, 0);
  console.log('Function SDK queue, permission error, byte limit, concurrency, timeout and close checks passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});
