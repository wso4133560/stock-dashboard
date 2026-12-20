'use strict';
(() => {
  const byId = id => document.getElementById(id);
  const panel = byId('etf-view');
  const assets = ['stock','etf','futures'];
  const etfUpdate = byId('etf-update');
  const number = new Intl.NumberFormat('zh-CN');
  const assetLabels = new Map([['','全部'],['equity','股票型 ETF'],['bond','债券型'],['money','货币型'],
    ['commodity','商品型'],['other','其他'],['unknown','待分类']]);
  const originalTitle = document.title;

  panel.innerHTML = `
    <div class="intro etf-intro"><div><h1>沪深场内 ETF</h1><p id="etf-asof">正在读取本地快照…</p></div></div>
    <div id="etf-status" role="status" hidden><span id="etf-message"></span>
      <button id="etf-retry" type="button" hidden>重新读取</button></div>
    <section class="panel etf-panel" aria-labelledby="etf-title">
      <div class="etf-toolbar">
        <div class="etf-heading"><h2 id="etf-title">ETF 列表</h2><span id="etf-count" class="muted" role="status"></span>
          <button id="etf-facet-toggle" type="button" aria-expanded="false" aria-controls="etf-filter-options">筛选与对比</button></div>
        <div class="etf-filters">
          <label class="etf-search"><span aria-hidden="true"></span>
            <input id="etf-search" type="search" aria-label="搜索 ETF 名称、代码、指数或交易所" placeholder="搜索基金名称、代码或指数"></label>
          <select id="etf-exchange" aria-label="筛选 ETF 交易所"><option value="">沪深两市</option>
            <option value="sh">仅上交所</option><option value="sz">仅深交所</option></select>
        </div>
        <div id="etf-filter-options">
        <div class="etf-types" id="etf-asset-types" role="group" aria-label="ETF 资产类别"></div>
        <div class="etf-facets">
          <label id="etf-investment-field" hidden>投资市场<select id="etf-investment-market"></select></label>
          <label id="etf-theme-field" hidden>投资主题<select id="etf-theme"></select></label>
          <label class="etf-index-field">同指数比较<select id="etf-index" aria-describedby="etf-index-note">
            <option value="">全部跟踪指数</option></select></label>
          <button id="etf-csi300" class="etf-shortcut" type="button" hidden>比较沪深300 ETF</button>
          <button id="etf-clear" type="button" hidden>清除筛选</button>
        </div>
        <p id="etf-index-note" class="etf-index-note"></p>
        </div>
      </div>
      <div id="etf-scroller" tabindex="0" role="region" aria-label="连续滚动 ETF 列表">
        <table aria-labelledby="etf-title">
          <colgroup><col class="etf-col-name"><col class="etf-col-price"><col class="etf-col-change"><col class="etf-col-amount">
            <col class="etf-col-book"><col class="etf-col-spread"><col class="etf-col-reference">
            <col class="etf-col-premium"><col class="etf-col-time"></colgroup>
          <thead><tr><th scope="col">基金 / 查看持仓</th>
            <th scope="col"><button type="button" data-etf-sort="price">快照价<span class="etf-unit"> / 元</span> <i aria-hidden="true"></i></button></th>
            <th scope="col"><button type="button" data-etf-sort="change">涨跌幅 <i aria-hidden="true"></i></button></th>
            <th scope="col"><button type="button" data-etf-sort="amount">成交额 <i aria-hidden="true"></i></button></th>
            <th scope="col">买一 / 卖一<span class="etf-unit">（元）</span></th>
            <th scope="col"><button type="button" data-etf-sort="spread">买卖价差 / bp <i aria-hidden="true"></i></button></th>
            <th scope="col">IOPV / 参考行情时间</th>
            <th scope="col"><button type="button" data-etf-sort="premium">折溢价率 <i aria-hidden="true"></i></button></th>
            <th class="etf-time" scope="col">行情时间</th></tr></thead>
          <tbody id="etf-rows"></tbody>
        </table>
        <p class="empty" id="etf-empty" role="status">正在读取 ETF…</p>
      </div>
      <div class="list-foot"><span id="etf-range"></span><span class="etf-scroll-hint">左右滑动查看更多行情</span><button id="etf-top" type="button" disabled>↑ 回到顶部</button></div>
    </section>
    <dialog id="etf-holdings" aria-labelledby="hold-title" aria-describedby="hold-name">
      <header class="hold-head"><div><h2 id="hold-title">股票持仓</h2><p id="hold-name"></p></div>
        <button id="hold-close" type="button" autofocus>关闭</button></header>
      <p id="hold-status" role="status"></p>
      <div id="hold-scroll" tabindex="0" role="region" aria-label="连续滚动股票持仓" hidden><table aria-label="基金披露的股票持仓">
        <thead><tr><th>股票 / 代码</th><th>占基金净值</th><th>持仓市值 / 持股数</th></tr></thead>
        <tbody id="hold-rows"></tbody></table></div>
      <div class="hold-foot"><a id="hold-source" target="_blank" rel="noopener noreferrer">天天基金持仓明细 ↗</a>
        <button type="button" id="hold-retry" hidden>重新读取</button></div>
    </dialog>
    <footer class="etf-footer">
      <p>买卖价差按买一、卖一价格差占中间价的比例计算，1 bp = 0.01%。折溢价率按（快照价 ÷ 份额参考净值 IOPV − 1）× 100% 计算。IOPV 下方时间为来源行情的快照时间。境外市场休市、交易时差和汇率变化可能使参考估值滞后。“—”表示缺少可核对的数据。时间均为北京时间。</p>
      <p>普通证券账户可通过券商在沪深交易所买卖此类 ETF 份额。能否下单及成交，以账户权限、券商适当性校验和交易时的停复牌状态、市场报价为准。</p>
      <p><span id="etf-source"></span> <a href="https://www.sse.com.cn/assortment/fund/etf/question/" target="_blank" rel="noopener noreferrer">上交所 ETF 常见问题</a> ·
        <a href="https://investor.szse.cn/warning/activities/fundIntroduction/t20210104_584079.html" target="_blank" rel="noopener noreferrer">深交所场内基金交易指南</a></p>
    </footer>`;

  const scroller = byId('etf-scroller');
  const body = byId('etf-rows');
  const headings = [...panel.querySelectorAll('[data-etf-sort]')];
  const searchInput = byId('etf-search');
  const marketSelect = byId('etf-exchange');
  const investmentSelect = byId('etf-investment-market');
  const themeSelect = byId('etf-theme');
  const indexSelect = byId('etf-index');
  const facetToggle = byId('etf-facet-toggle');
  facetToggle.addEventListener('click', () => {
    const open = facetToggle.getAttribute('aria-expanded') !== 'true';
    facetToggle.setAttribute('aria-expanded',String(open));
    byId('etf-filter-options').classList.toggle('open',open);
  });
  const csi300 = 'csi:000300';
  const updateLabel = etfUpdate.querySelector('strong') || etfUpdate;
  const updateText = updateLabel.textContent.trim() || '更新 ETF';
  const missingTime = '行情时间未提供';
  let items = [], filtered = [], sort = 'amount', direction = -1;
  let selectedAsset = '', indexGroups = new Map();
  let firstRender = -1, lastRender = -1, frame = 0;
  let loaded = false, loading = false, submitting = false, running = false, pollTimer = 0;
  let catalogRequest;
  let page = '', scrollYByPage = {stock:0, etf:0, futures:0};
  const dialog = byId('etf-holdings');
  let deepFund = new URL(location.href).searchParams.get('fund');
  let selectedFund, holdingsRequest, holdingsRows = [];

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function finite(value) {
    if (value == null || String(value).trim() === '') return null;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function positive(value) {
    const parsed = finite(value);
    return parsed > 0 ? parsed : null;
  }

  function beijingTime(value) {
    const time = String(value || '');
    if (/(?:Z|[+-]\d\d:?\d\d)$/i.test(time) && Number.isFinite(Date.parse(time))) {
      return new Date(time).toLocaleString('sv-SE',{timeZone:'Asia/Shanghai'});
    }
    return time.replace('T',' ');
  }

  function assetType(row) {
    if (row.asset_type != null) return row.asset_type && assetLabels.has(row.asset_type) ? row.asset_type : 'unknown';
    // Older snapshots retain the official exchange category even without the newer asset_type field.
    const category = row.category || '';
    if (/^(股票基金|主动股票ETF|(单|跨)市场股票（[^）]+）ETF)$/.test(category)) return 'equity';
    if (/^(债券基金|现金申赎类债券ETF|(单|跨)市场债券（[^）]+）ETF)$/.test(category)) return 'bond';
    if (/^(交易型货币基金|货币市场基金)$/.test(category)) return 'money';
    if (/^(黄金ETF|商品期货ETF)$/.test(category)) return 'commodity';
    return 'unknown';
  }

  function prepare(row) {
    const rawSymbol = String(row.symbol || '');
    const code = rawSymbol.match(/\d{6}/)?.[0] || rawSymbol;
    const exchange = String(row.exchange || '');
    const place = (exchange + ' ' + rawSymbol).toLowerCase();
    const market = /上海|上交所|沪|sh|sse/.test(place) ? 'sh'
      : /深圳|深交所|深|sz/.test(place) ? 'sz' : '';
    const label = market === 'sh' ? '上交所' : market === 'sz' ? '深交所' : exchange;
    const aliases = market === 'sh' ? '沪市 上海证券交易所 上交所 SSE' : market === 'sz' ? '深市 深圳证券交易所 深交所 SZSE' : '';
    const name = String(row.name || code);
    const asset = assetType(row);
    const indexName = String(row.index_name || '').trim(), indexCode = String(row.index_code || '').trim();
    const indexKey = String(row.index_key || '').trim();
    const investment = String(row.investment_market || '').trim(), theme = String(row.theme || '').trim();
    const price = positive(row.price), bid = positive(row.bid), ask = positive(row.ask);
    const time = beijingTime(row.quote_time), referenceTime = beijingTime(row.iopv_time);
    const iopv = positive(row.iopv), referenceUrl = safeUrl(row.iopv_source_url);
    const premium = price && time && iopv && referenceTime && referenceUrl ? finite(row.premium_pct) : null;
    const spread = finite(row.spread_bps);
    return {code, symbol:rawSymbol, name, market, label, time, category:row.category || '',
      asset, investment, theme, indexKey, indexName, indexCode, indexUrl:row.index_source_url,
      session:row.underlying_session || (row.valuation_note ? '境外时段待核实' : ''),
      referenceNote:row.valuation_time_note || '',
      price, change:finite(row.change), amount:finite(row.amount), bid, ask,
      spread:bid && ask && ask >= bid && spread >= 0 ? spread : null, iopv, referenceTime, referenceUrl, premium,
      search:[name, rawSymbol, exchange, market + code, code + '.' + market, aliases, row.category,
        assetLabels.get(asset), investment, theme, indexName, indexCode, indexKey].join(' ').toLowerCase()};
  }

  function formatAmount(value) {
    if (value == null) return '—';
    if (value >= 1e8) return (value / 1e8).toFixed(2) + '亿';
    if (value >= 1e4) return (value / 1e4).toFixed(2) + '万';
    return number.format(value) + '元';
  }

  function percent(value) {
    return value == null ? '—' : (value > 0 ? '+' : '') + value.toFixed(2) + '%';
  }

  function timeCell(value, className) {
    const cell = node('td',null,className);
    if (value) {
      const [date,time] = value.split(' ');
      cell.append(date);
      if (time) cell.append(node('small',time));
    } else cell.textContent = '—';
    return cell;
  }

  function rowAt(entry, index) {
    const tr = node('tr');
    tr.setAttribute('aria-rowindex', String(index + 2));
    tr.dataset.symbol = entry.symbol;
    const identity = node('td');
    const name = node('span',entry.name,'etf-name');
    name.title = entry.name;
    const details = node('small');
    details.append(node('span',entry.code,'etf-code'),node('span',entry.label));
    details.append(node('span','持仓 ›','hold-action'));
    if (entry.asset !== 'unknown' || entry.category) {
      details.append(node('span',entry.asset === 'unknown' ? entry.category : assetLabels.get(entry.asset),'etf-category'));
    }
    const open = node('button',null,'hold-open');
    open.type = 'button';
    open.setAttribute('aria-haspopup','dialog');
    open.setAttribute('aria-label','查看' + entry.name + '（' + entry.code + '）的股票持仓');
    open.append(name,details);
    open.addEventListener('click',() => openHoldings(entry));
    identity.append(open);
    if (entry.indexName || entry.indexCode) {
      const caption = [entry.indexName,entry.indexCode].filter(Boolean).join(' · ');
      const indexLabel = sourceLink(caption,entry.indexUrl);
      indexLabel.title = '跟踪指数 ' + caption;
      indexLabel.className = 'etf-index-label';
      identity.append(indexLabel);
    }
    const price = node('td',entry.price == null ? '—' : entry.price.toFixed(3));
    const compactTime = entry.time ? entry.time.replace(/^\d{4}-/,'').slice(0,11) : '时间未提供';
    price.append(node('small',compactTime,'etf-mobile-time'));
    price.title = entry.time || missingTime;
    const change = entry.change;
    const amount = node('td',formatAmount(entry.amount));
    if (entry.amount != null) amount.title = number.format(entry.amount) + ' 元';
    const book = node('td',[entry.bid,entry.ask].map(value => value == null ? '—' : value.toFixed(3)).join(' / '));
    const reference = node('td',null,'etf-reference');
    const iopvText = entry.iopv == null ? '—' : entry.iopv.toFixed(4);
    reference.append(entry.referenceUrl && entry.iopv ? sourceLink(iopvText,entry.referenceUrl) : iopvText);
    if (entry.iopv) reference.append(node('small',entry.referenceTime || '参考时间未提供'));
    const quotedAt = timeCell(entry.time,'etf-time');
    if (entry.session) {
      const session = node('small',entry.session,'etf-foreign-clock');
      session.title = '报价时的标的市场时段（按交易日历） · ' + entry.session;
      quotedAt.append(session);
    }
    const premium = node('td',percent(entry.premium));
    if (entry.referenceNote) {
      reference.title = entry.referenceNote;
      premium.title = entry.referenceNote;
      if (entry.premium == null && entry.iopv) premium.append(node('small','参考时点待核实','etf-valuation-note'));
    }
    tr.append(identity,price,node('td',percent(change),change > 0 ? 'up' : change < 0 ? 'down' : ''),amount,book,
      node('td',entry.spread == null ? '—' : entry.spread.toFixed(2)),reference,premium,quotedAt);
    return tr;
  }

  function drawHoldings() {
    byId('hold-scroll').hidden = !holdingsRows.length;
    const fragment = document.createDocumentFragment();
    for (const item of holdingsRows) {
      const row = node('tr'), stock = node('td',item.name);
      stock.append(node('small',item.code));
      const amount = item.value_wan;
      const marketValue = amount == null ? '—' : amount >= 10000
        ? number.format(amount / 10000) + ' 亿元' : number.format(amount) + ' 万元';
      const value = node('td',marketValue);
      value.append(node('small',item.shares_wan == null ? '—' : number.format(item.shares_wan) + ' 万股'));
      row.append(stock,node('td',item.weight == null ? '—' : item.weight.toFixed(2) + '%'),value);
      fragment.append(row);
    }
    byId('hold-rows').replaceChildren(fragment);
  }

  async function openHoldings(entry) {
    holdingsRequest?.abort();
    const request = new AbortController();
    holdingsRequest = request;
    selectedFund = entry;
    holdingsRows = [];
    drawHoldings();
    byId('hold-scroll').scrollTop = 0;
    byId('hold-name').textContent = [entry.name,entry.code,entry.label,entry.category,
      entry.session && '报价时标的市场（按日历）' + entry.session].filter(Boolean).join(' · ');
    byId('hold-status').textContent = '正在读取最近披露的股票持仓…';
    byId('hold-source').href = 'https://fundf10.eastmoney.com/ccmx_' + entry.code + '.html';
    byId('hold-retry').hidden = true;
    if (!dialog.open) dialog.showModal();
    const url = new URL(location.href);
    url.searchParams.set('fund',entry.symbol);
    history.replaceState(history.state,'',url);
    try {
      const result = await api('/api/etfs/holdings/' + encodeURIComponent(entry.symbol),{signal:request.signal});
      if (request.signal.aborted) return;
      const date = result.report_date ? '持仓截至 ' + result.report_date + '。' : '';
      const stale = result.stale ? '暂未取得更新，显示上次查询结果。' : '';
      if (result.state === 'ready') {
        holdingsRows = result.items;
        const count = holdingsRows.length;
        byId('hold-status').textContent = date + ' 数据源列出 ' + count + ' 项，按占基金净值比例排列。' +
          (count === 100 ? '当前接口每期最多返回 100 项。' : '') + stale;
        drawHoldings();
      } else if (result.state === 'empty') {
        byId('hold-status').textContent = date + '数据源暂无该基金的股票持仓明细。' + stale;
      } else {
        byId('hold-status').textContent = '暂时无法读取持仓来源，请重试或打开原始明细。';
      }
      byId('hold-retry').hidden = result.state !== 'unavailable' && !result.stale;
    } catch (error) {
      if (request.signal.aborted) return;
      byId('hold-status').textContent = '持仓读取失败。' + error.message;
      byId('hold-retry').hidden = false;
    }
  }

  byId('hold-retry').addEventListener('click',() => openHoldings(selectedFund));
  byId('hold-close').addEventListener('click',() => dialog.close());
  dialog.addEventListener('close',() => {
    if (dialog.open) return;
    holdingsRequest?.abort();
    const url = new URL(location.href);
    url.searchParams.delete('fund');
    history.replaceState(history.state,'',url);
    if (document.activeElement === document.body) scroller.focus({preventScroll:true});
  });

  function spacer(height) {
    const tr = node('tr',null,'etf-spacer'), td = node('td');
    tr.setAttribute('aria-hidden','true');
    td.colSpan = scroller.querySelector('thead tr').cells.length;
    td.style.height = height + 'px';
    tr.append(td);
    return tr;
  }

  function renderWindow() {
    if (panel.hidden || !scroller.clientHeight) return;
    const total = filtered.length;
    const height = parseFloat(getComputedStyle(scroller).getPropertyValue('--etf-row-height'));
    const viewport = scroller.clientHeight - scroller.querySelector('thead').offsetHeight;
    const first = Math.max(0,Math.min(total - 1,Math.floor(scroller.scrollTop / height)));
    const last = Math.min(total,Math.ceil((scroller.scrollTop + viewport) / height));
    byId('etf-range').textContent = total ? '显示 ' + number.format(first + 1) + '–' + number.format(last) + ' / ' + number.format(total) + ' 只' : '';
    byId('etf-top').disabled = first === 0;
    const start = Math.max(0,first - 6), end = Math.min(total,last + 6);
    if (firstRender === start && lastRender === end) return;
    firstRender = start;
    lastRender = end;
    const rows = document.createDocumentFragment();
    if (start) rows.append(spacer(start * height));
    for (let i = start; i < end; i++) rows.append(rowAt(filtered[i],i));
    if (end < total) rows.append(spacer((total - end) * height));
    body.replaceChildren(rows);
  }

  function scheduleWindow() {
    if (frame) return;
    frame = requestAnimationFrame(() => { frame = 0; renderWindow(); });
  }

  function setOptions(select, choices, placeholder) {
    const previous = select.value;
    select.replaceChildren(new Option(placeholder,''));
    for (const [value,label] of choices) select.add(new Option(label,value));
    if (choices.some(([value]) => value === previous)) select.value = previous;
  }

  function fillFacets() {
    const counts = new Map();
    indexGroups = new Map();
    for (const entry of items) {
      counts.set(entry.asset,(counts.get(entry.asset) || 0) + 1);
      if (!entry.indexKey) continue;
      const group = indexGroups.get(entry.indexKey) || {label:entry.indexCode || entry.indexKey,hasName:false,count:0};
      if (!group.hasName && entry.indexName) {
        group.label = entry.indexName;
        group.hasName = true;
      }
      group.count++;
      indexGroups.set(entry.indexKey,group);
    }
    const types = byId('etf-asset-types');
    types.replaceChildren();
    for (const [value,label] of assetLabels) {
      const button = node('button',label);
      button.type = 'button';
      button.dataset.asset = value;
      const count = value ? counts.get(value) || 0 : items.length;
      button.title = label + ' · ' + number.format(count) + ' 只';
      button.setAttribute('aria-pressed',String(selectedAsset === value));
      types.append(button);
    }
    for (const [select,field,key,label] of [[investmentSelect,'etf-investment-field','investment','全部市场'],
      [themeSelect,'etf-theme-field','theme','全部主题']]) {
      const values = [...new Set(items.map(entry => entry[key]).filter(Boolean))].sort((a,b) => a.localeCompare(b,'zh-CN'));
      setOptions(select,values.map(value => [value,value]),label);
      byId(field).hidden = !values.length;
    }
    const groups = [...indexGroups].filter(([,group]) => group.count >= 2)
      .sort(([,a],[,b]) => b.count - a.count || a.label.localeCompare(b.label,'zh-CN'));
    setOptions(indexSelect,groups.map(([key,group]) => [key,group.label + '（' + group.count + ' 只）']),'全部跟踪指数');
    indexSelect.disabled = !groups.length;
  }

  function clearFilters(index = '') {
    selectedAsset = '';
    searchInput.value = '';
    marketSelect.value = '';
    investmentSelect.value = '';
    themeSelect.value = '';
    indexSelect.value = index;
    filterRows();
  }

  function filterRows(resetScroll = true) {
    const words = searchInput.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    filtered = items.filter(entry => (!marketSelect.value || marketSelect.value === entry.market)
      && (!selectedAsset || entry.asset === selectedAsset)
      && (!investmentSelect.value || entry.investment === investmentSelect.value)
      && (!themeSelect.value || entry.theme === themeSelect.value)
      && (!indexSelect.value || entry.indexKey === indexSelect.value)
      && words.every(word => entry.search.includes(word)));
    filtered.sort((a,b) => {
      const left = a[sort], right = b[sort];
      if (left == null && right != null) return 1;
      if (right == null && left != null) return -1;
      return (left - right) * direction || a.code.localeCompare(b.code);
    });
    if (resetScroll) scroller.scrollTop = 0;
    firstRender = -1;
    byId('etf-asset-types').querySelectorAll('[data-asset]').forEach(button => {
      button.setAttribute('aria-pressed',String(button.dataset.asset === selectedAsset));
    });
    for (const button of headings) {
      const selected = button.dataset.etfSort === sort;
      button.parentElement.setAttribute('aria-sort',selected ? (direction === -1 ? 'descending' : 'ascending') : 'none');
      button.querySelector('i').textContent = selected ? (direction === -1 ? '↓' : '↑') : '↕';
    }
    const total = number.format(items.length);
    const activeFacets = [selectedAsset,investmentSelect.value,themeSelect.value,indexSelect.value].filter(Boolean).length;
    facetToggle.textContent = activeFacets ? '筛选与对比 · ' + activeFacets : '筛选与对比';
    const hasFilters = Boolean(words.length || marketSelect.value || selectedAsset || investmentSelect.value
      || themeSelect.value || indexSelect.value);
    byId('etf-clear').hidden = !hasFilters;
    const fullCsiGroup = indexSelect.value === csi300 && filtered.length === indexGroups.get(csi300)?.count;
    byId('etf-csi300').hidden = (indexGroups.get(csi300)?.count || 0) < 2 || fullCsiGroup;
    const group = indexGroups.get(indexSelect.value);
    byId('etf-index-note').textContent = group
      ? group.label + ' · 已核对 ' + group.count + ' 只跟踪该指数的 ETF，当前显示 ' + filtered.length + ' 只。'
      : indexSelect.disabled ? '当前快照暂无可核对的同指数 ETF 组。' : '同指数比较仅列出已核对、且至少有两只 ETF 跟踪的指数。';
    byId('etf-count').textContent = loaded ? (hasFilters
      ? '匹配 ' + number.format(filtered.length) + ' / ' + total + ' 只' : '共 ' + total + ' 只') : '';
    const empty = byId('etf-empty');
    empty.hidden = filtered.length > 0;
    empty.textContent = !loaded && loading ? '正在读取 ETF…' : items.length ? '没有匹配的 ETF'
      : running ? '正在获取首份 ETF 快照…' : loaded ? '暂无 ETF 快照，可使用顶部按钮更新。' : '暂无可显示的 ETF 快照';
    scroller.querySelector('table').setAttribute('aria-rowcount', String(filtered.length + 1));
    renderWindow();
  }

  function safeUrl(href) {
    try {
      const url = new URL(href);
      return ['https:','http:'].includes(url.protocol) ? url.href : '';
    } catch { return ''; }
  }

  function sourceLink(label, href) {
    const url = safeUrl(href);
    if (!url) return node('span',label);
    const link = node('a',label);
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
  }

  function showMeta(meta) {
    let fetched = String(meta.fetched_at || '');
    if (fetched && /(?:Z|[+-]\d\d:?\d\d)$/i.test(fetched) && Number.isFinite(Date.parse(fetched))) {
      fetched = new Date(fetched).toLocaleString('sv-SE',{timeZone:'Asia/Shanghai'});
    }
    const hasTime = items.some(entry => entry.time);
    const quotes = finite(meta.coverage?.available_prices ?? meta.quoted_count);
    byId('etf-asof').textContent = [meta.quote_date ? '行情日期 ' + meta.quote_date : !hasTime ? missingTime : '行情时间见各基金',
      fetched ? '快照采集 ' + fetched.replace('T',' ').slice(0,19) + '（北京时间）' : '',
      quotes != null && quotes < items.length ? number.format(quotes) + ' 只有价格，' + number.format(items.length - quotes) + ' 只暂无价格' : ''
    ].filter(Boolean).join('　·　');
    const source = byId('etf-source');
    source.replaceChildren();
    if (!meta.source) return;
    const rosters = Object.entries(meta.coverage?.roster_urls || {});
    if (rosters.length) {
      source.append('基金名录　');
      rosters.forEach(([label,url],i) => {
        if (i) source.append('、');
        source.append(sourceLink(label,url));
      });
      const quoteSource = meta.source.split('、').find(part => part.includes('新浪')) || 'ETF 行情';
      source.append('　·　行情　',sourceLink(quoteSource,meta.source_url),'　·');
    } else source.append('数据来源　',sourceLink(meta.source,meta.source_url),'　·');
  }

  function notice(message, error = false, retry = false) {
    byId('etf-message').textContent = message;
    byId('etf-status').hidden = !message;
    byId('etf-status').classList.toggle('etf-error',error);
    byId('etf-retry').hidden = !retry;
  }

  function syncButtons() {
    etfUpdate.disabled = running || submitting || loading;
    updateLabel.textContent = running || submitting ? '更新中…' : updateText;
  }

  async function api(path, options) {
    const response = await fetch(path,{cache:'no-store',...options});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || data.message || '请求失败（' + response.status + '）');
    return data;
  }

  function schedulePoll(delay = 1500) {
    clearTimeout(pollTimer);
    if (running && page === 'etf') pollTimer = setTimeout(poll,delay);
  }

  function applyStatus(status = {}) {
    running = status.state === 'running';
    syncButtons();
    const failed = status.state === 'failed';
    const fallback = running ? '正在更新 ETF 快照…' : failed ? 'ETF 行情更新失败，可再次更新。' : '';
    notice(status.state === 'idle' ? '' : status.message || fallback,failed);
    schedulePoll();
  }

  function loadCatalog() {
    if (!catalogRequest) catalogRequest = readCatalog().finally(() => { catalogRequest = null; });
    return catalogRequest;
  }

  async function readCatalog() {
    loading = true;
    syncButtons();
    scroller.setAttribute('aria-busy','true');
    try {
      const data = await api('/api/etfs');
      if (!Array.isArray(data.items)) throw new Error('列表数据格式异常');
      const replacing = loaded;
      items = data.items.map(prepare);
      loaded = true;
      fillFacets();
      showMeta(data.meta || {});
      applyStatus(data.status);
      filterRows(!replacing);
      window.dispatchEvent(new Event('market-data-change'));
      if (deepFund && page === 'etf') {
        const entry = items.find(row => row.symbol === deepFund);
        deepFund = null;
        if (entry) openHoldings(entry);
      }
    } catch (e) {
      notice('ETF 快照读取失败。' + e.message,true,true);
      if (!loaded) {
        byId('etf-asof').textContent = '本地快照读取失败';
        byId('etf-empty').textContent = '暂无可显示的 ETF 快照';
      }
    } finally {
      loading = false;
      syncButtons();
      scroller.setAttribute('aria-busy','false');
    }
  }

  async function poll() {
    if (!running || page !== 'etf') return;
    try {
      const data = await api('/api/etfs/status');
      applyStatus(data);
      if (data.state === 'done' || data.state === 'idle') await loadCatalog();
      else if (!items.length) filterRows(false);
    } catch (e) {
      notice('ETF 更新状态读取失败，正在重试。' + e.message,true);
      schedulePoll(4500);
    }
  }

  async function update() {
    if (running || submitting || loading) return;
    submitting = true;
    syncButtons();
    try {
      await api('/api/etfs/update',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
      applyStatus({state:'running',message:'正在更新 ETF 快照…'});
    } catch (e) {
      notice('ETF 更新请求失败。' + e.message,true,true);
    } finally {
      submitting = false;
      syncButtons();
    }
  }

  function switchPage(next, writeUrl) {
    if (next === page) return;
    if (page) scrollYByPage[page] = window.scrollY;
    page = next;
    const active = page === 'etf';
    for (const asset of assets) {
      const tab = byId(asset+'-tab');
      byId(asset+'-view').hidden = asset !== page;
      byId(asset === 'stock' ? 'update' : asset+'-update').hidden = asset !== page;
      tab.setAttribute('aria-selected',String(asset === page));
      tab.tabIndex = asset === page ? 0 : -1;
    }
    const futures = page === 'futures';
    document.querySelector('.mast-title').textContent = futures ? '国内期货' : '沪深市场';
    document.title = futures ? '国内期货价格 · 行情簿' : active ? '沪深场内 ETF · 行情簿' : originalTitle;
    window.futuresUI.activate(futures);
    if (writeUrl) {
      const url = new URL(location.href);
      if (page !== 'stock') url.searchParams.set('view',page);
      else url.searchParams.delete('view');
      history.replaceState(history.state,'',url);
    }
    if (active) {
      if (!loaded) loadCatalog();
      else { renderWindow(); schedulePoll(100); }
    } else clearTimeout(pollTimer);
    if (writeUrl) window.scrollTo(0,scrollYByPage[page]);
  }

  for (const [index,asset] of assets.entries()) {
    const tab = byId(asset+'-tab');
    tab.addEventListener('click',() => switchPage(asset,true));
    tab.addEventListener('keydown',event => {
      const {key} = event;
      if (!['Home','End','ArrowRight','ArrowLeft'].includes(key)) return;
      event.preventDefault();
      const next = key === 'Home' ? 0 : key === 'End' ? assets.length-1 :
        (index + (key === 'ArrowRight' ? 1 : -1) + assets.length) % assets.length;
      switchPage(assets[next],true);
      byId(assets[next]+'-tab').focus({preventScroll:true});
    });
  }
  for (const button of headings) button.addEventListener('click',() => {
    const next = button.dataset.etfSort;
    direction = sort === next ? -direction : next === 'spread' ? 1 : -1;
    sort = next;
    filterRows();
  });
  searchInput.addEventListener('input',() => filterRows());
  for (const select of [marketSelect,investmentSelect,themeSelect,indexSelect]) {
    select.addEventListener('change',() => filterRows());
  }
  byId('etf-asset-types').addEventListener('click',event => {
    const button = event.target.closest('[data-asset]');
    if (!button) return;
    selectedAsset = button.dataset.asset;
    filterRows();
  });
  byId('etf-csi300').addEventListener('click',() => clearFilters(csi300));
  byId('etf-clear').addEventListener('click',() => clearFilters());
  scroller.addEventListener('scroll',scheduleWindow,{passive:true});
  new ResizeObserver(scheduleWindow).observe(scroller);
  byId('etf-top').addEventListener('click',() => { scroller.scrollTop = 0; scroller.focus({preventScroll:true}); });
  byId('etf-retry').addEventListener('click',loadCatalog);
  etfUpdate.addEventListener('click',update);
  window.etfUI = {active:() => page === 'etf',update,refresh:async () => {
    if (catalogRequest) await catalogRequest;
    return loadCatalog();
  }};
  const pageFromUrl = () => {
    const view = new URL(location.href).searchParams.get('view');
    return assets.includes(view) ? view : 'stock';
  };
  window.addEventListener('popstate',() => switchPage(pageFromUrl(),false));
  switchPage(pageFromUrl(),false);
})();
