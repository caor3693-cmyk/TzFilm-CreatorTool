import { randomUUID } from 'node:crypto';
import { open } from 'node:fs/promises';
import { basename, extname } from 'node:path';
import { pathToFileURL } from 'node:url';

const mediaTypes = {
  '.mp4': 'video/mp4',
  '.mov': 'video/quicktime',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.png': 'image/png',
};

// Send the bytes explicitly selected in the workbench to the same webpage file
// input. Like OpenCLI's Xiaohongshu adapter, this does not ask the page or the
// extension for filesystem access when Chromium denies the debugger upload.
async function sendSelectedFile(page, path, selector) {
  const type = mediaTypes[extname(path).toLowerCase()];
  if (!type) throw new Error('Unsupported Douyin draft media format');
  const id = JSON.stringify(randomUUID());
  const origin = 'https://creator.douyin.com';
  const safeSelector = JSON.stringify(selector || 'input[type="file"]');
  const file = await open(path, 'r');
  try {
    const ready = await page.evaluate(`() => {
      if (location.origin !== '${origin}') return false;
      const input = document.querySelector(${safeSelector});
      if (!(input instanceof HTMLInputElement) || input.type !== 'file') return false;
      (globalThis.__tzfilmDraftUploads ??= new Map()).set(${id}, { input, chunks: [] });
      return true;
    }`);
    if (!ready) throw new Error('Douyin draft file input is no longer available');
    const buffer = Buffer.alloc(384 * 1024);
    for (;;) {
      const { bytesRead } = await file.read(buffer);
      if (!bytesRead) break;
      const base64 = JSON.stringify(buffer.subarray(0, bytesRead).toString('base64'));
      const retained = await page.evaluate(`() => {
        if (location.origin !== '${origin}') return false;
        const upload = globalThis.__tzfilmDraftUploads?.get(${id});
        if (!upload?.input.isConnected) return false;
        upload.chunks.push(Uint8Array.from(atob(${base64}), value => value.charCodeAt(0)));
        return true;
      }`);
      if (!retained) throw new Error('Douyin draft upload page changed during transfer');
    }
    const attached = await page.evaluate(`() => {
      if (location.origin !== '${origin}') return false;
      const upload = globalThis.__tzfilmDraftUploads?.get(${id});
      if (!upload?.input.isConnected || !upload.chunks.length) return false;
      const transfer = new DataTransfer();
      transfer.items.add(new File(upload.chunks, ${JSON.stringify(basename(path))}, { type: ${JSON.stringify(type)} }));
      upload.input.files = transfer.files;
      upload.input.dispatchEvent(new Event('input', { bubbles: true }));
      upload.input.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    }`);
    if (!attached) throw new Error('Douyin draft editor did not accept the selected media');
  } finally {
    await file.close();
    await page.evaluate(`() => {
      if (location.origin === '${origin}') globalThis.__tzfilmDraftUploads?.delete(${id});
    }`).catch(() => {});
  }
}

const cliEntry = process.argv[1];
if (cliEntry && extname(cliEntry).toLowerCase() === '.js') {
  const { Page } = await import(new URL('./browser/page.js', pathToFileURL(cliEntry)).href);
  const original = Page.prototype.setFileInput;
  Page.prototype.setFileInput = async function (files, selector) {
    try {
      await original.call(this, files, selector);
    } catch (error) {
      if (files.length !== 1 || !/Not allowed|fileChooserOpened not received|set-file-input.*not supported/i.test(String(error))) {
        throw error;
      }
      await sendSelectedFile(this, files[0], selector);
    }
  };
}
