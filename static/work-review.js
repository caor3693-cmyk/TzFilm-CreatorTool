window.WorkReview = (() => {
  const route = '/api/work-review';
  const show = value => value ?? '缺项';
  const date = stamp => stamp ? new Date(stamp * 1000).toLocaleString('zh-CN', {hour12: false}) : '时间缺失';
  const stage = hours => hours === 168 ? '7 天' : hours + ' 小时';
  let root, generation = 0;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function button(text, click, style = '') {
    const node = element('button', text, style);
    node.type = 'button';
    node.onclick = click;
    return node;
  }

  function evidence(work, data) {
    const section = element('details');
    section.append(element('summary', '查看依据与匿名留言'));
    const line = text => section.append(element('p', text));
    line('发布于 ' + date(work.published) + ' · 抖音 ' + work.itemId);
    line('取到期后 2 小时内首次成功同步。评论接口另取前后 1 小时内最近记录，不补入目录。');
    for (const point of work.points) {
      const sample = point.sample;
      section.append(element('h4', stage(point.hours) + ' · ' + point.state));
      if (sample) {
        line(date(sample.ts) + ' · ' + work.metric + ' ' + show(point.value));
        line(['播放', '赞', '收藏', '转发', '目录评论'].map((name, index) =>
          name + ' ' + show(sample[['plays', 'likes', 'saves', 'shares', 'comments'][index]])).join(' · '));
      }
      line(point.history ? '评论接口 ' + point.history.total + ' · ' + date(point.history.ts) : '暂无同期评论接口记录');
    }
    const [first, next] = work.points;
    if (first.value != null && next.value != null) line('24 → 72 小时：' + first.value + ' → ' + next.value + '（' + work.metric + '）');
    section.append(element('h4', '最新留言 · 分开计数'));
    line('目录 ' + show(work.catalogue) + '（' + (data.demo ? '演示' : date(data.synced)) + '） · 接口 ' + show(work.api?.total) + (work.api ? '（' + date(work.api.ts) + '）' : ''));
    line('已收录观众一级留言 ' + show(work.messages) + ' · 已识别独立观众 ' + show(work.viewers) + ' · 本人回复 ' + show(work.replies));
    if (work.unknown) line(work.unknown + ' 条缺少用户编号，不计入独立人数。');
    for (const quote of work.quotes) section.append(element('blockquote', quote));
    if (work.goal === '经历') line('按采样时已收录的一级留言去重，用“怎么、为什么、如何”等筛选，可能误判或漏掉追问。');
    if (work.goal === '变现') line('未接入归因记录，咨询和成交均待核实。');
    section.append(element('h4', '同期对照 ' + work.peers.length + ' 条 · 中位数 ' + show(work.baseline)));
    line('按最近一次采样比较同账号、同类、时长相差不超过 25% 的更早作品。少于 3 条不判高低。');
    for (const peer of work.peers) line(peer.value + ' · ' + peer.title + ' · ' + date(peer.ts));
    line('可能原因：' + (work.peers.length >= 3 ? '题材需求或触达的观众不同，现有数据不能区分。' : '证据不足，暂不归因。') + '没有留存数据，无法判断流失位置。');
    return section;
  }

  function select(label, choices, current) {
    const field = element('label', label);
    const input = element('select');
    for (const [value, text] of choices) input.add(new Option(text, value, false, value === current));
    field.append(input);
    return {field, input};
  }

  function detail(work, data, options, back) {
    const panel = element('article', null, 'work-review');
    const home = button('← 已发布', back);
    const title = element('h2', work.title);
    const metric = '发布满 7 天，比较同类、相近时长作品的' + work.metric + '是否比本期提高';
    const status = element('p');
    status.setAttribute('role', 'status');
    const adopt = button('加入下期备选', async () => {
      adopt.disabled = true;
      status.textContent = '正在加入…';
      try {
        await options.onAdopt({itemId: work.itemId, title: work.title.slice(0, 60) + ' · ' + work.action,
          reason: work.hint + ' 下次只试：' + work.action, metric});
        status.textContent = '已加入下期备选';
      } catch (error) {
        status.textContent = error.message || '未加入，请重试';
        adopt.disabled = false;
      }
    }, 'wr-primary');
    adopt.disabled = typeof options.onAdopt !== 'function';
    panel.append(home, title, element('p', work.hint), element('h3', '下次试试：' + work.action),
      element('p', metric + '。'), adopt, status, evidence(work, data));
    const goal = select(work.manual ? '本期目标' : '本期目标（按标题初判）',
      ['待分类', '方法', '经历', '变现'].map(name => [name, name]), work.goal);
    const previous = select('本期试了哪条作品的建议？', [['', '不指定'], ...data.works
      .filter(other => other.published && other.published < work.published)
      .map(other => [other.itemId, other.title])], work.previous);
    const save = button('保存对照', async () => {
      const version = generation;
      save.disabled = true;
      try {
        await api(route, {itemId: work.itemId, goal: goal.input.value, previous: previous.input.value});
        if (version === generation && panel.isConnected) await mount(root, options, work.itemId);
      } catch (error) {
        save.disabled = false;
        status.textContent = error.message;
      }
    });
    panel.append(goal.field, previous.field, save);
    if (work.previous) panel.append(element('p', '上次试验：' + work.check));
    root.replaceChildren(panel);
    home.focus();
  }

  function unmount() {
    generation++;
    root?.replaceChildren();
    root = null;
  }

  async function mount(container, options = {}, selected) {
    unmount();
    root = container;
    const version = generation;
    root.textContent = '正在读取本机记录…';
    try {
      const data = await api(route);
      if (version !== generation) return;
      const grid = element('div', null, 'creation-grid');
      const notice = element('p', data.demo ? '演示数据' : (data.unauthorized ? '授权失效，仅展示历史记录 · ' : '') + '目录同步于 ' + date(data.synced), 'wr-note');
      if (!data.works.length) {
        root.textContent = data.message || '暂无已发布作品';
        return;
      }
      let openSelected;
      for (const work of data.works) {
        const card = button(null, () => detail(work, data, options, () => {
          root.replaceChildren(notice, grid);
          card.focus();
        }), 'creation-card lk-tilt');
        const last = work.points.filter(point => point.state !== '未到期').at(-1);
        const state = last ? stage(last.hours) + ' · ' + last.state : '追踪中';
        card.append(element('span', state, 'creation-status'), element('span', work.title, 'creation-title'),
          element('span', work.hint, 'creation-hint'), element('span', '下次试试：' + work.action, 'creation-action'));
        grid.append(card);
        if (work.itemId === selected) openSelected = card;
      }
      root.replaceChildren(notice, grid);
      openSelected?.click();
    } catch (error) {
      if (version === generation) root.replaceChildren(element('p', error.message), button('重试', () => mount(container, options)));
    }
  }

  return {mount, unmount};
})();
