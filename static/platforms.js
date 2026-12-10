'use strict';

/* The account connection, platform views, and write-confirmation forms share this state. */
function createPlatformViews({
  $, $$, api, store, toast, esc, fmtInt, fmtTime, safeUrl, nk, tx, showModal, closeModal,
  state, tab, showTab, switchTab, loadState,
}) {
  /* ---------- OpenCLI 平台接入 ---------- */
  const PLATFORM_NAMES = { douyin: '抖音', weixin: '微信公众号', xiaohongshu: '小红书' };
  const SNAPSHOT_PLATFORMS = ['douyin', 'xiaohongshu'];
  const SYNC_INTERVAL = 5 * 60 * 1000;
  const platformProfile = $('#platform-profile');
  const unsupportedBrowsers = new Set(String(store.get('platform-unsupported', '')).split(',').filter(Boolean));
  const platformReads = new Map();
  const platformTime = new Intl.DateTimeFormat('zh-CN', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'Asia/Shanghai',
  });
  let platformRefresh;
  let platformSync;
  let displayedPlatformProfile = '';
  let platformSubmitting = false;
  let boardSite = new URLSearchParams(location.search).get('platform') || store.get('board-site', 'douyin');
  if (!Object.hasOwn(PLATFORM_NAMES, boardSite)) boardSite = 'douyin';
  let boardRead = 0;
  let boardData = null;
  const followerHero = $('#view-overview .hero');
  let xhsError = '';
  async function loadXhsBoard(gen) {
    const data = await api('/api/xhs/board');
    if (!xhsActive() || gen !== boardRead) return;
    boardData = data;
    window.dispatchEvent(new Event('xhs-board-ready'));
  }
  const onPlatformBoard = () => tab() === 'brief' || tab() === 'overview';
  const xhsActive = () => boardSite === 'xiaohongshu' && !state()?.demo;
  const fresh = (ts) => Date.now() - (ts || 0) * 1000 < SYNC_INTERVAL;
  let xhsFilter = 'all', xhsItem = '', xhsFocus = null, xhsGeneration = 0, xhsTimer;
  let hideAsk = store.get('hide-question-card', '1') === '1';
  function renderAskToggle() {
    document.documentElement.toggleAttribute('data-hide-ask', hideAsk && !state()?.demo);
    const button = $('#ask-card-toggle');
    button.hidden = tab() !== 'brief' || boardSite !== 'douyin' || state()?.demo;
    button.textContent = hideAsk ? '显示提问卡' : '隐藏提问卡';
  }
  $('#ask-card-toggle').onclick = () => { hideAsk = !hideAsk; store.set('hide-question-card', hideAsk ? '1' : '0'); renderAskToggle(); };
  let boardWorksRead;
  function syncBoardWorks(force = false) {
    if (boardWorksRead) return boardWorksRead;
    boardWorksRead = (async () => {
      const cached = await api('/api/opencli/snapshot');
      if (!cached.profile || (!force && fresh(cached.snapshots.douyin?.synced_at))) return;
      await api('/api/opencli?' + new URLSearchParams({ platform: 'douyin', profile: cached.profile }));
      await loadState();
    })().finally(() => { boardWorksRead = null; });
    return boardWorksRead;
  }

  function selectBoardPlatform() {
    renderAskToggle();
    const destination = xhsActive() && tab() === 'overview' ? $('#board-other') : $('#view-overview');
    if (followerHero.parentElement !== destination) destination.prepend(followerHero);
    clearTimeout(xhsTimer);
    ++xhsGeneration;
    const context = !onPlatformBoard() && tab() !== 'platforms';
    const active = (onPlatformBoard() || context) && !state()?.demo;
    $('#board-platforms [data-site="weixin"]').hidden = context;
    const xcomments = tab() === 'comments' && xhsActive();
    document.documentElement.toggleAttribute('data-xhs-comments', xcomments);
    $('#xhs-comments').hidden = !xcomments;
    $('#xhs-links').hidden = !onPlatformBoard() || !xhsActive();
    if (xcomments) loadXhsComments();
    $('#board-platforms').hidden = !active;
    const other = active && onPlatformBoard() && boardSite !== 'douyin';
    document.documentElement.toggleAttribute('data-board-other', other && !(xhsActive() && tab() === 'brief'));
    document.documentElement.toggleAttribute('data-xhs', xhsActive());
    $('#board-other').hidden = !other || (xhsActive() && tab() === 'brief');
    $$('#board-platforms button').forEach((button) => {
      const on = button.dataset.site === (context && boardSite === 'weixin' ? 'douyin' : boardSite);
      button.classList.toggle('on', on);
      button.setAttribute('aria-pressed', String(on));
    });
    ++boardRead;
    if (other) loadBoardPlatform();
    else if (xhsActive() && !boardData) loadXhsBoard(boardRead).catch(error => toast(error.message, 'bad'));
    else if (active && onPlatformBoard()) syncBoardWorks().catch((error) => toast(error.message, 'bad'));
  }

  async function loadBoardPlatform(force = false) {
    const site = boardSite, gen = ++boardRead;
    const status = $('#board-other-status'), list = $('#board-other-items');
    const summary = $('#board-note-stats');
    summary.hidden = true;
    $('#board-other-title').textContent = site === 'weixin' ? '微信公众号 · 草稿箱' : '小红书 · 笔记数据';
    status.textContent = '正在读取…';
    list.replaceChildren();
    function draw(snap) {
      if (gen !== boardRead || !snap) return;
      status.textContent = (site === 'weixin' ? '草稿 ' : '笔记 ') + (snap.total ?? snap.items.length)
        + ' 条 · ' + platformTime.format(snap.synced_at * 1000);
      list.innerHTML = snap.items.map((row) => renderPlatformItem(site, row)).join('') || '当前没有记录。';
      if (site === 'weixin') {
        const overview = snap.overview || {};
        const metrics = { '草稿数': snap.total, ...overview.metrics };
        summary.innerHTML = Object.entries(metrics).map(([name, v]) => '<div class="stat"><div class="label">' + esc(name) + '</div><div class="stat-value">' + (Number.isInteger(v) ? fmtInt(v) : '—') + '</div></div>').join('');
        summary.hidden = false;
        const errors = Object.entries(overview.errors || {}).map(([k,v]) => esc(k + ' · ' + v)).join('<br>');
        if (errors) list.insertAdjacentHTML('beforeend', '<p class="note">' + errors + '</p>');
      }
      if (site === 'xiaohongshu' && snap.total === snap.items.length) {
        summary.innerHTML = [['views', '观看'], ['likes', '点赞'], ['collects', '收藏']].map(([key, name]) => {
          let sum = 0, approximate = false, complete = true;
          for (const row of snap.items) {
            const match = String(row[key] ?? '').replaceAll(',', '').match(/^(\d+(?:\.\d+)?)(万|亿)?$/);
            if (!match) { complete = false; break; }
            approximate ||= Boolean(match[2]);
            sum += Number(match[1]) * ({ 万: 10000, 亿: 100000000 }[match[2]] || 1);
          }
          const value = complete ? (approximate ? '约 ' : '') + fmtInt(Math.round(sum)) : '—';
          return '<div class="stat"><div class="label">笔记总' + name + '</div><div class="stat-value">' + value + '</div></div>';
        }).join('');
        summary.hidden = false;
      }
    }
    try {
      const cached = await api('/api/opencli/snapshot');
      if (gen !== boardRead) return;
      const snap = cached.snapshots[site];
      draw(snap);
      if (site === 'xiaohongshu') await loadXhsBoard(gen);
      if (gen !== boardRead) return;
      if (!force && snap && (site !== 'xiaohongshu' || snap.account) && fresh(site === 'weixin' ? snap.overview_at : snap.synced_at)) return;
      const query = new URLSearchParams({ platform: site });
      if (site === 'weixin') query.set('overview', '1');
      if (site !== 'weixin') query.set('profile', cached.profile || await connectedPlatformProfile());
      draw(await api('/api/opencli?' + query));
      if (site === 'xiaohongshu' && gen === boardRead) { xhsError = ''; await loadXhsBoard(gen); }
    } catch (error) {
      if (gen === boardRead) {
        status.textContent = (list.childElementCount ? status.textContent + ' · ' : '') + error.message;
        if (site === 'xiaohongshu') { xhsError = error.message; window.dispatchEvent(new Event('xhs-board-ready')); }
      }
    }
  }

  $('#board-platforms').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-site]');
    if (!button || !Object.hasOwn(PLATFORM_NAMES, button.dataset.site) || button.dataset.site === boardSite) return;
    setBoardSite(button.dataset.site);
    const url = new URL(location.href);
    if (url.searchParams.has('platform')) { url.searchParams.set('platform', boardSite); history.replaceState(null, '', url); }
    showTab(tab());
  });

  function setBoardSite(site) {
    const previous = boardSite;
    boardSite = site;
    if (site !== previous) {
      boardData = null; xhsError = ''; xhsItem = ''; xhsFocus = null;
      document.dispatchEvent(new CustomEvent('creator-platform', {detail: site}));
    }
    store.set('board-site', site);
  }

  function useDouyinComments() {
    if (xhsActive()) setBoardSite('douyin');
  }

  function gotoXhsComment(item, cid, draft) {
    xhsFilter = 'all';
    xhsItem = item || '';
    xhsFocus = cid ? {cid, draft} : null;
    setBoardSite('xiaohongshu');
    if (tab() === 'comments') loadXhsComments(); else switchTab('comments');
  }
  $('#main').addEventListener('click', ev => {
    const btn = ev.target.closest('[data-xgo],[data-xnote]');
    if (btn?.dataset.xnote) gotoXhsComment(btn.dataset.xnote);
    else if (btn?.dataset.xgo) switchTab(btn.dataset.xgo);
  });
  function gotoXhsFilter(filter) {
    xhsFilter = filter; xhsFocus = null;
    if (tab() === 'comments') loadXhsComments(); else switchTab('comments');
  }
  $('#xhs-comment-filter').onclick = ev => {
    const btn = ev.target.closest('[data-filter]');
    if (btn) gotoXhsFilter(btn.dataset.filter);
  };
  $('#xhs-seen').onclick = async () => {
    if (!xhsItem) return;
    try { await api('/api/xhs/seen', {item:xhsItem}); toast('本篇已同步评论已标为已读'); await loadXhsComments(); }
    catch (error) { toast(error.message, 'bad'); }
  };
  $('#xhs-note').onchange = ev => { xhsItem = ev.target.value; xhsFocus = null; loadXhsComments(); };
  $('#xhs-sync').onclick = async () => {
    try { await api('/api/xhs/sync', {}); loadXhsComments(); } catch (err) { toast(err.message, 'bad'); }
  };
  function xhsComposer(row, draft = '') {
    const card = $('#xhs-list [data-xcid="' + row.cid + '"]');
    if (!card) return;
    const box = $('.composer', card);
    box.hidden = false;
    box.innerHTML = '<textarea maxlength="300" aria-label="回复内容"></textarea><div class="composer-tools"><button type="button" class="btn ghost sm" data-xcancel>取消</button><button type="button" class="btn ghost sm" data-xcheck>试填并取消</button><button type="button" class="btn primary sm" data-xsend>发送…</button></div>';
    const input = $('textarea', box);
    input.value = draft;
    input.placeholder = '回复 ' + nk(row.nick);
    input.focus();
    $('[data-xcancel]', box).onclick = () => { box.replaceChildren(); box.hidden = true; };
    const item = xhsItem;
    $('[data-xcheck]', box).onclick = async ev => {
      const text = input.value.trim(), button = ev.currentTarget;
      if (!text) { toast('请先填写想试用的回复。'); return; }
      button.disabled = true;
      try { const r = await api('/api/xhs/reply', {item, cid: row.cid, text, check:true}); toast(r.message, 'accent'); }
      catch (err) { toast(err.message, 'bad'); }
      finally { button.disabled = false; }
    };
    $('[data-xsend]', box).onclick = () => {
      const text = input.value.trim();
      if (!text || /【\s*待核实/.test(text)) { toast('请先写好并核对回复。'); return; }
      showModal('<h3>确认在小红书公开回复？</h3><p>' + esc(nk(row.nick)) + ' · ' + esc(tx(row.text)) + '</p><p class="strong">' + esc(text) +
        '</p><div class="modal-actions"><button type="button" class="btn ghost" data-close>再改改</button><button type="button" class="btn pink" id="confirm-xhs">确认发送</button></div>');
      $('#confirm-xhs').onclick = async ev => {
        ev.target.disabled = true;
        try {
          const result = await api('/api/xhs/reply', {item, cid: row.cid, text, confirmed:true});
          box.replaceChildren(); box.hidden = true;
          toast(result.message, 'accent');
        } catch (err) { toast(err.message, 'bad'); }
        closeModal();
      };
    };
  }
  async function loadXhsComments() {
    const gen = ++xhsGeneration, valid = () => gen === xhsGeneration && tab() === 'comments' && xhsActive();
    clearTimeout(xhsTimer);
    try {
      for (const button of $$('#xhs-comment-filter [data-filter]')) {
        button.classList.toggle('on', button.dataset.filter === xhsFilter);
        button.setAttribute('aria-pressed', String(button.dataset.filter === xhsFilter));
      }
      const aggregate = xhsFilter !== 'all';
      $('#xhs-note').closest('label').hidden = aggregate;
      $('#xhs-seen').hidden = aggregate;
      if (aggregate) {
        const summary = await api('/api/xhs/board');
        if (!valid()) return;
        const rows = {new:summary.new_comments,unreplied:summary.questions,follow:summary.followups}[xhsFilter] || [];
        const titles = new Map(summary.works.map(w => [w.item_id,w.label]));
        $('#xhs-progress').textContent = '全部笔记 · ' + rows.length + ' 条符合筛选';
        const list = $('#xhs-list');
        list.innerHTML = rows.map(row => '<button type="button" class="li hist-btn" data-xitem="' + esc(row.item) + '" data-xcid="' + esc(row.cid) + '"><span>' + esc(tx(row.text)) + '</span><small class="dim">' + esc(titles.get(row.item) || '') + '</small></button>').join('') || '<div class="empty">已同步的评论里暂无符合条件的记录。</div>';
        list.onclick = ev => { const row = ev.target.closest('[data-xitem]'); if (row) { xhsFilter = 'all'; xhsItem = row.dataset.xitem; xhsFocus = {cid:row.dataset.xcid}; loadXhsComments(); } };
        return;
      }
      const data = await api('/api/xhs/comments' + (xhsItem ? '?item=' + encodeURIComponent(xhsItem) : ''));
      if (!valid()) return;
      const notes = data.notes, status = data.sync;
      $('#xhs-note').replaceChildren(...notes.map(n => new Option(n.title + '（' + (n.count ?? '—') + '）', n.id)));
      if (!xhsItem && notes.length) {
        xhsItem = (notes.find(n => n.stored) || notes[0]).id;
        return loadXhsComments();
      }
      $('#xhs-note').value = xhsItem;
      $('#xhs-sync').disabled = data.running;
      const failures = Object.values(status.errors || {});
      $('#xhs-progress').textContent = (data.running ? '本次已核对 ' + (status.done || 0) + ' / ' + notes.length + ' 篇 · ' : '') + '本机已同步 ' + notes.filter(n => n.synced_at).length + ' / ' + notes.length +
        ' 篇 · 已读取 ' + notes.reduce((s,n) => s+n.stored,0) + ' 条评论（含楼中楼）' +
        (status.catalog_cached ? ' · 笔记目录取自上次同步' : '') +
        (status.error ? ' · ' + status.error : failures.length ? ' · ' + failures.length + ' 篇读取失败：' + failures[0] : '');
      const list = $('#xhs-list'), note = notes.find(n => n.id === xhsItem), rows = data.rows || [];
      if (!list.querySelector('textarea') || list.dataset.item !== xhsItem) {
        list.dataset.item = xhsItem;
        list.innerHTML = rows.map(r => '<article class="cmt' + (r.parent ? ' xhs-nested' : '') + '" data-xcid="' + esc(r.cid) + '"><div class="cmt-main"><div class="cmt-meta"><span class="nick">' +
          esc(nk(r.nick)) + '</span><span class="dim">' + esc(r.date) + '</span>' + (r.is_me ? '<span class="tag me">作者</span>' : '') +
          (r.automated ? '<span class="tag">AI 回复</span>' : '') + (r.parent ? '<span class="tag">楼中楼</span>' : '') + '</div><div class="cmt-text">' + esc(tx(r.text)) + '</div>' +
          (r.is_me ? '' : '<button type="button" class="link" data-xreply>回复</button> <button type="button" class="link" data-xfollow aria-pressed="' + Boolean(data.followups?.[r.cid]) + '">' + (data.followups?.[r.cid] ? '已标跟进' : '待跟进') + '</button><div class="composer" hidden></div>') + '</div></article>').join('') ||
          '<div class="empty">' + (note?.synced_at ? '这篇笔记当前没有可见评论。' : '这篇笔记还没有同步评论。') + '</div>';
        list.onclick = async ev => {
          const follow = ev.target.closest('[data-xfollow]');
          if (follow) {
            try {
              await api('/api/xhs/follow', {item:xhsItem, cid:follow.closest('[data-xcid]').dataset.xcid, on:follow.getAttribute('aria-pressed') !== 'true'});
              loadXhsComments();
            } catch (error) { toast(error.message, 'bad'); }
            return;
          }
          const btn = ev.target.closest('[data-xreply]');
          if (btn) xhsComposer(rows.find(r => r.cid === btn.closest('[data-xcid]').dataset.xcid));
        };
        if (xhsFocus) {
          const target = rows.find(r => r.cid === xhsFocus.cid);
          if (target) {
            const card = [...list.querySelectorAll('[data-xcid]')].find(node => node.dataset.xcid === target.cid);
            card?.scrollIntoView({block:'center'});
            if (!target.is_me && xhsFocus.draft !== undefined) xhsComposer(target, xhsFocus.draft);
          }
          xhsFocus = null;
        }
      }
      if (data.running) xhsTimer = setTimeout(loadXhsComments, 3000);
    } catch (err) {
      if (valid()) { $('#xhs-list').replaceChildren(); $('#xhs-progress').textContent = err.message; }
    }
  }

  function refreshPlatformBridge() {
    if (platformRefresh) return platformRefresh;
    const status = $('#platform-bridge-status');
    const help = $('#platform-bridge-help');
    status.textContent = '正在检查 OpenCLI…';
    platformRefresh = (async () => {
      try {
        const { running, profiles, preferred_profile: lastProfile } = await api('/api/opencli/status');
        const previous = platformProfile.value || store.get('platform-profile', '') || lastProfile;
        const available = profiles.filter((entry) => !unsupportedBrowsers.has(entry.id));
        const options = [new Option('请选择浏览器', ''), ...available.map((entry) => new Option(entry.name, entry.id))];
        platformProfile.replaceChildren(...options);
        const expected = previous && !unsupportedBrowsers.has(previous);
        const preferred = expected ? available.find((entry) => entry.id === previous)
          : available.find((entry) => entry.default) || (available.length === 1 ? available[0] : null);
        platformProfile.value = preferred?.id || '';
        $('#platform-profiles').hidden = available.length === 0 || (available.length === 1 && Boolean(preferred));
        help.hidden = available.length > 0;
        status.textContent = available.length
          ? preferred ? '已连接桌面浏览器。页面打开时同步，停留时每 5 分钟更新。'
            : '请选择用于读取数据的桌面浏览器。'
          : profiles.length ? '侧边栏浏览器无法打开平台操作窗口，正在等待桌面浏览器连接。'
          : running ? 'OpenCLI 已启动，正在等待浏览器扩展连接。' : 'OpenCLI 本机服务尚未启动。';
      } catch (e) {
        platformProfile.replaceChildren();
        $('#platform-profiles').hidden = true;
        help.hidden = false;
        status.textContent = e.message;
      }
    })().finally(() => { platformRefresh = null; });
    return platformRefresh;
  }

  $('#platform-check').addEventListener('click', syncPlatformData);
  platformProfile.addEventListener('change', async () => {
    const profile = platformProfile.value;
    store.set('platform-profile', profile);
    showPlatformSnapshots(profile, {});
    if (profile) await syncPlatformProfile(profile);
  });

  function notePlatformError(error, profile) {
    if (error.reason === 'unsupported_browser' && profile) {
      unsupportedBrowsers.add(profile);
      store.set('platform-unsupported', [...unsupportedBrowsers].join(','));
      refreshPlatformBridge();
    } else if (error.status === 503) {
      $('#platform-bridge-help').hidden = false;
    }
  }

  async function connectedPlatformProfile() {
    if (!platformProfile.value) await refreshPlatformBridge();
    if (!platformProfile.value) {
      if (!$('#platform-profiles').hidden) throw new Error('请在「浏览器连接」中选择要操作的浏览器。');
      throw new Error('请先连接安装了 OpenCLI 扩展的桌面浏览器，再点击「刷新平台数据」。');
    }
    return platformProfile.value;
  }

  function renderPlatformItem(platform, row) {
    const title = esc(row.title || row.Title || '无标题');
    let meta = row.Time || '';
    let url = '';
    if (platform === 'douyin') {
      const status = { published: '已发布', reviewing: '审核中', scheduled: '定时发布', private: '仅自己可见',
        deleted: '已删除', prohibited: '受限' };
      meta = [row.published_at && fmtTime(row.published_at), status[row.status] || row.status,
        '播放 ' + fmtInt(row.play_count), '点赞 ' + fmtInt(row.digg_count), '评论 ' + fmtInt(row.comment_count),
        '收藏 ' + fmtInt(row.collect_count), '分享 ' + fmtInt(row.share_count)].filter(Boolean).join(' · ');
      if (/^[0-9]{16,20}$/.test(row.aweme_id)) url = 'https://www.douyin.com/video/' + row.aweme_id;
    } else if (platform === 'xiaohongshu') {
      const number = (value) => typeof value === 'string' ? value : fmtInt(value);
      meta = [row.scheduled ? '定时发布 ' + row.date : row.date, row.duration, '观看 ' + number(row.views), '点赞 ' + number(row.likes),
        '收藏 ' + number(row.collects), '评论 ' + number(row.comments), '分享 ' + number(row.shares)].filter(Boolean).join(' · ');
      const candidate = safeUrl(row.url);
      if (candidate && /^https:\/\/(?:www\.|creator\.)?xiaohongshu\.com\//.test(candidate)) url = candidate;
    }
    const link = url
      ? `<a class="link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">查看作品</a>` : '';
    const comments = platform === 'xiaohongshu' ? '<button class="link" type="button" data-xnote="' + esc(row.id) + '">查看评论</button>' : '';
    return `<div class="li"><div class="li-main"><div class="li-text">${title}</div><div class="li-meta">${esc(meta)}</div></div>${comments}${link}</div>`;
  }

  function showPlatformItems(platform, { items, total, synced_at: syncedAt }, cached = false) {
    const list = $('#platform-' + platform);
    if (items.length) list.innerHTML = items.map((row) => renderPlatformItem(platform, row)).join('');
    else list.textContent = '当前没有可显示的记录。';
    if (Number.isInteger(total)) {
      const count = document.createElement('p');
      count.className = 'note';
      count.textContent = `${platform === 'weixin' ? '草稿箱' : '笔记管理'}共有 ${total} 条，显示 ${items.length} 条。`;
      list.prepend(count);
    }
    const status = $('#platform-sync-' + platform);
    if (syncedAt) {
      const time = platformTime.format(syncedAt * 1000);
      status.dataset.syncedAt = syncedAt;
      status.textContent = `${cached ? '上次同步' : '已同步'} ${time} · ${items.length} 条`;
    } else {
      delete status.dataset.syncedAt;
      status.textContent = '';
    }
  }

  function showPlatformSnapshots(profile, snapshots) {
    if (displayedPlatformProfile !== profile) {
      for (const site of SNAPSHOT_PLATFORMS) {
        $('#platform-' + site).replaceChildren();
        const status = $('#platform-sync-' + site);
        delete status.dataset.syncedAt;
        status.textContent = '';
      }
    }
    displayedPlatformProfile = profile;
    for (const site of SNAPSHOT_PLATFORMS) {
      const snapshot = snapshots[site];
      if (snapshot) showPlatformItems(site, snapshot, true);
    }
  }

  async function syncPlatformProfile(profile, cachedProfile) {
    if (!profile || platformProfile.value !== profile) return;
    if (profile !== cachedProfile) {
      const data = await api('/api/opencli/snapshot?' + new URLSearchParams({ profile })).catch(() => null);
      if (platformProfile.value !== profile) return;
      showPlatformSnapshots(profile, data?.snapshots || {});
    }
    await Promise.all(SNAPSHOT_PLATFORMS.map((site) => loadPlatformItems(site, profile)));
  }

  function syncPlatformData() {
    if (platformSync) return platformSync;
    const check = $('#platform-check');
    check.disabled = true;
    platformSync = (async () => {
      const previous = platformProfile.value || store.get('platform-profile', '');
      const query = previous ? '?' + new URLSearchParams({ profile: previous }) : '';
      const cached = await api('/api/opencli/snapshot' + query).catch(() => null);
      if (cached && (!platformProfile.value || platformProfile.value === cached.profile)) {
        showPlatformSnapshots(cached.profile || '', cached.snapshots);
      }
      if (cached?.snapshots.weixin && !$('#platform-sync-weixin').dataset.syncedAt) {
        showPlatformItems('weixin', cached.snapshots.weixin, true);
      }
      if (cached && !cached.weixin_configured) {
        $('#platform-sync-weixin').textContent = '连接公众号 API 后会自动更新草稿箱。';
      }
      const bridge = refreshPlatformBridge().then(() => syncPlatformProfile(platformProfile.value, cached?.profile));
      const weixin = cached?.weixin_configured ? loadPlatformItems('weixin') : Promise.resolve();
      await Promise.all([bridge, weixin]);
    })().finally(() => {
      check.disabled = false;
      platformSync = null;
    });
    return platformSync;
  }

  async function loadPlatformItems(platform, selectedProfile) {
    const status = $('#platform-sync-' + platform);
    const button = $(`#view-platforms [data-platform="${platform}"]`);
    const current = Symbol();
    platformReads.set(platform, current);
    button.disabled = true;
    status.textContent = '正在读取…';
    let profile;
    const canRender = () => platformReads.get(platform) === current && (!profile || profile === platformProfile.value);
    try {
      if (platform !== 'weixin') profile = selectedProfile || await connectedPlatformProfile();
      if (profile && canRender() && displayedPlatformProfile !== profile) showPlatformSnapshots(profile, {});
      const query = new URLSearchParams({ platform });
      if (profile) query.set('profile', profile);
      const result = await api('/api/opencli?' + query);
      if (canRender()) showPlatformItems(platform, result);
      return `${PLATFORM_NAMES[platform]} ${result.total ?? result.items.length} 条`;
    } catch (e) {
      if (canRender()) {
        const time = Number(status.dataset.syncedAt);
        status.textContent = time ? `上次同步 ${platformTime.format(time * 1000)}。 ${e.message}` : e.message;
      }
      notePlatformError(e, profile);
      return `${PLATFORM_NAMES[platform]} · ${e.message}`;
    } finally {
      if (platformReads.get(platform) === current) {
        button.disabled = false;
        platformReads.delete(platform);
      }
    }
  }

  $$('#view-platforms [data-platform]').forEach((button) => button.addEventListener('click', () => {
    loadPlatformItems(button.dataset.platform);
  }));

  $('#weixin-connect').addEventListener('click', () => {
    showModal(`<h3>连接公众号 API</h3>
      <form id="weixin-api-form" class="platform-form" autocomplete="off">
        <p class="note">请用公众号管理员微信登录微信开发者平台，进入「我的业务与服务 → 公众号」，选中你的公众号，在「基础信息」找 AppID 和开发密钥。 <a href="https://developers.weixin.qq.com/platform/" target="_blank" rel="noopener noreferrer">打开微信开发者平台</a></p>
        <p class="note">已有 AppSecret 可以直接填。若页面只显示「重置」，请先确认旧密钥是否还有别的工具在用。</p>
        <p class="note">凭据会发送给微信官方接口验证，验证成功后由当前 Windows 用户加密保存在本机。</p>
        <label>AppID<input name="appid" class="field" maxlength="18" required></label>
        <label>AppSecret<input type="password" name="secret" class="field" maxlength="32" required></label>
        <p id="weixin-api-status" class="note" role="status" hidden></p>
        <div class="modal-actions">
          <button type="button" class="btn ghost" data-close>关闭</button>
          <button type="submit" class="btn primary">连接并读取</button>
        </div>
      </form>`);
    const form = $('#weixin-api-form');
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const button = $('button[type="submit"]', form);
      const status = $('#weixin-api-status', form);
      button.disabled = true;
      status.hidden = false;
      status.textContent = '正在验证凭据并读取草稿…';
      try {
        const { appid, secret } = form.elements;
        const result = await api('/api/opencli/weixin/connect', { appid: appid.value.trim(), secret: secret.value.trim() });
        showPlatformItems('weixin', result);
        form.reset();
        if (form.isConnected) closeModal();
      } catch (e) {
        status.textContent = e.message;
      } finally {
        button.disabled = false;
      }
    });
  });

  function openPlatformComposer(platform) {
    const isDouyin = platform === 'douyin';
    const isWeixin = platform === 'weixin';
    const isXhs = platform === 'xiaohongshu';
    const titleLimit = isDouyin ? 30 : isWeixin ? 64 : 20;
    const media = isXhs
      ? '<label>配图（1 至 9 张）<input name="images" class="field" type="file" accept=".jpg,.jpeg,.png,.gif,.webp" multiple required></label>'
      : '<label>封面（可选）<input name="cover" class="field" type="file" accept=".jpg,.jpeg,.png"></label>';
    showModal(`<h3>${PLATFORM_NAMES[platform]}${isDouyin ? '视频' : '图文'}</h3>
      <form class="platform-form" id="platform-compose">
        <label>标题<input class="field" name="title" maxlength="${titleLimit}" required></label>
        <label>${isDouyin ? '文案（可加 #话题）' : '正文'}<textarea class="field" name="content" rows="5" maxlength="${isWeixin ? 12000 : 1000}" ${isDouyin ? '' : 'required'}></textarea></label>
        ${isDouyin ? '<label>视频<input name="video" class="field" type="file" accept=".mp4,.mov" required></label>' : ''}
        ${media}
        ${isXhs ? '<label>话题（用逗号分隔）<input name="topics" class="field" maxlength="200"></label>' : ''}
        ${isDouyin ? '<label>可见范围<select class="field" name="visibility"><option value="public">公开</option><option value="friends">好友可见</option><option value="private">仅自己可见</option></select></label>' : ''}
        <label>操作<select class="field" name="operation"><option value="draft">保存到平台草稿箱</option>
          ${isDouyin ? '<option value="schedule">定时发布</option>' : isXhs ? '<option value="publish">提交发布</option>' : ''}</select></label>
        ${isDouyin ? '<label id="platform-schedule" hidden>发布时间（北京时间，2 小时至 14 天后）<input type="datetime-local" name="schedule" class="field" disabled></label>' : ''}
        ${isWeixin ? '<p class="note">图文会保存到当前公众号草稿箱，发布在公众号后台完成。</p>' : ''}
        <label id="platform-confirm" class="platform-confirm" hidden><input type="checkbox" name="confirm" disabled> 我已核对当前账号、内容和发布设置</label>
        <p class="note" role="status" id="platform-compose-status" hidden></p>
        <div class="modal-actions"><button type="button" class="btn ghost" data-close>关闭</button>
          <button type="button" class="btn ghost" id="platform-preview">预检表单</button>
          <button type="submit" class="btn primary">保存草稿</button></div>
      </form>`, { wide: true });
    const form = $('#platform-compose');
    const fields = form.elements;
    const submitButton = $('button[type=submit]', form);
    const composeStatus = $('#platform-compose-status', form);
    const previewButton = $('#platform-preview', form);

    function composePayload() {
      const files = [
        ...Array.from(fields.video?.files || [], (file) => ({ file, kind: 'video' })),
        ...Array.from(fields.cover?.files || [], (file) => ({ file, kind: 'cover' })),
        ...Array.from(fields.images?.files || [], (file) => ({ file, kind: 'image' })),
      ];
      const metadata = {
        platform, operation: fields.operation.value, title: fields.title.value, content: fields.content.value,
        confirmed: fields.operation.value === 'draft' || fields.confirm.checked,
        visibility: fields.visibility?.value, schedule: fields.schedule?.value, topics: fields.topics?.value,
        files: files.map(({ file, kind }) => ({ kind, size: file.size, ext: /\.[^.]+$/.exec(file.name)?.[0].toLowerCase() || '' })),
      };
      return { metadata, files };
    }

    previewButton.addEventListener('click', async () => {
      if (platformSubmitting) return;
      const { metadata } = composePayload();
      previewButton.disabled = true;
      composeStatus.hidden = false;
      composeStatus.textContent = '正在预检…';
      try {
        metadata.profile = await connectedPlatformProfile();
        const { message } = await api('/api/opencli/preview', metadata);
        composeStatus.textContent = message;
      } catch (e) {
        composeStatus.textContent = e.message;
      } finally {
        previewButton.disabled = false;
      }
    });

    fields.operation.addEventListener('change', () => {
      const operation = fields.operation.value;
      const external = operation !== 'draft';
      const schedule = operation === 'schedule';
      if (isDouyin) {
        $('#platform-schedule').hidden = !schedule;
        fields.schedule.disabled = !schedule;
        fields.schedule.required = schedule;
      }
      $('#platform-confirm').hidden = !external;
      fields.confirm.disabled = !external;
      fields.confirm.required = external;
      fields.confirm.checked = false;
      submitButton.textContent = schedule ? '确认定时发布' : external ? '确认提交发布' : '保存草稿';
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (platformSubmitting || submitButton.disabled) return;
      const status = composeStatus;
      const receipt = $('#submission-' + platform);
      let submitted = false;
      platformSubmitting = true;
      submitButton.disabled = true;
      const { metadata, files } = composePayload();
      try {
        status.hidden = false;
        status.textContent = '正在检查浏览器…';
        if (files.length > 9) throw new Error('小红书图文最多可添加 9 张图片。');
        if (files.some(({ file, kind }) => !file.size || file.size > 1024 * 1024 * (kind === 'video' ? 1024 : 32))) {
          throw new Error('素材不能为空。单个视频最多 1 GB，单张图片最多 32 MB。');
        }
        metadata.profile = await connectedPlatformProfile();
        const header = new TextEncoder().encode(JSON.stringify(metadata));
        const size = new Uint8Array(4);
        new DataView(size.buffer).setUint32(0, header.length);
        receipt.hidden = false;
        receipt.textContent = status.textContent = '正在上传并等待平台回执，请保持浏览器打开。';
        const result = await api('/api/opencli/submit', new Blob([size, header, ...files.map(({ file }) => file)]));
        submitted = true;
        receipt.textContent = status.textContent = result.message;
        if (safeUrl(result.url)) {
          const link = document.createElement('a');
          link.href = result.url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          link.textContent = '查看作品';
          receipt.append(' ', link);
        }
      } catch (e) {
        receipt.hidden = false;
        receipt.textContent = status.textContent = e.message;
        notePlatformError(e, metadata.profile);
      } finally {
        platformSubmitting = false;
        submitButton.disabled = submitted;
      }
    });
  }

  $$('#view-platforms [data-compose]').forEach((button) => button.addEventListener('click', () => {
    if (platformSubmitting) toast('正在处理上一条投稿，请等待平台回执。');
    else openPlatformComposer(button.dataset.compose);
  }));

  function showPage() {
    selectBoardPlatform();
    if (tab() === 'platforms') syncPlatformData();
  }

  async function refreshPage(manual = false) {
    if (tab() === 'platforms') {
      await syncPlatformData();
      return true;
    }
    if (manual && tab() === 'comments' && xhsActive()) {
      $('#xhs-sync').click();
      return true;
    }
    if (!onPlatformBoard()) {
      if (!xhsActive()) return false;
      if (manual) {
        await loadBoardPlatform(true);
        showTab(tab());
      }
      return true;
    }
    if (boardSite !== 'douyin') {
      await loadBoardPlatform(true);
      if (!manual && xhsActive() && !xhsError) await api('/api/xhs/sync', {incremental:true}).catch(error => toast(error.message, 'bad'));
      return true;
    }
    if (!state()?.demo) syncBoardWorks(manual).catch((error) => toast(error.message, 'bad'));
    return false;
  }

  function startAutoRefresh() {
    setInterval(() => { if (!document.hidden) refreshPage(); }, SYNC_INTERVAL);
  }

  return { showPage, gotoXhsFilter, startAutoRefresh, refreshPage, xhsActive, boardData: () => boardData, boardError: () => xhsError, useDouyinComments, gotoXhsComment };
}
