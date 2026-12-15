'use strict';

/* The account connection, platform views, and write-confirmation forms share this state. */
function createPlatformViews({
  $, $$, api, store, toast, esc, fmtInt, fmtTime, safeUrl, nk, tx, showModal, closeModal,
  state, tab, showTab, switchTab, loadState, gotoComment,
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

  let xhsError = '';
  async function loadXhsBoard(gen) {
    const data = await api('/api/xhs/board');
    if (!xhsActive() || gen !== boardRead) return;
    boardData = data;
    renderCoverage();
    window.dispatchEvent(new Event('xhs-board-ready'));
  }
  function renderCoverage() {
    const el = $('#xhs-coverage'), c = boardData?.coverage;
    el.hidden = !xhsActive() || !c || !['overview','brief','mine'].includes(tab());
    if (el.hidden) return;
    const sync = boardData.sync || {};
    const errors = Object.keys(sync.errors || {}).length;
    const parts = ['目录 ' + (boardData.poll.last_any ? fmtTime(boardData.poll.last_any) : '未读取'),
      '评论 ' + c.sampled + ' / ' + c.published + ' 篇已发布笔记',
      c.latest ? '最近采样 ' + fmtTime(c.latest) : '尚未同步评论'];
    if (c.scheduled) parts.push('另有 ' + c.scheduled + ' 篇定时发布');
    if (c.pending_zero) parts.push(c.pending_zero + ' 篇目录报零，保留已存评论待核对');
    if (c.stale) parts.push(c.stale + ' 篇已超过 24 小时');
    if (boardData.running) parts.push('正在同步 ' + (sync.done || 0) + ' / ' + (sync.total ?? '…'));
    else if (xhsError || sync.error || errors) parts.push(xhsError || sync.error || errors + ' 篇未完成，请到账号数据查看');
    else if (c.stale || c.sampled < c.published) parts.push('可到评论页全量刷新');
    el.classList.toggle('warn', Boolean(c.pending_zero || c.stale || c.sampled < c.published || errors || sync.error || xhsError));
    el.textContent = parts.join(' · ');
  }
  async function syncComments(gen, manual, incremental) {
    if (gen !== boardRead || !xhsActive() || !boardData?.profile) return;
    const result = await api('/api/xhs/sync', {profile:boardData.profile, manual, incremental});
    if (gen !== boardRead || !xhsActive()) return;
    if (manual) toast(result.started ? (incremental ? '已开始核对有变化和过期的笔记评论' : '已开始同步全部已发布笔记的评论') : result.message);
    await loadXhsBoard(gen);
  }
  const onPlatformBoard = () => tab() === 'brief' || tab() === 'overview';
  const xhsActive = () => boardSite === 'xiaohongshu' && !state()?.demo;
  const fresh = (ts) => Date.now() - (ts || 0) * 1000 < SYNC_INTERVAL;

  let hideAsk = store.get('hide-question-card', '1') === '1';
  function renderAskToggle() {
    document.documentElement.toggleAttribute('data-hide-ask', hideAsk && !state()?.demo);
    const button = $('#ask-card-toggle');
    button.hidden = tab() !== 'brief' || boardSite === 'weixin' || state()?.demo;
    button.textContent = hideAsk ? '显示提问卡' : '隐藏提问卡';
  }
  $('#ask-card-toggle').onclick = () => { hideAsk = !hideAsk; store.set('hide-question-card', hideAsk ? '1' : '0'); renderAskToggle(); };
  let boardWorksRead;
  function syncBoardWorks(force = false) {
    if (boardWorksRead) return boardWorksRead;
    boardWorksRead = (async () => {
      const cached = await api('/api/opencli/snapshot');
      const profile = cached.profiles ? cached.profiles.douyin : cached.profile;
      if (!profile || (!force && fresh(cached.snapshots.douyin?.synced_at))) return;
      await api('/api/opencli?' + new URLSearchParams({ platform: 'douyin', profile }));
      await loadState();
    })().finally(() => { boardWorksRead = null; });
    return boardWorksRead;
  }

  function selectBoardPlatform() {
    renderAskToggle();
    renderCoverage();
    const destination = xhsActive() && tab() === 'overview' ? $('#xhs-history-stats') : $('#board-other');
    const stats = $('#board-note-stats');
    if (stats.parentElement !== destination) destination.prepend(stats);
    const context = !onPlatformBoard() && tab() !== 'platforms';
    const active = (onPlatformBoard() || context) && !state()?.demo;
    $('#board-platforms [data-site="weixin"]').hidden = context;
    $('#board-platforms').hidden = !active;
    const other = active && onPlatformBoard() && boardSite !== 'douyin';
    document.documentElement.toggleAttribute('data-board-other', other && !xhsActive());
    document.documentElement.toggleAttribute('data-xhs', xhsActive());
    $('#board-other').hidden = !other || xhsActive();
    $$('#board-platforms button').forEach((button) => {
      const on = button.dataset.site === (context && boardSite === 'weixin' ? 'douyin' : boardSite);
      button.classList.toggle('on', on);
      button.setAttribute('aria-pressed', String(on));
    });
    ++boardRead;
    if (other) loadBoardPlatform(false, false);
    else if (xhsActive() && !boardData) loadXhsBoard(boardRead).catch(error => toast(error.message, 'bad'));
    else if (active && onPlatformBoard()) syncBoardWorks().catch((error) => toast(error.message, 'bad'));
  }

  async function loadBoardPlatform(force = false, manual = false) {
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
      if (!force && snap && (site !== 'xiaohongshu' || snap.account) && fresh(site === 'weixin' ? snap.overview_at : snap.synced_at)) {
        const c = boardData?.coverage;
        if (site === 'xiaohongshu' && c && (c.pending_zero || c.stale || c.sampled < c.published)) await syncComments(gen, false, true);
        return;
      }
      const query = new URLSearchParams({ platform: site });
      if (site === 'weixin') query.set('overview', '1');
      if (site !== 'weixin') query.set('profile', cached.profiles?.[site] || cached.profile || await connectedPlatformProfile());
      draw(await api('/api/opencli?' + query));
      if (site === 'xiaohongshu' && gen === boardRead) {
        xhsError = '';
        await loadXhsBoard(gen);
        await syncComments(gen, manual, true);
      }
    } catch (error) {
      if (gen === boardRead) {
        status.textContent = (list.childElementCount ? status.textContent + ' · ' : '') + error.message;
        if (site === 'xiaohongshu') { xhsError = error.message; renderCoverage(); window.dispatchEvent(new Event('xhs-board-ready')); }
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
      boardData = null; xhsError = '';
      document.dispatchEvent(new CustomEvent('creator-platform', {detail: site}));
    }
    store.set('board-site', site);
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
        const visible = {...cached.snapshots};
        for (const site of SNAPSHOT_PLATFORMS) {
          if (cached.profiles && cached.profiles[site] !== cached.profile) delete visible[site];
        }
        showPlatformSnapshots(cached.profile || '', visible);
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
          <button type="button" class="btn ghost" id="platform-verify" hidden>已核对后台，确认未提交</button>
          <button type="button" class="btn ghost" id="platform-preview">预检表单</button>
          <button type="submit" class="btn primary">保存草稿</button></div>
      </form>`, { wide: true });
    const form = $('#platform-compose');
    const fields = form.elements;
    const submitButton = $('button[type=submit]', form);
    const composeStatus = $('#platform-compose-status', form);
    const previewButton = $('#platform-preview', form);
    const verify = $('#platform-verify', form);
    let pending = false, retryOf;
    verify.onclick = () => {
      if (!pending || platformSubmitting) return;
      pending = false;
      verify.hidden = true;
      submitButton.disabled = false;
      composeStatus.textContent = '请重新核对投稿内容和发布设置，再确认提交。';
    };
    form.addEventListener('input', event => {
      if (event.target !== fields.confirm) {
        fields.confirm.checked = false;
        retryOf = undefined;
      }
    });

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
      if (platformSubmitting || pending || submitButton.disabled) return;
      const status = composeStatus;
      const receipt = $('#submission-' + platform);
      let submitted = false, dispatched = false;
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
        if (retryOf) metadata.retry_of = retryOf;
        const header = new TextEncoder().encode(JSON.stringify(metadata));
        const size = new Uint8Array(4);
        new DataView(size.buffer).setUint32(0, header.length);
        receipt.hidden = false;
        receipt.textContent = status.textContent = '正在上传并等待平台回执，请保持浏览器打开。';
        dispatched = true;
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
        pending = dispatched && (e.reason === 'receipt_unknown' || !e.status || e.status >= 500 && e.status !== 503);
        retryOf = e.retryOf;
        verify.hidden = !pending;
        fields.confirm.checked = false;
        receipt.textContent = status.textContent = pending
          ? e.message + ' 请先核对平台后台。已成功请关闭本窗口。' : e.message;
        notePlatformError(e, metadata.profile);
      } finally {
        platformSubmitting = false;
        submitButton.disabled = submitted || pending;
      }
    });
  }

  $$('#view-platforms [data-compose]').forEach((button) => button.addEventListener('click', () => {
    if (platformSubmitting) toast('正在处理上一条投稿，请等待平台回执。');
    else openPlatformComposer(button.dataset.compose);
  }));

  $('#main').addEventListener('click', event => {
    const button = event.target.closest('[data-xnote]');
    if (!button) return;
    setBoardSite('xiaohongshu');
    gotoComment(button.dataset.xnote);
  });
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
      try {
        const gen = boardRead;
        if (!boardData) await loadXhsBoard(gen);
        if (!boardData?.profile) toast('请先在平台接入中选择浏览器。', 'bad');
        else await syncComments(gen, true, false);
      } catch (error) { toast(error.message, 'bad'); }
      return true;
    }
    if (!onPlatformBoard()) {
      if (!xhsActive()) return false;
      if (manual) {
        await loadBoardPlatform(true, manual);
        showTab(tab());
      }
      return true;
    }
    if (boardSite !== 'douyin') {
      await loadBoardPlatform(true, manual);
      return true;
    }
    if (!state()?.demo) syncBoardWorks(manual).catch((error) => toast(error.message, 'bad'));
    return false;
  }

  function writeComment(action, body) {
    if (action === 'followup') return api('/api/xhs/follow', {item:body.item, cid:body.cid, on:!body.remove && !body.done, profile:boardData?.profile});
    return api('/api/xhs/' + (action === 'refresh' ? 'sync' : action), {...body, profile:boardData?.profile});
  }
  function startAutoRefresh() {
    setInterval(() => { if (!document.hidden) refreshPage(); }, SYNC_INTERVAL);
  }

  return { showPage, writeComment, startAutoRefresh, refreshPage, xhsActive, reloadBoard: () => loadXhsBoard(boardRead), boardData: () => boardData, boardError: () => xhsError };
}
