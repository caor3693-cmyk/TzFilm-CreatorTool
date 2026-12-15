import { pathToFileURL } from 'node:url';
import { ensureCollectorViewport } from './opencli_viewport.mjs';
import './opencli_douyin_search.mjs';

// Account reads and the confirmed reply action use the selected OpenCLI browser.
const entry = pathToFileURL(process.argv[1]);
const { cli, Strategy } = await import(new URL('./registry.js', entry));
const { AuthRequiredError, CommandExecutionError } = await import(new URL('./errors.js', entry));
const { browserFetch } = await import(new URL('../../clis/douyin/_shared/browser-fetch.js', entry));

async function creatorReply({ item, nick, original, timestamp, text, submit }) {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const until = async (find, attempts = 40) => {
    for (let i = 0; i < attempts; i++) {
      const found = find();
      if (found) return found;
      await wait(200);
    }
  };
  const clean = (s) => String(s ?? '').replace(/\s+/g, ' ').trim();
  const visibleText = (el) => {
    const copy = el.cloneNode(true);
    for (const img of copy.querySelectorAll('img')) img.replaceWith(img.alt || img.title || '');
    return clean(copy.textContent);
  };
  const fail = (message) => ({ status: 'failed', message });
  if (location.origin !== 'https://creator.douyin.com' || new URL(location.href).searchParams.get('item_id') !== item)
    return fail('打开的作品与选中的作品不一致。');
  const when = new Date(Number(timestamp) * 1000);
  const cnDate = (date) => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(date);
  const day = cnDate(when);
  const hm = when.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Shanghai' });
  const timeMatches = (value) => {
    const label = clean(value).replace(/\s/g, '');
    const daysAgo = Math.round((Date.parse(cnDate(new Date())) - Date.parse(day)) / 86400000);
    if (label === ['今天', '昨天', '前天'][daysAgo] + hm || (daysAgo === 0 && label === hm)) return true;
    if (daysAgo === 0 && /^(刚刚|\d+分钟前)$/.test(label)) {
      const minutes = Math.floor((Date.now() - when.getTime()) / 60000);
      return Math.abs(minutes - (parseInt(label, 10) || 0)) <= 1;
    }
    const parts = label.match(/^(?:(\d{4})[-年/.])?(\d{1,2})[-月/.](\d{1,2})日?(\d{2}:\d{2})?$/);
    return !!parts && (!parts[1] || parts[1] === day.slice(0, 4)) && +parts[2] === +day.slice(5, 7)
      && +parts[3] === +day.slice(8) && (!parts[4] || parts[4] === hm);
  };
  const matches = () => [...document.querySelectorAll('[class^="comment-content-text-"]')].filter((el) => {
    const row = el.parentElement;
    return visibleText(el) === clean(original) && clean(row.querySelector('[class^="username-"]')?.innerText) === clean(nick)
      && timeMatches(row.querySelector('[class^="time-"]')?.innerText);
  });
  await until(() => document.querySelector('[class^="comment-content-text-"]') || document.body.innerText.includes('暂无更多评论'));
  if (!matches().length) {
    const search = document.querySelector('input[placeholder="搜索评论关键词"]');
    if (search && original.trim()) {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(search, original.slice(0, 30));
      search.dispatchEvent(new Event('input', { bubbles: true }));
      search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
      await until(() => matches().length);
    }
  }
  const candidates = matches();
  if (candidates.length !== 1) return fail('创作者中心未能唯一定位这条评论，请在作品评论管理中核对。');
  const row = candidates[0].parentElement;
  const reply = [...row.querySelectorAll('[class^="operations-"] > div')].find((el) => clean(el.innerText) === '回复');
  if (!reply) return fail('这条评论当前没有回复按钮。');
  reply.click();
  const editor = await until(() => [...document.querySelectorAll('[contenteditable=true]')].find((el) =>
    clean(el.getAttribute('placeholder')) === clean('回复 ' + nick + '：')));
  if (!editor) return fail('未打开指定观众的回复框。');
  editor.focus();
  if (!document.execCommand('insertText', false, text) || clean(editor.innerText) !== clean(text))
    return fail('平台回复框中的文字与本次回复不一致。');
  const form = editor.parentElement.parentElement.parentElement;
  const button = (label) => [...form.querySelectorAll('button')].find((b) => clean(b.innerText) === label);
  const send = await until(() => { const b = button('发送'); return b && !b.disabled && b; });
  if (!send) return fail('平台暂未允许发送这条回复。');
  if (!submit) {
    button('取消')?.click();
    return { status: 'ready', message: '已核对作品、评论、收件人和发送按钮。' };
  }
  // Only one click. A missing acknowledgement must never cause a second send.
  send.click();
  const ack = await until(() => [...document.querySelectorAll('[role=status], [role=alert], [class*=toast]')]
    .some((el) => el.getClientRects().length && /回复成功|发送成功|评论成功/.test(el.innerText || '')));
  return { status: ack ? 'submitted' : 'unknown', message: ack ? '抖音已接收回复。' : '已点击发送，回执尚未确认，请先到评论管理中核对。' };
}

