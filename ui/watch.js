'use strict';
(() => {
  const panel = document.getElementById('watch-panel');
  const actions = document.getElementById('watch-actions');
  if (!panel || !actions) return;

  function node(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function button(text, className, onClick) {
    const el = node('button', className, text);
    el.type = 'button';
    el.addEventListener('click', onClick);
    return el;
  }

  function number(value, percent = false) {
    if (value == null || value === '' || !Number.isFinite(Number(value))) return '—';
    const n = Number(value);
    return (percent && n > 0 ? '+' : '') + n.toFixed(2) + (percent ? '%' : '');
  }

  const beijing = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  });
  function stamp(value) {
    if (!value) return '—';
    if (/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)) {
      const date = new Date(value);
      if (Number.isFinite(date.getTime())) return beijing.format(date);
    }
    return String(value).replace('T', ' ').slice(0, 19);
  }

  const conditions = [
    ['cutoff', '筛选时点 ', ''], ['min_amount_ratio', '五日同刻成交额比 ≥ ', ' 倍'],
    ['q', '关键词「', '」'], ['industry', '申万行业·', ''],
    ['min_snapshot_price', '快照价 ≥ ', ' 元'], ['max_snapshot_price', '快照价 ≤ ', ' 元'],
    ['min_amount', '成交额 ≥ ', ' 亿元'], ['min_price', '股价 ≥ ', ' 元'],
    ['max_price', '股价 ≤ ', ' 元'], ['min_change', '涨跌幅 ≥ ', '%'],
    ['max_change', '涨跌幅 ≤ ', '%'], ['min_excess', '相对行业中位数超额涨幅 ≥ ', ' 个百分点'],
  ];
  function describeFilters(filters = {}) {
    return conditions.filter(([key]) => filters[key] != null && filters[key] !== '')
      .map(([key, label, unit]) => label + filters[key] + unit).join('，');
  }

  let selected = null, items = new Map(), loaded = false;
  let readTicket = 0, writing = null, readError = '', feedback = '', writeError = false;
  let editor = null;
  const drafts = new Map();
  const fold = node('details', 'watch-fold');
  const summary = node('summary', 'watch-summary');
  const count = node('span', 'watch-count', '…');
  const cue = node('span', 'watch-cue');
  cue.setAttribute('aria-hidden', 'true');
  summary.append(node('strong', '', '自选复盘'), count, cue);
  const notice = node('div', 'watch-notice');
  notice.setAttribute('role', 'status');
  const cards = node('div', 'watch-cards');
  fold.append(summary, notice, cards);
  panel.append(fold);

  const rowLabel = node('label', 'watch-detail-label', '入选理由');
  const note = node('input', 'watch-input');
  note.type = 'text';
  note.id = 'watch-detail-reason';
  note.maxLength = 500;
  note.placeholder = '可选，记录关注这只股票的原因';
  rowLabel.htmlFor = note.id;
  const submit = button('加入自选', 'watch-button watch-primary', () => {
    if (!selected) return;
    const reason = note.value.trim();
    const {symbol, version, filters} = selected;
    commit(items.has(symbol) ? {action: 'edit', symbol, reason}
      : {action: 'add', symbol, version, reason, filters});
  });
  const review = button('查看复盘', 'watch-button', () => {
    fold.open = true;
    const card = [...cards.children].find(el => el.dataset.symbol === selected?.symbol);
    if (card) card.focus();
    else summary.focus();
  });
  const retryDetail = button('重新读取自选', 'watch-button', () => refresh());
  const actionMsg = node('span', 'watch-action-message');
  actionMsg.setAttribute('role', 'status');
  actions.append(rowLabel, note, submit, review, retryDetail, actionMsg);

  function syncActions() {
    actions.hidden = !selected;
    if (!selected) return;
    const item = items.get(selected.symbol);
    const reason = drafts.get(selected.symbol) ?? item?.reason ?? '';
    if (note.value !== reason) note.value = reason;
    submit.textContent = item ? '保存理由' : '加入自选';
    submit.disabled = !loaded || Boolean(writing || readError) ||
      (item ? reason.trim() === (item.reason || '') : !selected.version);
    review.hidden = !item;
    retryDetail.hidden = !readError;
    const message = feedback || (readError ? '自选列表读取失败' : item ? '已加入自选' : '');
    actionMsg.textContent = message;
    actionMsg.hidden = !message;
    actionMsg.classList.toggle('watch-error', writeError || Boolean(readError));
  }
  note.addEventListener('input', () => {
    if (!selected) return;
    drafts.set(selected.symbol, note.value);
    syncActions();
  });
  note.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing && !submit.disabled) submit.click();
  });

  function field(label, value, className) {
    const el = node('div');
    el.append(node('dt', '', label), node('dd', className, value));
    return el;
  }

  function toggleEditor(item) {
    editor = editor?.symbol === item.symbol ? null : {symbol: item.symbol, reason: item.reason || ''};
    renderCards();
    if (editor) cards.querySelector('textarea')?.focus();
  }

  function makeCard(item) {
    const card = node('article', 'watch-card');
    card.dataset.symbol = item.symbol;
    card.tabIndex = -1;
    const title = node('h3', 'watch-identity');
    const name = item.name || item.symbol;
    if (item.available && typeof window.openWatchedStock === 'function') {
      const open = button(name, 'watch-stock', () => window.openWatchedStock(item.symbol));
      open.setAttribute('aria-label', '查看' + name + '行情');
      title.append(open);
    } else title.append(node('span', '', name));
    title.append(node('small', '', String(item.symbol).toUpperCase()));
    const filters = describeFilters(item.filters || {});
    const status = !item.available ? '已不在当前股票池' : !filters ? '未设置筛选条件'
      : item.matches === true ? '仍符合原条件' : item.matches === false ? '已不符合原条件' : '原条件暂无法核验';
    const head = node('div', 'watch-card-head');
    head.append(title, node('span', 'watch-match' + (item.matches === true ? ' watch-match-yes' : ''), status));

    const stats = node('dl', 'watch-stats');
    const change = item.available ? item.return_pct : null;
    stats.append(field('入选价 / 元', number(item.entry_price)),
      field('最新价 / 元', number(item.available ? item.latest_price : null)),
      field('入选以来涨跌幅', number(change, true), change > 0 ? 'up' : change < 0 ? 'down' : ''));
    const dates = node('div', 'watch-dates');
    dates.append(node('span', '', '加入时间 ' + stamp(item.added_at)),
      node('span', '', '入选快照 ' + stamp(item.snapshot_at)));
    if (item.available && item.date) dates.append(node('span', '', '最新交易日 ' + item.date));

    const memo = node('dl', 'watch-memo');
    memo.append(field('原筛选条件', filters || '未设置'), field('入选理由', item.reason || '未填写'));
    const controls = node('div', 'watch-controls');
    const edit = button('编辑理由', 'watch-button', () => toggleEditor(item));
    const remove = button('移除自选', 'watch-button watch-remove', () =>
      commit({action: 'remove', symbol: item.symbol}));
    edit.disabled = remove.disabled = Boolean(writing || readError);
    controls.append(edit, remove);
    card.append(head, stats, dates, memo);
    if (editor?.symbol !== item.symbol) {
      card.append(controls);
      return card;
    }
    const form = node('form', 'watch-editor');
    const input = node('textarea', 'watch-input');
    input.setAttribute('aria-label', '编辑' + name + '的入选理由');
    input.maxLength = 500;
    input.rows = 2;
    input.value = editor.reason;
    input.addEventListener('input', () => { editor.reason = input.value; });
    const save = node('button', 'watch-button watch-primary', '保存理由');
    save.type = 'submit';
    save.disabled = Boolean(writing || readError);
    const cancel = button('取消', 'watch-button', () => toggleEditor(item));
    form.addEventListener('submit', event => {
      event.preventDefault();
      commit({action: 'edit', symbol: item.symbol, reason: input.value.trim()});
    });
    form.append(input, save, cancel);
    card.append(form);
    return card;
  }

  function renderCards() {
    count.textContent = loaded ? items.size + ' 只' : '…';
    if (items.size) cards.replaceChildren(...Array.from(items.values(), makeCard));
    else cards.replaceChildren(node('p', 'watch-empty', loaded
      ? '暂无自选股。打开个股详情，点击“加入自选”即可记录当时的价格和筛选条件。'
      : readError ? '自选列表暂无法显示。' : '正在读取自选列表…'));
  }
  function renderStatus() {
    notice.replaceChildren();
    if (feedback) notice.append(node('span', writeError ? 'watch-error' : '', feedback));
    if (readError) notice.append(node('span', 'watch-error', '自选列表读取失败。' + readError),
      button('重试', 'watch-button', () => refresh()));
    notice.hidden = !notice.childElementCount;
    syncActions();
  }

  async function request(options) {
    const response = await fetch('/api/watchlist', {cache: 'no-store', ...options});
    let data;
    try { data = await response.json(); } catch { throw new Error('本地服务响应异常'); }
    if (!response.ok || data.ok === false) throw new Error(data.error || '请求失败');
    return data;
  }

  async function read() {
    const ticket = ++readTicket;
    try {
      const data = await request();
      if (ticket !== readTicket) return;
      items = new Map(data.items.map(item => [item.symbol, item]));
      loaded = true;
      if (editor && !items.has(editor.symbol)) editor = null;
      readError = '';
    } catch (error) {
      if (ticket !== readTicket) return;
      readError = error.message;
    }
    renderCards();
    renderStatus();
  }

  async function commit(payload) {
    if (writing || !loaded || readError) return;
    ++readTicket;
    const name = items.get(payload.symbol)?.name || selected?.name || payload.symbol;
    const result = {add: '已加入自选', edit: '已保存入选理由', remove: '已移除自选'};
    feedback = name + ' · 正在保存…';
    writeError = false;
    writing = (async () => {
      try {
        await request({method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
        if (payload.action === 'remove' || drafts.get(payload.symbol)?.trim() === payload.reason)
          drafts.delete(payload.symbol);
        if (editor?.symbol === payload.symbol) editor = null;
        feedback = name + ' · ' + result[payload.action];
      } catch (error) {
        writeError = true;
        feedback = name + ' · ' + error.message;
      }
      await read();
    })();
    renderStatus();
    try { await writing; } finally {
      writing = null;
      renderCards();
      renderStatus();
    }
  }

  function refresh() { return writing ? writing.then(read) : read(); }
  function show(row, version, filters = {}) {
    const symbol = row?.['代码'];
    if (symbol !== selected?.symbol && !writing) {
      feedback = '';
      writeError = false;
    }
    selected = symbol ? {symbol, name: row['名称'], version, filters: {...filters}} : null;
    renderStatus();
  }
  renderCards();
  renderStatus();
  window.watchUI = {show, refresh};
})();
