import { pathToFileURL } from 'node:url';
import { ensureCollectorViewport } from './opencli_viewport.mjs';

const { cli, Strategy } = await import(new URL('./registry.js', pathToFileURL(process.argv[1])));
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const invoke = (page, fn, args) => page.evaluate('(' + fn.toString() + ')(' + JSON.stringify(args) + ')');

async function ownProfile() {
  for (let i = 0; i < 20; i++) {
    const me = [...document.querySelectorAll('a[href*="/user/profile/"]')].find(a => a.innerText.trim() === '我');
    if (me && /^\/user\/profile\/[a-f0-9]{24}$/.test(me.pathname)) return me.pathname;
    await new Promise(r => setTimeout(r, 350));
  }
  throw new Error('请在 Edge 登录小红书网页版。');
}

async function findNote({ id, profile }) {
  if (location.pathname !== profile) throw new Error('小红书个人主页未打开。');
  for (let i = 0; i < 30; i++) {
    for (const a of document.querySelectorAll('section.note-item a[href]')) {
      if (a.pathname === profile + '/' + id && a.origin === location.origin) return a.href;
    }
    document.querySelectorAll('section.note-item')[document.querySelectorAll('section.note-item').length - 1]?.scrollIntoView({ block: 'end' });
    await new Promise(r => setTimeout(r, 400));
  }
  throw new Error('当前账号的笔记页未找到这条笔记。');
}

async function scan({ id, owner }) {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const rowSel = '.comments-container .comment-item[id^="comment-"]';
  let reachedEnd = false;
  for (let i = 0; i < 45; i++) {
    const container = document.querySelector('#noteContainer');
    const header = container?.querySelector('.comments-container .total');
    if (!location.pathname.endsWith('/' + id)) throw new Error('小红书没有打开指定笔记。');
    if (/访问验证|安全验证|访问频繁/.test(document.title) || (!container && /访问验证|登录后查看|安全限制/.test(document.body.innerText))) throw new Error('小红书要求验证登录或访问状态。');
    const more = [...(container?.querySelectorAll('.reply-container .show-more, .reply-container .more, .reply-container .show-more-replies, .reply-container .list-container + div, .comments-container .show-more') || [])]
      .find(el => el.getClientRects().length && /展开|更多回复/.test(el.innerText) && el.innerText.length < 30);
    if (more) more.click();
    else if (header && container.querySelector('.comments-container .end-container')) { reachedEnd = true; break; }
    else if (container && (/暂无评论|还没有评论/.test(container.querySelector('.comments-container')?.innerText || '') ||
      (container.innerText.includes('这是一片荒地') && container.querySelector('.chat-wrapper .count')?.innerText === '评论'))) { reachedEnd = true; break; }
    const scroller = container?.querySelector('.note-scroller');
    scroller?.scrollTo(0, scroller.scrollHeight);
    await wait(350);
  }
  if (!reachedEnd) throw new Error('小红书评论页尚未读到末尾。');
  const noteAuthor = document.querySelector('#noteContainer .author-wrapper a[href*="/user/profile/"]');
  if (noteAuthor?.pathname !== owner) throw new Error('笔记作者与当前账号不一致。');
  const answerButtons = [...document.querySelectorAll('.comments-container .xhs-answer-action[aria-expanded="false"]')];
  for (const button of answerButtons) button.click();
  if (answerButtons.length) await wait(350);
  const text = e => {
    if (!e) return '';
    const copy = e.cloneNode(true);
    for (const img of copy.querySelectorAll('img')) img.replaceWith(img.alt || (img.matches('.note-content-emoji') ? '[表情]' : '[图片]'));
    return copy.textContent.trim();
  };
  const rows = [...document.querySelectorAll(rowSel)].map(el => {
    const author = el.querySelector('.author a.name'), uid = author?.pathname.split('/').pop();
    const cid = el.id.replace(/^comment-/, '');
    if (!/^[a-f0-9]{24}$/.test(cid) || !author) throw new Error('评论缺少编号或署名。');
    const root = el.closest('.parent-comment')?.querySelector('.comment-item');
    const parent = root && root !== el ? root.id.slice(8) : '';
    const replyTo = el.querySelector('.reply-to, .reply-user');
    return {cid, parent, nick: author.textContent.trim(), uid, is_me: owner.endsWith('/' + uid),
      automated: !!el.querySelector('.author .ai-icon, .ai-comment-text-wrapper'),
      text: text(el.querySelector('.ai-comment-text-wrapper .text-content') || el.querySelector('.content')) || '[图片]', reply_to: text(replyTo),
      date: [...(el.querySelector('.date')?.childNodes || [])].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim() || el.querySelector('.date')?.firstElementChild?.textContent.trim() || '',
      digg: Number(el.querySelector('.like-wrapper .count')?.innerText) || 0};
  });
  const totalText = document.querySelector('.comments-container .total')?.innerText || '';
  return {id, owner: owner.split('/').pop(), rows, total: Number(totalText.match(/共\s*([\d,]+)\s*条/)?.[1]?.replaceAll(',', '') ?? rows.length)};
}