for (const submit of [false, true]) {
  cli({
    site: 'tzfilm-douyin', name: submit ? 'reply' : 'reply-check', access: submit ? 'write' : 'read',
    description: submit ? 'Send one confirmed creator reply' : 'Check an inline reply without sending',
    domain: 'creator.douyin.com', strategy: Strategy.COOKIE,
    args: ['item', 'nick', 'original', 'timestamp', 'text'].map((name) => ({ name, required: true, positional: true })),
    columns: ['status', 'message'],
    func: async (page, args) => {
      if (!/^\d{16,20}$/.test(args.item) || !args.nick || !args.original || !args.text.trim()
          || !/^\d{10}$/.test(args.timestamp) || [...args.text].length > 300)
        throw new CommandExecutionError('Invalid reply target or content');
      await page.goto('https://creator.douyin.com/creator-micro/interactive/comment?item_id=' + args.item);
      await ensureCollectorViewport(page);
      const result = await page.evaluate('(' + creatorReply.toString() + ')(' + JSON.stringify({ ...args, submit }) + ')');
      return [result];
    },
  });
}

cli({
  site: 'tzfilm-douyin',
  name: 'profile',
  access: 'read',
  description: 'Read the connected Douyin creator account metrics',
  domain: 'creator.douyin.com',
  strategy: Strategy.COOKIE,
  args: [],
  columns: ['owner', 'nickname', 'followers', 'following', 'likes', 'works', 'avatar', 'signature'],
  func: async (page) => {
    const response = await browserFetch(page, 'GET', 'https://creator.douyin.com/web/api/media/user/info/?aid=1128');
    const user = response.user_info ?? response.user;
    if (user?.follower_count == null) throw new AuthRequiredError('creator.douyin.com', 'Creator account metrics were not returned');
    return [{
      owner: String(user.sec_uid || user.uid_str || user.user_id || user.uid || ''),
      nickname: user.nickname,
      followers: user.follower_count,
      following: user.following_count,
      likes: user.total_favorited ?? user.total_favorited_count ?? null,
      works: user.aweme_count,
      avatar: user.avatar_larger?.url_list?.[0] ?? user.avatar_thumb?.url_list?.[0] ?? '',
      signature: user.signature ?? '',
    }];
  },
});

cli({
  site: 'tzfilm-douyin',
  name: 'comments',
  access: 'read',
  description: 'Read a page of comments from a published Douyin work',
  domain: 'www.douyin.com',
  strategy: Strategy.COOKIE,
  args: [
    { name: 'item', required: true, positional: true },
    { name: 'cursor', default: '0' },
    { name: 'limit', type: 'int', default: 20 },
  ],
  columns: ['comments', 'total', 'cursor', 'has_more'],
  func: async (page, { item, cursor, limit }) => {
    if (!/^[0-9]{16,20}$/.test(item) || !/^[0-9]{1,20}$/.test(cursor) || limit < 1 || limit > 50) {
      throw new CommandExecutionError('Invalid Douyin comment list parameters');
    }
    const query = new URLSearchParams({ aweme_id: item, count: String(limit), cursor, aid: '6383' });
    const response = await browserFetch(page, 'GET', 'https://www.douyin.com/aweme/v1/web/comment/list/?' + query, {
      headers: { referer: 'https://www.douyin.com/' },
    });
    if (!Array.isArray(response.comments) && response.total !== 0) {
      throw new CommandExecutionError('Douyin returned no readable public comment list');
    }
    return [{
      comments: (response.comments ?? []).filter((comment) => typeof comment.cid === 'string').map((comment) => ({
        cid: comment.cid,
        text: comment.text,
        create_time: comment.create_time,
        digg_count: comment.digg_count,
        reply_comment_total: comment.reply_comment_total,
        reply_comment: (Array.isArray(comment.reply_comment) ? comment.reply_comment : []).map((reply) => ({
          text: reply.text,
          create_time: reply.create_time,
          user: { nickname: reply.user?.nickname },
        })),
        user: {
          nickname: comment.user?.nickname,
          avatar_thumb: comment.user?.avatar_thumb,
          sec_uid: comment.user?.sec_uid,
        },
      })),
      total: response.total,
      cursor: String(response.cursor ?? cursor),
      has_more: response.has_more,
    }];
  },
});
