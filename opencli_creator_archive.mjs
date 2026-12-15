import { pathToFileURL } from 'node:url';
import { ensureCollectorViewport } from './opencli_viewport.mjs';

const entry = pathToFileURL(process.argv[1]);
const { cli, Strategy } = await import(new URL('./registry.js', entry));
const { CommandExecutionError } = await import(new URL('./errors.js', entry));
const { browserFetch } = await import(new URL('../../clis/douyin/_shared/browser-fetch.js', entry));

cli({
  site: 'tzfilm-douyin', name: 'archive', access: 'read', domain: 'creator.douyin.com',
  strategy: Strategy.COOKIE, args: [], columns: ['items', 'pages', 'owner'],
  func: async (page) => {
    const info = await browserFetch(page, 'GET', 'https://creator.douyin.com/web/api/media/user/info/?aid=1128');
    const user = info.user_info ?? info.user;
    const owner = String(user?.sec_uid || user?.uid_str || user?.user_id || user?.uid || '');
    if (!owner) throw new CommandExecutionError('未能核对抖音账号，保留上次目录。');
    const rows = new Map(), seen = new Set();
    let cursor;
    for (let pages = 1; pages <= 250; pages++) {
      const query = new URLSearchParams({ page_size: '50', status: '0' });
      if (cursor != null) query.set('max_cursor', cursor);
      const response = await browserFetch(page, 'GET', 'https://creator.douyin.com/janus/douyin/creator/pc/work_list?' + query);
      const data = response.data ?? response, batch = data.work_list ?? data.aweme_list;
      if (!Array.isArray(batch) || data.has_more == null) throw new CommandExecutionError('作品分页缺少列表或末页标记。');
      for (const work of batch) {
        const id = String(work.aweme_id ?? ''), state = work.status, stats = work.statistics ?? {};
        if (!/^\d{16,20}$/.test(id)) throw new CommandExecutionError('作品缺少可核对的编号。');
        const status = state?.is_delete ? 'deleted' : state?.is_prohibited ? 'prohibited' : state?.in_reviewing ? 'reviewing'
          : state?.is_private ? 'private' : work.public_time > Date.now() / 1000 ? 'scheduled'
          : typeof state === 'number' ? state : 'published';
        rows.set(id, { aweme_id: id, title: work.desc || '', status, duration: work.duration ?? null,
          created_at: work.create_time || null, published_at: work.public_time || work.create_time || null, play_count: stats.play_count ?? null,
          digg_count: stats.digg_count ?? null, comment_count: stats.comment_count ?? null,
          collect_count: stats.collect_count ?? null, share_count: stats.share_count ?? null });
      }
      if (data.has_more === false || Number(data.has_more) === 0) return [{ items: [...rows.values()], pages, owner }];
      cursor = data.max_cursor;
      if (cursor == null || seen.has(String(cursor)) || !batch.length) break;
      seen.add(String(cursor));
    }
    throw new CommandExecutionError('作品分页中断，未覆盖末页。');
  },
});

async function readNoteManager() {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const rows = new Map();
  let idle = 0;
  for (let step = 0; step < 600; step++) {
    const tab = document.querySelector('.tab-item--active')?.innerText.match(/全部\s*(\d+)/);
    const cards = [...document.querySelectorAll('.note-card')];
    for (const card of cards) {
      const id = JSON.parse(card.getAttribute('data-impression') || '{}')?.noteTarget?.value?.noteId;
      if (!/^[0-9a-f]{24}$/.test(id ?? '')) throw new Error('笔记缺少可核对的编号。');
      const title = card.querySelector('.note-card__title')?.innerText;
      const date = card.querySelector('.note-card__time')?.innerText;
      const counts = [...card.querySelectorAll('.note-card__stat')].map((el) => el.innerText.trim());
      const duration = card.firstElementChild?.innerText.trim();
      rows.set(id, { id, title, date, scheduled: card.innerText.includes('定时发布'), duration: /^\d+:\d{2}(?::\d{2})?$/.test(duration) ? duration : null,
        views: counts[0], comments: counts[1], likes: counts[2], collects: counts[3], shares: counts[4],
        url: 'https://creator.xiaohongshu.com/statistics/note-detail?noteId=' + id });
    }
    if (tab && rows.size === Number(tab[1])) return { items: [...rows.values()], total: Number(tab[1]) };
    const container = cards.at(-1)?.parentElement;
    const count = rows.size;
    if (container) {
      const marker = [...container.querySelectorAll('.bottom-loading')].find((el) => el.offsetHeight);
      if (idle > 1 && idle % 3 === 0) {
        container.scrollTop = Math.max(0, container.scrollHeight - 2 * container.clientHeight);
        await wait(180);
      }
      if (marker) marker.scrollIntoView({ block: 'end' });
      container.scrollTop = container.scrollHeight;
    }
    await wait(450);
    if (container && container.querySelectorAll('.note-card').length > count) idle = 0;
    else if (++idle > 20) break;
  }
  throw new Error('未读全笔记管理列表，已读取 ' + rows.size + ' 条。');
}

cli({
  site: 'tzfilm-xiaohongshu', name: 'archive', access: 'read', domain: 'creator.xiaohongshu.com',
  strategy: Strategy.COOKIE, defaultWindowMode: 'foreground', args: [], columns: ['items', 'total', 'account'],
  func: async (page) => {
    await page.goto('https://creator.xiaohongshu.com/new/note-manager');
    await ensureCollectorViewport(page);
    const archive = await page.evaluate('(' + readNoteManager.toString() + ')()');
    archive.account = await page.evaluate(async () => {
      try {
        const response = await fetch('/api/galaxy/creator/home/personal_info', { credentials: 'include' });
        const info = (await response.json()).data;
        return info?.name ? { name: info.name, id: info.user_id || info.red_id || info.name,
          followers: info.fans_count != null && /^\d+$/.test(String(info.fans_count)) ? Number(info.fans_count) : null, likes: info.faved_count ?? null } : null;
      } catch { return null; }
    });
    return [archive];
  },
});
