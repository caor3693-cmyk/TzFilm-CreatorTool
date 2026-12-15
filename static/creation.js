'use strict';

window.Creation = (() => {
  const root = $('#creation'), content = $('#creation-content'), reviews = $('#creation-reviews');
  const refs = $('#research-references');
  const safe = value => esc(tx(value));
  const when = stamp => new Date(stamp * 1000).toLocaleString('zh-CN', {dateStyle:'short', timeStyle:'short'});
  const button = (action, label) => `<button type="button" class="btn ghost sm" data-board="${action}">${label}</button>`;
  const back = button('home', '← 返回选题');
  let data, loading, version = 0, mode, request = 0;

  function leave() {
    version++;
    if (mode === 'published') window.WorkReview?.unmount();
    mode = null;
    root.hidden = true;
    refs.hidden = false;
    content.replaceChildren();
    reviews.replaceChildren();
    loading = data = null;
  }

  function page(next) {
    if (mode === 'published') window.WorkReview?.unmount();
    mode = next;
    request++;
    refs.hidden = next !== 'refs';
    reviews.hidden = next !== 'published';
    content.replaceChildren();
    $$('.creation-bar button', root).forEach(btn => btn.classList.toggle('on', btn.dataset.board === next));
    renderPageSub();
  }

  function enter() {
    leave();
    if (platformViews.xhsActive()) return;
    root.hidden = false;
    page('home');
    const current = version;
    loading = api('/api/creation', {action:'check'}).then(result => {
      if (current !== version) return;
      data = result;
      if (mode === 'home') home();
    }).catch(error => {
      if (current !== version) return;
      page('refs');
      content.textContent = error.status === 404 ? '请重启看台启用创作卡片。原参考库仍可用。' : error.message;
    });
  }

  async function save(params) {
    const current = data;
    const result = await api('/api/creation', {...params, scope:current.scope});
    if (current === data) {
      current.cards = result.cards;
      $('#creation-count').textContent = pendingRows().length || '';
    }
    return current === data && current.cards.find(row => row.id === result.id);
  }

  const queued = row => ['pending','writing'].includes(row.stage);
  const expired = row => row.expires && row.expires * 1000 <= Date.now();
  function pendingRows() {
    return data.cards.filter(queued).sort((left, right) => (left.queuedAt || 0) - (right.queuedAt || 0));
  }

  function tile(row) {
    const selected = queued(row);
    const status = selected ? '✓ 待写稿' : row.expires ? '限时 · ' + when(row.expires) + ' 前' : Object.values(row.sources)[0].kind;
    const hint = row.reason === row.title ? row.goal : row.reason;
    return `<div class="topic-tile lk-tilt${selected ? ' selected' : ''}" data-tilt="3">
      <button class="creation-card" data-toggle="${row.id}" aria-pressed="${selected}">
        <span class="creation-status">${status}</span><span class="creation-title">${safe(row.title)}</span>
        <span class="creation-hint">${safe(hint)}</span>
        <span class="creation-action">${selected ? '移回备选' : '＋ 加入待写稿'}</span>
      </button>
      <button class="topic-more" data-id="${row.id}" aria-label="管理选题：${safe(row.title)}" title="编辑、补充参考或关联作品">···</button></div>`;
  }

  function home(pending=false) {
    page(pending ? 'pending' : 'home');
    const cards = data.cards, waiting = pendingRows();
    $('#creation-count').textContent = waiting.length || '';
    const grid = rows => `<div class="creation-grid topic-grid">${rows.map(tile).join('')}</div>`;
    if (pending) {
      content.innerHTML = waiting.length ? grid(waiting) : '<p>还没选题。点「我的选题」里的卡片就能加入。</p>';
      return;
    }
    const options = cards.filter(row => queued(row) || (row.stage === 'option' && !row.expires));
    const hot = cards.filter(row => row.stage === 'option' && row.expires && !expired(row));
    const hidden = cards.filter(row => row.stage === 'ignored' || (row.stage === 'option' && expired(row)));
    content.innerHTML = (options.length ? grid(options) : '<p>记个想法，或从本机留言里挑一个问题。</p>') +
      (hot.length ? '<h3>有时效</h3>' + grid(hot) : '') + `<div class="creation-tools">${button('leads','从留言、雷达和收藏里选')}</div>` +
      (hidden.length ? `<details><summary>已忽略和已过期</summary>${hidden.map(row => `<button class="link" data-id="${row.id}">${safe(row.title)}</button>`).join('')}</details>` : '');
  }

  async function toggle(btn) {
    const row = data.cards.find(card => card.id === btn.dataset.toggle);
    if (!row || btn.disabled) return;
    const removing = queued(row);
    btn.disabled = true;
    try {
      const saved = await save({action:removing ? 'unqueue' : 'queue', id:row.id, rev:row.rev});
      if (!saved || !btn.isConnected) return;
      const focus = btn.matches(':focus-visible');
      const pending = mode === 'pending';
      const next = pending ? pendingRows()[0]?.id : row.id;
      if (pending || row.expires) home(pending);
      else btn.closest('.topic-tile').outerHTML = tile(saved);
      if (focus) ($(`[data-toggle="${next}"]`, content) || $('[data-board="home"]', root)).focus({preventScroll:true});
      toast(removing ? '已移回备选' : '已加入待写稿');
    } catch (error) { btn.disabled = false; toast(error.message); }
  }

  function published() {
    page('published');
    const linked = data.cards.filter(row => row.stage === 'published');
    if (linked.length) content.innerHTML = `<details><summary>已关联的选题</summary>${linked.map(row => `<button class="link" data-id="${row.id}">${safe(row.title)} · ${when(row.published)}</button>`).join('')}</details>`;
    if (!window.WorkReview) { reviews.textContent = '复盘模块尚未启用。'; return; }
    const current = data;
    window.WorkReview.mount(reviews, {onAdopt: async ({title, reason, itemId, metric}) => {
      if (current !== data) throw new Error('请重新打开复盘。');
      await save({action:'review', title, reason, itemId, metric});
    }});
  }

  function field(name, label, value='', required=false) {
    return `<label>${label}<input class="field" name="${name}" maxlength="${name === 'title' ? 120 : 300}" value="${esc(value)}" ${required ? 'required' : ''}></label>`;
  }

  function detail(row) {
    page('detail');
    const sources = Object.values(row?.sources || {});
    const evidence = `<details><summary>查看依据</summary>${sources.map(item => `<p>${item.kind} · ${safe(item.text)}<br><small>${esc(item.work)} ${esc(item.ref.split(':').slice(0,2).join(':'))}</small></p>`).join('')}</details>`;
    if (row?.stage === 'published') {
      content.innerHTML = `${button('published','← 已发布')}<article class="panel"><h3>${safe(row.title)}</h3><p>${safe(row.goal)} ${safe(row.metric)}</p><p>${safe(row.publishedTitle)} · ${esc(row.itemId)} · ${when(row.published)}</p>${evidence}</article>`;
      return;
    }
    const waiting = row && queued(row);
    const goal = row && (row.goal || (row.key.startsWith('order:') ? '观众能根据本章错题，决定接着做强化还是先学下一章。'
      : row.key.startsWith('extra:') ? '观众能判断自己该再开一本，还是先把手上的错题弄懂。' : `看完能回答：${row.title}`));
    const works = data.works.filter(work => !data.cards.some(card => card.itemId === work.item_id));
    content.innerHTML = `${back}<form class="panel creation-editor">
      ${field('title', row ? '标题' : '观众正在纠结什么？', row?.title, true)}
      ${row ? field('reason','为什么值得拍',row.reason) + field('goal','这条想验证什么',goal) + field('metric','判断标准（可选）',row.metric) : ''}
      <div class="creation-tools"><button class="btn primary" value="${waiting ? row.stage : 'option'}">${row ? '保存修改' : '放入备选'}</button>
      ${row ? button('copy','复制写稿材料') + '<button class="link" value="ignored">忽略</button>' : ''}</div>
      ${row ? evidence + button('leads','补充参考') + `<details><summary>关联已发布作品</summary>${works.length ? `<select name="itemId" aria-label="选择已发布作品"><option value="">请核对发布时间、标题和编号</option>${works.map(work => `<option value="${esc(work.item_id)}">${when(work.published)} · ${safe(work.title)} · ${esc(work.item_id)}</option>`).join('')}</select><button class="btn ghost sm" value="published">确认关联</button>` : '暂无可关联的已发布作品，请先核对账号和目录。'}</details>` : ''}
      </form>`;
    const form = $('form', content);
    if (row) form.dataset.id = row.id;
    if (!row) form.elements.title.focus();
    form.onsubmit = async event => {
      event.preventDefault();
      const stage = event.submitter?.value || 'option';
      const fields = Object.fromEntries(new FormData(form));
      if (stage === 'published' && !fields.itemId) return toast('先选一条已发布作品');
      try {
        const saved = await save({...fields, action:row ? 'save' : 'manual', id:row?.id, rev:row?.rev, stage});
        if (!saved || !form.isConnected) return;
        if (stage === 'published') published();
        else home();
        toast(stage === 'published' ? '已关联，没有发片' : '已保存到本机');
      } catch (error) { toast(error.message); }
    };
    const copy = $('[data-board="copy"]', form);
    if (copy) copy.onclick = async () => {
      const fields = new FormData(form);
      const brief = [`选题 ${row.id}`, ...['title','reason','goal','metric'].map(key => fields.get(key)), ...sources.map(item => `${item.kind}：${item.text} ${item.work}`)];
      try { await navigator.clipboard.writeText(brief.filter(Boolean).join('\n')); toast('已复制，可交给写稿助手'); }
      catch { toast('请允许浏览器复制材料'); }
    };
  }

  async function leads(vid, target) {
    await loading;
    if (!data) return;
    page('leads');
    const options = data.cards.filter(row => row.stage === 'option' || queued(row));
    content.innerHTML = `${back}<div class="panel creation-editor"><label>用于哪条选题<select id="creation-target"><option value="">按问题匹配，没有就新建</option>${options.map(row => `<option value="${row.id}" ${target === row.id ? 'selected' : ''}>${safe(row.title)}</option>`).join('')}</select></label>
      ${vid ? '' : '<form class="creation-tools"><input class="field" placeholder="搜索本机资料" maxlength="60"><select aria-label="资料类型"><option value="">全部</option><option>留言</option><option>雷达</option><option>报告</option><option>收藏</option></select><button class="btn ghost">查找</button></form>'}<div id="creation-list"></div></div>`;
    const list = $('#creation-list');
    async function search(event) {
      event?.preventDefault();
      const serial = ++request, term = $('input', content)?.value.trim() || '', kind = $('form select', content)?.value;
      try {
        const result = await api('/api/creation?sources=1&search=' + encodeURIComponent(term));
        if (serial !== request || result.scope !== data?.scope) return;
        const rows = result.sources.filter(item => vid ? item.ref === 'work:' + vid : !kind || item.kind === kind);
        list.innerHTML = rows.length ? rows.map((item, index) => `<button class="link" data-index="${index}">${item.kind} · ${safe(item.text)}</button>`).join('') : '没有匹配的本机资料。';
        list.onclick = async event => {
          const source = rows[event.target.dataset.index];
          if (!source) return;
          try {
            const card = await save({action:'attach', id:$('#creation-target').value, ref:source.ref, search:term});
            if (card && list.isConnected) { home(); toast('已保存参考'); }
          } catch (error) { toast(error.message); }
        };
      } catch (error) { list.textContent = error.message; }
    }
    if (!vid) $('form', content).onsubmit = search;
    await search();
  }

  root.addEventListener('click', async event => {
    const btn = event.target.closest('button[data-board],button[data-id],button[data-toggle]');
    if (!btn || reviews.contains(btn)) return;
    const action = btn.dataset.board;
    if (action === 'refs') return setRView('results');
    await loading;
    if (!data) return enter();
    if (btn.dataset.toggle) return toggle(btn);
    if (btn.dataset.id) detail(data.cards.find(row => row.id === btn.dataset.id));
    if (action === 'home' || action === 'pending') home(action === 'pending');
    if (action === 'published') published();
    if (action === 'new') detail();
    if (action === 'leads') {
      const form = btn.closest('form');
      if (!form) return leads();
      if (!form.reportValidity()) return;
      const row = data.cards.find(card => card.id === form.dataset.id);
      if (Array.from(form.querySelectorAll('input')).some(input => input.value !== input.defaultValue)) {
        try {
          await save({...Object.fromEntries(new FormData(form)), action:'save', id:row.id, rev:row.rev, stage:row.stage});
          if (!form.isConnected) return;
        } catch (error) { return toast(error.message); }
      }
      leads(null, row.id);
    }
  });
  if (TAB === 'research') enter();
  return {enter, leave, references:() => page('refs'), attach:leads};
})();
