import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { setImmediate as nextTurn } from 'node:timers/promises';
import vm from 'node:vm';

const script = await readFile(new URL('../static/analysis.js', import.meta.url), 'utf8');

test('an earlier detail failure cannot clear a newer report', async () => {
  const elements = new Map();
  function element(selector) {
    if (!elements.has(selector)) {
      elements.set(selector, {
        classList: { toggle() {} },
        setAttribute() {},
        addEventListener(type, listener) { this[type] = listener; },
      });
    }
    return elements.get(selector);
  }
  const reports = [1, 2].map(id => ({ id, title: '报告' + id, blocks: [], params: {} }));
  const first = Promise.withResolvers();
  const arrived = Promise.withResolvers();
  async function api(path) {
    if (path === '/api/an/reports?kind=radar&platform=douyin') return { reports };
    if (path === '/api/an/report?id=1') {
      arrived.resolve();
      return first.promise;
    }
    assert.equal(path, '/api/an/report?id=2');
    return reports[1];
  }
  vm.runInNewContext(script, {
    api, $: element, TAB: 'radar', TITLES: { radar: '赛道雷达' },
    document: { documentElement: { style: {} }, addEventListener() {} },
    window: { dispatchEvent() {} }, Event,
    store: { get: (_, fallback) => fallback }, platformViews: { xhsActive: () => false },
    REC: () => false, esc: String, fmtInt: String, fmtTime: String, emit() {}, emptyBox: () => '',
    setHTML: (el, html) => { el.innerHTML = html; },
  });
  function select(id) {
    const target = { closest: selector => selector === '[data-rid]' ? { dataset: { rid: id } } : null };
    return element('main').click({ target });
  }
  await select(1);
  await arrived.promise;
  await select(2);
  await nextTurn();
  assert.match(element('#rp-radar').innerHTML, /<h2>报告2<\/h2>/);
  first.reject(new Error('旧请求超时'));
  await nextTurn();
  assert.match(element('#rp-radar').innerHTML, /<h2>报告2<\/h2>/);
});
