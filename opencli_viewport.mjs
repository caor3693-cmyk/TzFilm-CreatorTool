// Edge gives a tab opened in a minimized window a 0 × 0 viewport. Restore
// layout on this temporary tab so scroll-based lists can load their next page.
export async function ensureCollectorViewport(page) {
  if (process.env.OPENCLI_WINDOW !== 'background' || process.platform !== 'win32') return;
  await page.cdp('Emulation.setDeviceMetricsOverride', {
    width: 1280, height: 900, deviceScaleFactor: 1, mobile: false,
  });
}
