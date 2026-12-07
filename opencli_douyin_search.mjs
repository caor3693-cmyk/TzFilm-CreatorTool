import { pathToFileURL } from 'node:url';
import { ensureCollectorViewport } from './opencli_viewport.mjs';

const entry = pathToFileURL(process.argv[1]);
const { cli, Strategy } = await import(new URL('./registry.js', entry));
const { projectCard } = await import(new URL('../../clis/douyin/search.js', entry));

async function readSearch({ kind, sort, period, offset, count }) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const waterfall = kind === 'all' || kind === 'image-text';
  const li = waterfall ? '[id^="waterfall_item_"] .search-result-card' : '[data-e2e="scroll-list"] li';
  const empty = () => /暂无相关搜索结果|暂无搜索结果|没有找到相关结果/.test(document.body.innerText);
  async function waitFor(check) {
    for (let i = 0; i < 55; i++) {
      if (/验证码|安全验证/.test(document.title)) throw new Error('请先在已连接的桌面浏览器完成抖音搜索验证。');
      const value = check();
      if (value) return value;
      await sleep(200);
    }
  }
  if (!await waitFor(() => document.querySelector(li) || empty())) throw new Error('抖音搜索结果未加载，请核对网页登录和验证状态。');
  const exact = (label) => [...document.querySelectorAll('span,button')].find((el) => el.innerText?.trim() === label && el.getClientRects().length);
  for (const [group, label] of [[0, { '1': '最多点赞', '2': '最新发布' }[sort]], [1, { '1': '一天内', '7': '一周内', '180': '半年内' }[period]]]) {
    if (!label || kind === 'users') continue;
    const filter = exact('筛选');
    if (!filter) throw new Error('当前搜索页未提供所选筛选条件。');
    filter.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    const option = await waitFor(() => [...document.querySelectorAll('span[data-index1]')].find((el) =>
      el.dataset.index1 === String(group) && el.textContent === label && el.getClientRects().length));
    if (!option) throw new Error('抖音没有显示所选筛选条件。');
    const before = document.querySelector(li);
    option.click();
    if (!await waitFor(() => empty() || (document.querySelector(li) && document.querySelector(li) !== before)))
      throw new Error('未确认抖音已按所选条件更新结果。');
  }
  const records = new Map();
  for (let i = 0; i < 20; i++) {
    const cards = [...document.querySelectorAll(li)];
    for (const card of cards) {
      const links = [...card.querySelectorAll('a[href]')];
      const a = links.find((el) => (kind === 'users' ? /^\/user\// : kind === 'image-text' ? /^\/note\/\d+$/ : /^\/(?:video|note)\/\d+$/).test(el.pathname));
      const leafTexts = [...card.querySelectorAll('*')].filter((el) => el.children.length === 0).map((el) => el.textContent.trim()).filter(Boolean);
      const waterfallId = card.closest('[id^="waterfall_item_"]')?.id.match(/^waterfall_item_(\d{16,20})$/)?.[1];
      const image = leafTexts.includes('图文');
      if (kind === 'image-text' && !image && !a) continue;
      const path = a?.pathname || (waterfallId && '/' + (image ? 'note' : 'video') + '/' + waterfallId);
      if (!path) continue;
      records.set(path, { href: 'https://www.douyin.com' + path, path, leafTexts, lines: card.innerText.split('\n').map((v) => v.trim()).filter(Boolean) });
    }
    if (records.size > offset + count || empty()) break;
    const last = cards.at(-1);
    if (!last || /暂时没有更多|没有更多结果/.test(document.body.innerText)) break;
    last.scrollIntoView({ block: 'end' });
    await sleep(750);
    if (last === document.querySelectorAll(li)[cards.length - 1] && document.querySelectorAll(li).length === cards.length) {
      await sleep(650);
      if (document.querySelectorAll(li).length === cards.length) break;
    }
  }
  return { cards: [...records.values()].slice(offset, offset + count), has_more: records.size > offset + count };
}

cli({
  site: 'tzfilm-douyin', name: 'search', access: 'read', strategy: Strategy.COOKIE, domain: 'www.douyin.com',
  args: ['query', 'kind', 'sort', 'period', 'offset', 'count'].map((name) => ({ name, required: true, positional: true })),
  columns: ['video_list', 'result', 'data', 'has_more', 'cursor'],
  func: async (page, args) => {
    const type = { video: 'video', all: 'general', 'image-text': 'general', users: 'user' }[args.kind];
    if (!type) throw new Error('未知搜索类型');
    const offset = Number(args.offset), count = Number(args.count);
    if (!Number.isSafeInteger(offset) || offset < 0 || !Number.isInteger(count) || count < 1 || count > 50) throw new Error('分页参数不对');
    await page.goto('https://www.douyin.com/search/' + encodeURIComponent(args.query) + '?type=' + type);
    await ensureCollectorViewport(page);
    const { cards, has_more } = await page.evaluate('(' + readSearch.toString() + ')(' + JSON.stringify({ ...args, offset, count }) + ')');
    const videos = cards.map((card, i) => {
      const row = projectCard(card, i);
      const id = card.path.split('/').pop();
      return { item_id: id, title: row.desc, nickname: row.author || card.lines.find((line) => line.startsWith('@'))?.slice(1) || '', statistics: { digg_count: row.likes },
        create_time: /^\d{16,20}$/.test(id) ? Number(BigInt(id) >> 32n) : null, link: card.href, share_url: card.href };
    });
    let result = [];
    if (args.kind === 'all') result = videos.map((v) => ({ aweme_info: { aweme_id: v.item_id, desc: v.title, author: { nickname: v.nickname }, statistics: v.statistics, create_time: v.create_time, link: v.link } }));
    if (args.kind === 'users') result = cards.map((card) => {
      const match = card.lines.join(' ').match(/([\d.]+)(万|亿)?粉丝/);
      return { nickname: card.lines[0], signature: card.lines.length >= 4 ? card.lines.at(-1) : '',
        follower_count: match ? Math.round(Number(match[1]) * ({ 万: 10000, 亿: 100000000 }[match[2]] || 1)) : null };
    });
    return [{ video_list: videos, data: args.kind === 'image-text' ? videos : [], result, has_more, cursor: offset + cards.length }];
  },
});
