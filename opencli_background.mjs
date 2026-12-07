// Prepare the adapter's own window before a Windows dashboard read. A background
// window can still overlap the foreground app on Windows unless it is minimized.
import { randomUUID } from 'node:crypto';
import { pathToFileURL } from 'node:url';

const [, , cli, profile, port, knownWindow] = process.argv;
const entry = pathToFileURL(cli);
const { Page } = await import(new URL('./browser/page.js', entry));
const { sendCommand } = await import(new URL('./browser/daemon-client.js', entry));
const native = (chromeMethod, ...chromeArgs) =>
  sendCommand('chrome-call', { surface: 'browser', contextId: profile, chromeMethod, chromeArgs });
const anchor = `http://127.0.0.1:${port}/static/collector.html`;

async function ready(windowId) {
  const win = await native('windows.get', windowId, { populate: true });
  const anchors = win.tabs.filter(tab => (tab.pendingUrl || tab.url) === anchor);
  if (anchors.length !== 1) return false;
  if (win.state === 'minimized') return true;
  // Do not minimize any window containing a user's tab or an active operation.
  if (win.tabs.length !== 1) throw new Error('occupied');
  return (await native('windows.update', windowId, { state: 'minimized' })).state === 'minimized';
}

async function prepare() {
  if (knownWindow) {
    const tabs = await native('tabs.query', { url: anchor });
    if (tabs.some(tab => tab.windowId === Number(knownWindow)) && await ready(Number(knownWindow)))
      return Number(knownWindow);
  }
  // A fresh lease proves which window the extension will use for future reads.
  // Use a unique local URL so a similarly titled user window can never match.
  const id = randomUUID();
  const probe = anchor + '?probe=' + id;
  const page = new Page('tzfilm-window-' + id, undefined, profile, 'background', 'adapter', 'ephemeral');
  let windowId;
  try {
    await page.goto(probe);
    const hits = await native('tabs.query', { url: probe });
    if (hits.length !== 1 || hits[0].incognito) throw new Error('unidentified');
    windowId = hits[0].windowId;
    const tabs = await native('tabs.query', { windowId });
    if (tabs.some(tab => tab.id !== hits[0].id && (tab.pendingUrl || tab.url) !== anchor))
      throw new Error('occupied');
    if (!tabs.some(tab => (tab.pendingUrl || tab.url) === anchor))
      await native('tabs.create', { windowId, url: anchor, active: false });
  } finally {
    await page.closeWindow();
  }
  if (!await ready(windowId)) throw new Error('not minimized');
  return windowId;
}

try {
  console.log(await prepare());
} catch {
  process.exitCode = 1;
}