async function prepareReply({ cid, nick, text }) {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const target = document.getElementById('comment-' + cid);
  if (!target || target.querySelector('.author a.name')?.innerText.trim() !== nick) throw new Error('原评论或收件人已变化。');
  target.querySelector('.interactions .reply')?.click();
  let bar;
  for (let i = 0; i < 18; i++) {
    bar = document.querySelector('#noteContainer .engage-bar.active');
    if (bar && [...bar.querySelectorAll('.reply')].some(e => e.textContent.trim() === '回复 ' + nick)) break;
    bar = null;
    await wait(150);
  }
  if (!bar) throw new Error('回复框没有显示指定收件人。');
  const editor = bar.querySelector('#content-textarea');
  editor.focus();
  editor.textContent = text;
  editor.dispatchEvent(new InputEvent('input', {bubbles:true,inputType:'insertText',data:text}));
  await wait(250);
  const send = bar.querySelector('button.submit');
  if (!send || send.disabled || editor.innerText.trim() !== text || !bar.querySelector('button.cancel')) throw new Error('回复尚未就绪。');
  return true;
}

cli({site:'tzfilm-xiaohongshu', name:'comments-group', access:'read', domain:'www.xiaohongshu.com',
  strategy:Strategy.COOKIE, defaultWindowMode:'foreground', navigateBefore:false,
  args:[{name:'ids',required:true},{name:'timeout',type:'int',default:240}], columns:['id','owner','rows','total','error'],
  func:async (page,args) => {
    const ids = String(args.ids).split(',');
    if (ids.length > 8 || ids.some(id => !/^[a-f0-9]{24}$/.test(id))) throw new Error('无效笔记编号。');
    await page.goto('https://www.xiaohongshu.com/explore');
    await ensureCollectorViewport(page);
    const profile = await invoke(page, ownProfile, {});
    await page.goto('https://www.xiaohongshu.com' + profile);
    const targets = [];
    for (const id of ids) {
      try { targets.push({id,url:await invoke(page, findNote, {id,profile})}); }
      catch { targets.push({id,error:'当前账号的笔记页未找到这条笔记。'}); }
    }
    const results = [];
    for (const target of targets) {
      if (target.error) { results.push(target); continue; }
      try {
        await page.goto(target.url);
        const note = await invoke(page, scan, {id:target.id,owner:profile});
        results.push(note);
      } catch (err) {
        const gated = await page.evaluate("(/验证|安全限制/.test(document.title) || !!document.querySelector('.login-container,.verify-container') || /website-login|captcha/.test(location.pathname))");
        results.push({id:target.id,error:gated ? '小红书要求验证登录或访问状态。' : '未能核对这篇笔记的评论。'});
        if (gated) break;
      }
      await sleep(1200);
    }
    return results;
  }});

async function verifySubmission({known, owner, cid, text}) {
  const original = document.getElementById('comment-' + cid);
  const thread = original?.closest('.parent-comment');
  for (let i = 0; i < 24; i++) {
    const toast = [...document.querySelectorAll('[role=status],.reds-toast,.toast')].some(e =>
      e.getClientRects().length && /^(回复成功|评论成功|发送成功)[！!。]?$/.test(e.innerText.trim()));
    if (toast) return true;
    for (const el of thread?.querySelectorAll('.comment-item-sub') || []) {
      if (known.includes(el.id.slice(8)) || el.querySelector('.author a.name')?.pathname !== owner) continue;
      const content = el.querySelector('.content')?.innerText.trim();
      if (content === text || content === '回复 ' + original.querySelector('.author a.name').innerText + ' : ' + text) return true;
    }
    await new Promise(r => setTimeout(r, 180));
  }
  return false;
}

for (const name of ['comments', 'reply-check', 'reply']) {
  cli({site:'tzfilm-xiaohongshu', name, access:name === 'reply' ? 'write' : 'read', domain:'www.xiaohongshu.com',
    strategy:Strategy.COOKIE, defaultWindowMode:'foreground', navigateBefore:false,
    args:[{name:'id',required:true}, ...(name === 'comments' ? [] : [{name:'cid',required:true},{name:'text',required:true}])],
    columns:name === 'comments' ? ['id','owner','rows','total'] : ['status'],
    func:async (page, args) => {
      const id = String(args.id);
      if (!/^[a-f0-9]{24}$/.test(id)) throw new Error('无效笔记编号。');
      await page.goto('https://www.xiaohongshu.com/explore');
      await ensureCollectorViewport(page);
      const profile = await invoke(page, ownProfile, {});
      await page.goto('https://www.xiaohongshu.com' + profile);
      const url = await invoke(page, findNote, {id,profile});
      await page.goto(url);
      const note = await invoke(page, scan, {id,owner:profile});
      if (name === 'comments') return [note];
      const cid = String(args.cid), text = String(args.text || '').trim();
      const target = note.rows.find(r => r.cid === cid && !r.is_me);
      if (!target || !text || text.length > 300) throw new Error('未找到可回复的原评论，或文字长度有误。');
      await invoke(page, prepareReply, {cid,nick:target.nick,text});
      if (name === 'reply-check') {
        await page.evaluate("document.querySelector('#noteContainer .engage-bar.active button.cancel').click()");
        await sleep(400);
        if (await page.evaluate("!!document.querySelector('#noteContainer .engage-bar.active')")) throw new Error('未确认退出回复框。');
        return [{status:'ready'}];
      }
      // A single non-retrying click, with an explicit platform success receipt.
      await page.evaluateOnce("document.querySelector('#noteContainer .engage-bar.active button.submit').click()");
      const receipt = await invoke(page, verifySubmission, {known:note.rows.map(r => r.cid),owner:profile,cid,text});
      return [{status:receipt ? 'submitted' : 'unknown'}];
    }});
}
