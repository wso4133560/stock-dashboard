'use strict';
(() => {
  const mount = document.getElementById('signal-review');
  if (!mount) return;
  const days = [1, 5, 20];
  const labels = {
    q: ['关键词「', '」'], industry: ['申万行业 · ', ''], min_amount: ['成交额 ≥ ', ' 亿元'],
    min_price: ['价格 ≥ ', ' 元'], max_price: ['价格 ≤ ', ' 元'],
    min_snapshot_price: ['快照价 ≥ ', ' 元'], max_snapshot_price: ['快照价 ≤ ', ' 元'],
    min_change: ['涨跌幅 ≥ ', '%'], max_change: ['涨跌幅 ≤ ', '%'],
    min_excess: ['行业超额 ≥ ', ' 个百分点'], cutoff: ['盘中时点 ', ''],
    min_amount_ratio: ['同刻成交额 ≥ 前五日均额 × ', ''],
  };
  const phases = {pending:'待后续交易日收盘', calendar_unknown:'交易日历有缺口',
    retrospective:'次一交易日开盘后补录', mature:'已到期'};
  const reasons = {entry:'缺可用入选价或入选时无成交', close:'缺有效收盘价',
    industry:'入选时缺行业', peers:'行业有效样本不足 5 只'};
  function el(tag, content, className) {
    const node = document.createElement(tag);
    if (content != null) node.textContent = content;
    if (className) node.className = className;
    return node;
  }
  function button(label, action) {
    const btn = el('button', label, 'sr-button');
    btn.type = 'button';
    btn.onclick = action;
    return btn;
  }
  function option(value, label) {
    const item = el('option', label);
    item.value = value;
    return item;
  }
  function describe(filters) {
    return Object.entries(labels).filter(([key]) => filters[key] != null && filters[key] !== '')
      .map(([key, [start, end]]) => start + filters[key] + end).join('，');
  }
  const format = new Intl.NumberFormat('zh-CN');
  const n = value => format.format(value);
  const num = (value, suffix = '') => Number.isFinite(value) ? value.toFixed(2) + suffix : '—';
  const clock = value => value.replace('T', ' ').slice(0, 19);
  const runLabel = run => clock(run.recorded_at) + ' · ' + n(run.count) + ' 只 · ' + describe(run.filters);
  async function request(query = '', options = {}) {
    const res = await fetch('/api/screen-runs' + query, {cache:'no-store', ...options});
    const data = await res.json();
    if (!res.ok) throw Object.assign(Error(data.error || '本地服务读取失败'), {status:res.status});
    return data;
  }

  const fold = el('details', null, 'sr-fold');
  const head = el('summary', null, 'sr-summary');
  const total = el('span', '', 'sr-muted');
  head.append(el('strong', '筛选复盘'), total, el('i', null, 'sr-chevron'));
  const captureStatus = el('p', '', 'sr-capture');
  captureStatus.setAttribute('role', 'status');
  const body = el('div', null, 'sr-body'), history = el('div', null, 'sr-toolbar');
  const runSelect = el('select');
  runSelect.setAttribute('aria-label', '选择筛选记录');
  const refreshButton = button('刷新复盘', () => refresh());
  history.append(el('span', '筛选记录'), runSelect, refreshButton);
  const notice = el('p', '', 'sr-note');
  notice.setAttribute('role', 'status');
  const view = el('div');
  body.append(history, notice, view);
  fold.append(head, body);
  mount.append(fold, captureStatus);
  let selectedId = '', result = null, selectedHorizon = 1, runs = [], memberObserver;
  let listTicket = 0, detailTicket = 0, timer, active = null;
  const persisted = new Map();

  function render() {
    memberObserver?.disconnect();
    view.replaceChildren();
    if (!result) return;
    const data = result;
    const detailHeader = el('div', null, 'sr-meta');
    const unmatched = data.unknown_count == null ? null : data.pool_count - data.count - data.unknown_count;
    detailHeader.append(el('strong', describe(data.filters)), el('p',
      '入选行情 ' + clock(data.entry_at) + '（' + (data.entry_basis === 'snapshot' || !data.filters.cutoff ? '快照最新价' : '分钟收盘价') + '）'
      + '　·　留档 ' + clock(data.recorded_at) + '　·　北京时间'),
      el('p', '当时股票池 ' + n(data.pool_count) + ' 只　·　候选 ' + n(data.count) + ' 只　·　条件不符 '
        + (unmatched == null ? '未统计' : n(unmatched) + ' 只') + '　·　数据不足以判断 '
        + (data.unknown_count == null ? '未统计' : n(data.unknown_count) + ' 只')));
    const cards = el('div', null, 'sr-cards');
    for (const d of days) {
      const h = data.horizons[d], card = el('article', null, 'sr-card');
      const title = el('h3', '第 ' + d + ' 个交易日');
      title.append(el('small', h.target_date || '日期待确认'));
      const amount = el('strong', num(h.mean_excess_pp, ' 个百分点'), 'sr-excess');
      card.append(title, el('span', '平均行业超额', 'sr-muted'), amount,
        el('p', '平均涨跌幅 ' + num(h.mean_return_pct, '%') + '（' + n(h.return_count) + ' 只）'
          + ' · 跑赢行业 ' + num(h.outperform_rate, '%')),
        el('p', '期间最大回撤 ' + num(h.worst_drawdown_pct, '%') + '（完整路径 ' + n(h.drawdown_count) + ' 只）'),
        el('p', '行业对照有效 ' + n(h.excess_count) + '/' + n(h.count) + ' · 待收盘 ' + n(h.pending_count)
          + ' · 到期缺数 ' + n(h.missing_count)));
      const notes = Object.entries(h.missing_reasons).map(([reason, count]) => (reasons[reason] || reason) + ' ' + n(count) + ' 只');
      if (h.phase === 'retrospective' || h.phase === 'calendar_unknown')
        notes.push(phases[h.phase] + ' ' + n(h.count) + ' 只');
      if (notes.length) card.append(el('p', notes.join('，'), 'sr-note'));
      cards.append(card);
    }
    const methodology = el('details', null, 'sr-method');
    methodology.append(el('summary', '计算口径与数据来源'),
      el('p', 'D+1、D+5、D+20 从入选交易日后的首个交易日起数。个股按入选时价格至目标交易日收盘计算不复权涨跌幅，未计分红、税费和滑点。盘中时点可在事后回看，实际留档时间列于上方。次一交易日开盘后补录的筛选单独标记。'),
      el('p', '每只股票对照入选时股票池中同一申万行业的同期收益中位数，包含该股票，至少需要 5 只有效报价。行业超额为个股涨跌幅减去行业中位数。平均值和跑赢比例使用相应有效样本，跑赢指超额大于零。'),
      el('p', '回撤从入选价开始，逐日比较收盘价与此前峰值。盘中入选计入当天收盘，区间内缺一天收盘价即留空。上方展示全体完整路径中最深的回撤。行情只使用成交量为正、报价时间已到收盘的本地收盘快照，继续跟踪后续移出原股票池的候选。'),
      el('p', '入选行情版本 ' + data.version + ' · 快照采集 ' + clock(data.snapshot_at)
        + (data.sample_key ? ' · 时点索引版本 ' + data.sample_key : '') + ' · 复核 ' + clock(data.as_of)));
    for (const [day, versions] of Object.entries(data.close_sources)) {
      methodology.append(el('p', day + '　' + (versions.join(' / ') || '缺收盘快照')));
    }
    view.append(detailHeader, cards, methodology);
    if (!data.count) { view.append(el('p', '此条件留档时没有匹配股票。', 'sr-note')); return; }
    const navigation = el('div', null, 'sr-toolbar');
    const select = el('select');
    select.setAttribute('aria-label', '候选明细收益期限');
    select.append(...days.map(d => option(String(d), '第 ' + d + ' 个交易日')));
    select.value = String(selectedHorizon);
    const list = el('div');
    select.onchange = () => { selectedHorizon = Number(select.value); renderMembers(list); };
    navigation.append(el('strong', '全部候选明细'), select);
    view.append(navigation, list);
    renderMembers(list);
  }

  function renderMembers(container) {
    memberObserver?.disconnect();
    const data = result;
    const priorScroll = container.querySelector('.sr-scroll');
    const priorTop = priorScroll?.scrollTop || 0, priorLeft = priorScroll?.scrollLeft || 0;
    const wrap = el('div', null, 'sr-scroll'), table = el('table', null, 'sr-table');
    wrap.tabIndex = 0;
    wrap.setAttribute('role', 'region');
    wrap.setAttribute('aria-label', '全部候选股票，可连续滚动');
    table.setAttribute('aria-rowcount', String(data.count + 1));
    const headings = el('tr'), thead = el('thead'), tbody = el('tbody');
    for (const title of ['股票 / 入选行业','入选价 / 元','涨跌幅','行业中位数','超额 / 百分点','最大回撤','同行有效 / 全部','观察状态'])
      headings.append(el('th', title));
    thead.append(headings);
    function memberRow(item, index) {
      const tr = el('tr', null, 'sr-member'), name = el('td');
      tr.dataset.symbol = item.symbol;
      tr.setAttribute('aria-rowindex', String(index + 2));
      name.append(el('strong', item.name), el('small', item.symbol.toUpperCase() + ' · ' + (item.industry || '行业暂缺')));
      const h = item.horizons[selectedHorizon], price = el('td', num(item.entry_price));
      price.append(el('small', (item.quote_clock || '报价时刻暂缺') + (item.entry_traded ? '' : ' · 成交量缺失或为零')));
      let status = phases[h.status] || reasons[h.reason] || '已核对';
      if (Number.isFinite(h.return_pct) && h.max_drawdown_pct == null) status += ' · 回撤路径缺数';
      tr.append(name, price, el('td', num(h.return_pct, '%')), el('td', num(h.benchmark_pct, '%')),
        el('td', num(h.excess_pp)), el('td', num(h.max_drawdown_pct, '%')),
        el('td', h.peer_count == null ? '—' : n(h.peer_valid) + ' / ' + n(h.peer_count)), el('td', status));
      return tr;
    }
    function spacer(count, height) {
      const tr = el('tr', null, 'sr-spacer'), td = el('td');
      tr.setAttribute('aria-hidden', 'true');
      td.colSpan = headings.childElementCount;
      td.style.height = count * height + 'px';
      tr.append(td);
      return tr;
    }
    table.append(thead, tbody);
    wrap.append(table);
    const range = el('div', '', 'sr-range');
    container.replaceChildren(wrap, range);
    let start = -1, end = -1;
    function update() {
      const height = parseFloat(getComputedStyle(wrap).getPropertyValue('--sr-row-height'));
      const first = Math.max(0, Math.min(data.count - 1, Math.floor(wrap.scrollTop / height)));
      const visible = Math.max(1, wrap.clientHeight - thead.offsetHeight);
      const last = Math.min(data.count, Math.ceil((wrap.scrollTop + visible) / height));
      range.textContent = '显示 ' + n(first + 1) + '–' + n(last) + ' / ' + n(data.count) + ' 只';
      const from = Math.max(0,first - 5), to = Math.min(data.count,last + 5);
      if (start === from && end === to) return;
      start = from; end = to;
      const fragment = document.createDocumentFragment();
      if (from) fragment.append(spacer(from, height));
      for (let i = from; i < to; i++) fragment.append(memberRow(data.items[i], i));
      if (to < data.count) fragment.append(spacer(data.count-to, height));
      tbody.replaceChildren(fragment);
    }
    update();
    if (priorScroll) {
      wrap.scrollTop = priorTop;
      wrap.scrollLeft = priorLeft;
      update();
    }
    memberObserver = new ResizeObserver(update);
    memberObserver.observe(wrap);
    wrap.addEventListener('scroll', update, {passive:true});
  }

  async function loadDetail() {
    const ticket = ++detailTicket, id = selectedId;
    if (!id) { result = null; render(); return; }
    notice.textContent = '正在读取复盘…';
    try {
      const data = await request('?id=' + encodeURIComponent(id));
      if (ticket !== detailTicket) return;
      result = data;
      notice.textContent = '';
      render();
    } catch (error) {
      if (ticket !== detailTicket) return;
      result = null; render();
      notice.textContent = '复盘读取失败。' + error.message;
    }
  }
  async function refresh(newId) {
    const ticket = ++listTicket;
    try {
      const response = await request();
      if (ticket !== listTicket) return;
      runs = response.items;
      total.textContent = n(runs.length) + ' 次留档';
      runSelect.replaceChildren(...runs.map(r => option(r.id, runLabel(r))));
      const next = newId || (runs.some(r => r.id === selectedId) ? selectedId : runs[0]?.id || '');
      if (next !== selectedId) { result = null; render(); }
      selectedId = runSelect.value = next;
      runSelect.disabled = !runs.length;
      notice.textContent = !runs.length ? '应用筛选条件后，系统会保存当时的全部候选。' : '';
      if (fold.open) await loadDetail();
    } catch (error) {
      if (ticket !== listTicket) return;
      notice.textContent = '筛选记录读取失败。' + error.message;
    }
  }
  runSelect.onchange = () => { selectedId = runSelect.value; result = null; render(); loadDetail(); };
  fold.addEventListener('toggle', () => { if (fold.open) refresh(); });

  function showSaved(run) {
    captureStatus.textContent = '筛选已留档 · 当时 ' + n(run.count) + ' 只候选';
  }
  function requestListRefresh(interaction) {
    if (interaction === active) window.dispatchEvent(new CustomEvent('screen-capture-stale', {detail:interaction.body}));
  }
  async function save(interaction) {
    if (active !== interaction || interaction.busy || interaction.saved) return;
    const payload = interaction.body, key = JSON.stringify(payload);
    if (persisted.has(key)) { interaction.saved = true; showSaved(persisted.get(key)); return; }
    interaction.busy = true;
    try {
      const run = await request('', {method:'POST', keepalive:true, headers:{'Content-Type':'application/json'},
        body:key});
      persisted.set(key, run);
      interaction.saved = true;
      if (active === interaction) showSaved(run);
      await refresh(active === interaction ? run.id : undefined);
    } catch (error) {
      if (active !== interaction) return;
      interaction.waiting = error.status === 409;
      const retry = button(interaction.waiting ? '刷新并重试' : '重试留档', () => {
        if (active !== interaction) return;
        if (interaction.waiting) requestListRefresh(interaction);
        else save(interaction);
      });
      captureStatus.replaceChildren(el('span', '本次筛选尚未留档。' + error.message + ' '), retry);
      if (interaction.waiting) {
        if (JSON.stringify(interaction.body) !== key) timer = setTimeout(() => save(interaction), 0);
        else if (!interaction.requestedRefresh) {
          interaction.requestedRefresh = true;
          requestListRefresh(interaction);
        }
      }
    } finally { interaction.busy = false; }
  }
  function capture(query, version, sampleKey = '') {
    const input = query instanceof URLSearchParams ? Object.fromEntries(query) : query || {};
    const filters = Object.fromEntries(Object.keys(labels).filter(k => input[k] != null && String(input[k]).trim())
      .map(k => [k, input[k]]));
    const group = version && Object.keys(filters).length ? JSON.stringify([version, filters]) : '';
    const body = {version, filters, sample_key:sampleKey};
    if (group && active?.group === group) {
      active.body = body;
      if (active.waiting && !active.saved && !active.busy) {
        active.waiting = false;
        save(active);
      }
      return;
    }
    clearTimeout(timer);
    captureStatus.replaceChildren();
    active = group ? {group, body, busy:false, saved:false, waiting:false} : null;
    if (active) {
      const interaction = active;
      timer = setTimeout(() => save(interaction), 500);
    }
  }
  window.addEventListener('pagehide', () => {
    clearTimeout(timer);
    if (active) save(active);
  });
  window.signalReview = {capture, refresh};
  refresh();
})();
