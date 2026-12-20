'use strict';
const $ = id => document.getElementById(id);
const state = {sort:'change', order:'desc', q:$('search').value.trim(), version:'', symbol:'', period:'both'};
const count = new Intl.NumberFormat('zh-CN');
const grade = n => n > 0 ? 'up' : n < 0 ? 'down' : '';
const valid = n => n !== null && n !== undefined && n !== '' && Number.isFinite(Number(n));
const price = n => valid(n) ? Number(n).toFixed(2) : '—';
const stockName = row => String(row['名称'] || '').normalize('NFKC').replace(/\s+/gu, '');
const percent = n => valid(n) ? (Number(n) > 0 ? '+' : '') + Number(n).toFixed(2) + '%' : '—';
const write = (id, text) => { $(id).textContent = text; };
function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}
let detailRequest = 0, detail = null, selectedBar = -1, plotted = [];
let extrasController, extrasTimer, minuteContext, minuteError = '';
async function api(url, options) {
  const response = await fetch(url, options);
  const payload = await response.json();
  if (!response.ok) throw Object.assign(new Error(payload.error || '请求失败'), {status:response.status});
  return payload;
}
function note(message, error = false) {
  const el = $('update-status');
  el.hidden = !message;
  el.dataset.error = String(error);
  el.textContent = message;
}
const batchSize = 100;
const scroller = $('scroller');
const tbody = $('rows');
const mobile = matchMedia('(max-width:740px)');
let list, frame = 0, listPageY = 0, mobileOffset = 0, viewingWatch = false;

function batchQuery(current, page) {
  const query = new URLSearchParams({...current.query, page_size:batchSize, page});
  if (page === 1 && current.focus) query.set('focus',current.focus);
  if (page > 1 && current.revision != null) query.set('volume_revision',current.revision);
  return api('/api/stocks?' + query, {signal:current.controller.signal});
}

function stockRow(row, index) {
  const tr = element('tr');
  tr.dataset.index = index;
  tr.setAttribute('aria-rowindex', index + 2);
  if (!row) {
    tr.className = 'loading-row';
    tr.setAttribute('aria-hidden','true');
    for (let i = 0; i < 3; i++) {
      const td = element('td');
      td.append(element('span', undefined, 'skeleton'));
      tr.append(td);
    }
    return tr;
  }
  const code = row['代码'];
  tr.dataset.symbol = code;
  tr.classList.toggle('selected', code === state.symbol);
  const cell = element('td'), identity = element('div',undefined,'stock-id');
  const name = stockName(row);
  const link = element('button', name, 'stock-link');
  link.setAttribute('aria-label', '查看' + name + '分钟图');
  identity.append(link, element('small', code.toUpperCase()));
  const business = element('span', row['主营业务'] || '主营业务待补充', 'short-business');
  business.title = business.textContent;
  cell.append(identity,business);
  const reason = window.screenControls?.reasons(row);
  if (reason) {
    tr.classList.add('qualified');
    const summary = element('small',reason,'qualifier');
    summary.title = reason;
    cell.append(summary);
  }
  tr.append(cell,element('td',price(row['最新价'])),element('td',percent(row['涨跌幅']),grade(row['涨跌幅'])));
  return tr;
}

function space(height) {
  const tr = element('tr',undefined,'stock-space'), td = element('td');
  tr.setAttribute('aria-hidden','true');
  td.colSpan = 3;
  td.style.height = height + 'px';
  tr.append(td);
  return tr;
}

async function fetchBatch(current, page) {
  if (current.pages.has(page) || current.pending.has(page) || current.failed.has(page)) return;
  current.pending.add(page);
  try {
    const data = await batchQuery(current,page);
    if (current !== list) return;
    if (data.meta.id !== state.version) return loadList(true);
    current.pages.set(page,data.items);
    renderWindow(true);
  } catch (error) {
    if (current !== list || error.name === 'AbortError') return;
    if (error.status === 409) return loadList(true);
    current.failed.add(page);
    $('list-error').hidden = false;
  } finally {
    current.pending.delete(page);
  }
}

function renderWindow(force = false) {
  if (!list?.ready || !scroller.clientHeight) return;
  const height = parseFloat(getComputedStyle(scroller).getPropertyValue('--stock-row-height'));
  const total = list.total;
  const visible = scroller.clientHeight - scroller.querySelector('thead').offsetHeight;
  const first = Math.max(0, Math.min(total - 1, Math.floor(scroller.scrollTop / height)));
  const last = Math.min(total, Math.ceil((scroller.scrollTop + visible) / height));
  const start = Math.max(0,first - 8), end = Math.min(total,last + 8);
  write('range', total ? '显示 ' + count.format(first + 1) + '–' + count.format(last) + ' / ' + count.format(total) + ' 只' : '共 0 只');
  $('to-top').disabled = first === 0;
  if (!force && list.start === start && list.end === end) return;
  list.start = start;
  list.end = end;
  const focused = tbody.contains(document.activeElement) ? document.activeElement.closest('tr')?.dataset.symbol : null;
  const fragment = document.createDocumentFragment();
  if (start) fragment.append(space(start * height));
  for (let i = start; i < end; i++) {
    const batch = list.pages.get(Math.floor(i / batchSize) + 1);
    fragment.append(stockRow(batch?.[i % batchSize],i));
  }
  if (end < total) fragment.append(space((total - end) * height));
  tbody.replaceChildren(fragment);
  if (focused) {
    const target = tbody.querySelector('tr[data-symbol="' + focused + '"] button') || scroller;
    target.focus({preventScroll:true});
  }
  // Prefetch the adjoining rows before the user reaches a batch boundary.
  const from = Math.floor(Math.max(0,start - 20) / batchSize) + 1;
  const through = Math.ceil(Math.min(total,end + 20) / batchSize);
  for (let page = from; page <= through; page++) fetchBatch(list,page);
}
function scheduleWindow() {
  if (frame) return;
  frame = requestAnimationFrame(() => { frame = 0; renderWindow(); });
}
scroller.addEventListener('scroll',scheduleWindow,{passive:true});
new ResizeObserver(scheduleWindow).observe(scroller);

async function loadList(preserve = false) {
  list?.controller.abort();
  const filters = {...window.screenControls?.query(), q:state.q};
  const current = {filters,focus:preserve ? state.symbol : '',query:{...filters,sort:state.sort,order:state.order},controller:new AbortController(),
    pages:new Map(),pending:new Set(),failed:new Set(),ready:false,total:0};
  list = current;
  $('list-error').hidden = true;
  scroller.setAttribute('aria-busy','true');
  try {
    const data = await batchQuery(current,1);
    if (list !== current) return;
    const oldVersion = state.version;
    state.version = data.meta.id || '';
    current.pages.set(1,data.items);
    current.total = data.total;
    current.ready = true;
    current.revision = data.volume_screen?.revision;
    window.screenControls?.updateVolume?.(data.volume_screen);
    if (!data.meta.preview && (!data.volume_screen || data.volume_screen.local_ready)) {
      window.signalReview?.capture(filters,state.version,String(current.revision ?? ''));
    } else window.signalReview?.capture({},state.version);
    window.screenControls?.updateSectors(data.sectors || []);
    if (state.version !== oldVersion) {
      window.watchUI?.refresh();
      window.dispatchEvent(new Event('market-data-change'));
    }
    const stamp = (data.meta.snapshot_file_mtime_beijing || '').slice(0,19).replace('T',' ');
    write('asof', stamp ? '交易日 ' + data.meta.date + '　·　快照采集 ' + stamp + ' 北京时间'
      + (data.meta.preview ? '　·　分钟图同步中，点选可优先加载' : '') : '尚无本地快照，可手动更新行情');
    const breadth = data.daily_breadth;
    write('breadth-date', breadth?.date || '暂无行情快照');
    $('breadth-date').dateTime = breadth?.date || '';
    for (const [id,key] of [['up','up'],['down','down'],['flat','flat'],['count','total'],['breadth-missing','unavailable']]) {
      write(id, breadth ? count.format(breadth[key]) : '—');
    }
    $('cutoff-counts').hidden = !data.volume_screen?.local_ready;
    if (!$('cutoff-counts').hidden) {
      write('cutoff-counts', filters.cutoff + ' 股票池 · 上涨 ' + count.format(data.up) + ' 只 · 下跌 '
        + count.format(data.down) + ' 只 · 平盘 ' + count.format(data.flat) + ' 只');
    }
    write('matches',count.format(data.total) + ' 只' + (filters.cutoff ? ' · ' + filters.cutoff + ' 截面' : ''));
    $('price-head').querySelector('button').firstChild.textContent = filters.cutoff ? filters.cutoff + ' 价 ' : '快照价 ';
    for (const button of document.querySelectorAll('[data-sort]')) {
      const active = button.dataset.sort === state.sort;
      button.parentElement.setAttribute('aria-sort',active ? (state.order === 'desc' ? 'descending' : 'ascending') : 'none');
      button.querySelector('span').textContent = active ? (state.order === 'desc' ? '↓' : '↑') : '↕';
    }
    if (!preserve) scroller.scrollTop = 0;
    scroller.querySelector('table').setAttribute('aria-rowcount',data.total + 1);
    $('list-note').hidden = data.total > 0;
    write('list-note',data.volume_screen && !data.volume_screen.local_ready ? '正在准备时点行情，进度见筛选条件。'
      : data.meta.selected_count ? '没有匹配的股票' : '暂无股票快照');
    $('detail').hidden = !data.total;
    renderWindow(true);
    if (!data.total) {
      detailRequest++;
      cancelExtras();
      window.watchUI?.show(null);
      window.reverseHoldings?.show(null);
      state.symbol = '';
      detail = null;
      if (mobile.matches && $('desk').dataset.view === 'detail') returnToList();
    } else if (!preserve || !state.symbol || (!viewingWatch && data.focus_matches === false)) {
      viewingWatch = false;
      const first = data.items[0]['代码'];
      if (first !== state.symbol || state.version !== oldVersion || !detail) await showStock(first);
      else showScreenContext(detail.stock);
    } else if (oldVersion !== state.version) {
      await showStock(state.symbol);
    } else if (detail) showScreenContext(detail.stock);
  } catch (error) {
    if (current !== list || error.name === 'AbortError') return;
    $('list-error').hidden = false;
    $('list-note').hidden = true;
  } finally {
    if (current === list) scroller.setAttribute('aria-busy','false');
  }
}

window.addEventListener('screen-capture-stale', event => {
  const expected = event.detail;
  if (!expected || state.version !== expected.version || !list?.ready) return;
  const filters = {...list.filters};
  if (!filters.q) delete filters.q;
  const keys = new Set([...Object.keys(filters), ...Object.keys(expected.filters)]);
  if ([...keys].every(key => String(filters[key] ?? '') === String(expected.filters[key] ?? ''))) loadList(true);
});

$('list-retry').onclick = () => {
  if (!list?.ready) return loadList();
  list.failed.clear();
  $('list-error').hidden = true;
  renderWindow(true);
};
$('to-top').onclick = () => { scroller.scrollTop = 0; scroller.focus({preventScroll:true}); };
$('jump-to-stocks').onclick = () => {
  scroller.focus({preventScroll:true});
  scroller.scrollIntoView({block:'start'});
};
function returnToList() {
  $('desk').dataset.view = 'list';
  scroller.scrollTop = mobileOffset;
  renderWindow(true);
  window.scrollTo(0,listPageY);
  const active = tbody.querySelector('tr.selected button') || scroller;
  active.focus({preventScroll:true});
}
$('back-list').onclick = () => history.state?.stockDetail ? history.back() : returnToList();
window.addEventListener('popstate', () => {
  if (history.state?.stockDetail && mobile.matches && state.symbol) {
    $('desk').dataset.view = 'detail';
    $('detail').scrollIntoView({block:'start'});
  } else if ($('desk').dataset.view === 'detail') returnToList();
});
function openSelection(code,fromWatch = false) {
  viewingWatch = fromWatch;
  if (mobile.matches && $('desk').dataset.view !== 'detail') {
    listPageY = window.scrollY;
    mobileOffset = scroller.scrollTop;
    history.pushState({stockDetail:true},'');
    $('desk').dataset.view = 'detail';
    $('detail').hidden = false;
    $('detail').scrollIntoView({block:'start'});
    $('back-list').focus({preventScroll:true});
  }
  showStock(code);
}
tbody.addEventListener('click', event => {
  const code = event.target.closest('tr[data-symbol]')?.dataset.symbol;
  if (code && list?.ready) openSelection(code);
});
window.openWatchedStock = code => {
  openSelection(code,true);
  if (!mobile.matches) $('detail').scrollIntoView({block:'start'});
};

function showScreenContext(row) {
  const matchedRow = list?.filters.cutoff
    ? [...list.pages.values()].flat().find(item => item['代码'] === row['代码']) : row;
  const reason = viewingWatch || !matchedRow ? '' : window.screenControls?.reasons(matchedRow);
  $('screen-reason').hidden = !reason;
  write('screen-reason',reason ? '筛选依据　' + reason : '');
  window.watchUI?.show(row,state.version,list?.filters || {});
}
function setProfile(row) {
  write('name', stockName(row)); write('symbol', row['代码'].toUpperCase() + '  /  主板');
  write('price', price(row['最新价'])); write('change', percent(row['涨跌幅']));
  $('change').className = grade(row['涨跌幅']);
  write('business', row['主营业务'] || '资料暂缺');
  write('industry', row['申万行业'] || '资料暂缺');
  const concepts = row['概念板块'] || [];
  const more = concepts.some(c => /^([.…])+$/u.test(c));
  const chips = concepts.filter(c => !/^([.…])+$/u.test(c)).map(c => element('span', c));
  if (more) chips.push(element('small','来源仅列出部分概念','muted'));
  $('concepts').replaceChildren(...(chips.length ? chips : ['数据源未列出']));
  write('exchange', row['交易所']); write('access', row['交易权限']);
  write('profile-date', [row['资料来源'], row['业务资料时间']?.slice(0,10)].filter(Boolean).join(' · '));
  $('trading-note').hidden = !valid(row['成交量']) || Number(row['成交量']) !== 0;
}
async function showStock(code) {
  const ticket = ++detailRequest;
  cancelExtras();
  window.watchUI?.show(null);
  state.symbol = code;
  for (const tr of $('rows').children) tr.classList.toggle('selected', tr.dataset.symbol === code);
  $('detail').setAttribute('aria-busy','true');
  try {
    const result = await api('/api/minutes/' + code + '?version=' + encodeURIComponent(state.version));
    if (ticket !== detailRequest) return;
    detail = result;
    $('detail').hidden = false;
    selectedBar = -1;
    setProfile(result.stock);
    window.reverseHoldings?.show(code);
    showScreenContext(result.stock);
    write('quote-time',result.date + ' ' + (result.stock['时间戳'] || '时间未提供') + '（行情源）');
    write('trading-state','正在核对交易状态…');
    write('event-range','');
    write('event-state','正在读取披露记录…');
    $('event-items').replaceChildren();
    draw();
    extrasTimer = setTimeout(() => loadExtras(code,ticket,result.id),180);
  } catch (e) {
    if (ticket !== detailRequest) return;
    if (e.status === 409) return loadList(true);
    const first = list?.pages.get(1)?.[0]?.['代码'];
    if (e.status === 404 && first && first !== code) return showStock(first);
    detail = null; $('detail').hidden = true;
    if (mobile.matches && $('desk').dataset.view === 'detail') $('back-list').onclick();
    note('分钟图读取失败。' + e.message, true);
  } finally {
    if (ticket === detailRequest) $('detail').setAttribute('aria-busy','false');
  }
}
function cancelExtras() {
  clearTimeout(extrasTimer);
  extrasController?.abort();
  minuteContext = null;
  minuteError = '';
}
function referenceLink(text, url) {
  try {
    const parsed = new URL(url);
    if (!['https:','http:'].includes(parsed.protocol)) return element('span',text);
    const link = element('a',text);
    link.href = parsed.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
  } catch { return element('span',text); }
}
function showEvents(data) {
  const t = data.trading, a = data.announcements;
  $('trading-state').replaceChildren(element('strong',t.label), document.createTextNode('　' + t.date + ' · ' + t.detail + ' '),
    referenceLink(t.source || '核对来源',t.source_url));
  if (t.state === 'suspended' || t.state === 'resumed') $('trading-note').hidden = true;
  write('event-range',[a.from,a.to].filter(Boolean).join(' 至 '));
  $('event-state').replaceChildren(document.createTextNode((a.detail || (a.items.length ? '' : '本区间未检索到匹配公告')) + ' '),
    referenceLink(a.source || '披露来源',a.source_url));
  $('event-items').replaceChildren(...a.items.map(entry => {
    const li = element('li');
    li.append(element('time',entry.date));
    if (entry.category) li.append(element('small',entry.category,'event-category'));
    li.append(referenceLink(entry.title,entry.url));
    return li;
  }));
}
function loadExtras(code,ticket,version) {
  extrasController = new AbortController();
  const options = {signal:extrasController.signal};
  const suffix = '/' + code + '?version=' + encodeURIComponent(version);
  api('/api/context' + suffix,options).then(result => {
    if (ticket !== detailRequest) return;
    minuteContext = result;
    draw();
  }).catch(e => {
    if (ticket !== detailRequest || e.name === 'AbortError') return;
    minuteError = '量价参照暂缺。' + e.message;
    draw();
  });
  api('/api/events' + suffix,options).then(result => {
    if (ticket === detailRequest) showEvents(result);
  }).catch(e => {
    if (ticket !== detailRequest || e.name === 'AbortError') return;
    write('trading-state','交易状态待核实');
    write('event-state','披露来源暂不可用。' + e.message);
  });
}
function showMinuteContext(bar) {
  const values = minuteContext?.series?.[bar?.day];
  if (!bar || !values) {
    write('minute-info',!bar ? '所选区间缺少分钟行情' : minuteError || (minuteContext ? '该分钟缺少量价参照' : '正在读取分钟量价参照…'));
    write('minute-reason','');
    return;
  }
  const ratio = valid(values.amount_ratio) ? Number(values.amount_ratio).toFixed(2) + ' 倍'
    : '样本 ' + values.reference_count + '/5';
  write('minute-info',bar.day.slice(5,16) + '　当日成交均价 ' + price(values.vwap) + ' 元　·　前五日同刻成交额比 ' + ratio);
  const summary = minuteContext.dates?.[bar.day.slice(0,10)];
  const issues = [!valid(values.vwap) && summary?.vwap_reason, !valid(values.amount_ratio) && summary?.reason].filter(Boolean);
  write('minute-reason',issues.join('。') || '按当日累计成交额 ÷ 前五个交易日同一时刻累计成交额均值计算。');
  $('minute-info').title = '历史参考交易日　' + (summary?.reference_dates || []).join('、');
}
const canvas = $('chart');
const ctx = canvas.getContext('2d');
function minutePosition(time) {
  const minutes = Number(time.slice(11,13)) * 60 + Number(time.slice(14,16));
  return minutes <= 690 ? minutes - 570 : minutes - 780 + 122;
}
function draw() {
  if (!detail || $('detail').hidden) return;
  const days = state.period === 'both' ? [detail.previous, detail.date] : [detail[state.period]];
  const bars = detail.bars.filter(b => days.includes(b.day.slice(0,10)));
  const missing = days.filter(d => !bars.some(b => b.day.startsWith(d)));
  write('chart-meta', days.join(' 至 ') + (missing.length ? '　·　' + missing.map(d => d.slice(5)).join('、') + ' 缺少分钟数据' : '') +
    (detail.stock['分钟提示'] ? '　·　' + detail.stock['分钟提示'] : ''));
  const w = canvas.clientWidth, h = canvas.clientHeight, dpr = window.devicePixelRatio || 1;
  if (!w || !h) return;
  if (canvas.width !== Math.round(w*dpr) || canvas.height !== Math.round(h*dpr)) {
    canvas.width = Math.round(w*dpr); canvas.height = Math.round(h*dpr);
  }
  ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,w,h);
  const picked = bars[selectedBar];
  showMinuteContext(picked || bars[bars.length-1]);
  write('readout', picked ? picked.day.slice(5,16) + '　开 ' + price(picked.open) + '　高 ' + price(picked.high) +
    '　低 ' + price(picked.low) + '　收 ' + price(picked.close) + '　量 ' + count.format(Number(picked.volume)) + ' 股'
    : '移动到图上或使用左右方向键，查看每分钟的开高低收和成交量');
  $('chart-note').hidden = bars.length > 0;
  write('chart-note','所选交易日暂无分钟行情');
  plotted = [];
  if (!bars.length) return;
  const x0 = 47, right = w-14, top = 12, bottom = Math.round(h*.65);
  const volTop = bottom + 14, volBottom = h-38;
  const dayGap = days.length === 2 ? 12 : 0, dayWidth = (right-x0-dayGap)/days.length;
  const x = (day, minute) => x0 + days.indexOf(day)*(dayWidth+dayGap) + minute/242*dayWidth;
  const reference = Number(detail.stock['最新价']);
  const markPrice = days.includes(detail.date) && valid(detail.stock['最新价']) && reference > 0;
  let low = Math.min(...bars.map(b => Number(b.low))), high = Math.max(...bars.map(b => Number(b.high)));
  const curve = $('vwap-toggle').checked && minuteContext?.series;
  if (curve) for (const bar of bars) {
    const v = curve[bar.day]?.vwap;
    if (valid(v)) { low = Math.min(low,v); high = Math.max(high,v); }
  }
  if (markPrice) { low = Math.min(low,reference); high = Math.max(high,reference); }
  const pad = Math.max((high-low)*.09, .006); low -= pad; high += pad;
  const y = v => bottom-(Number(v)-low)/(high-low)*(bottom-top);
  const maxVol = Math.max(1,...bars.map(b => Number(b.volume)));
  function line(x1,y1,x2,y2,color) {
    ctx.beginPath(); ctx.strokeStyle=color; ctx.lineWidth=1; ctx.moveTo(x1,y1); ctx.lineTo(x2,y2); ctx.stroke();
  }
  function label(text,x,y,align='left',color='#61767a') {
    ctx.fillStyle=color; ctx.textAlign=align; ctx.font='11px "Segoe UI","Microsoft YaHei",sans-serif'; ctx.fillText(text,x,y);
  }
  for (let i=0;i<5;i++) {
    const val = low+(high-low)*i/4;
    line(x0,y(val),right,y(val),'#e0e8e6'); label(val.toFixed(2),x0-5,y(val)+4,'right');
  }
  label('量 / 股',x0-5,volTop+8,'right'); line(x0,volBottom,right,volBottom,'#dce7e5');
  for (const day of days) {
    const start=x(day,0), mid=x(day,121), end=x(day,242);
    ctx.setLineDash([2,4]); line(mid,top,mid,volBottom,'#bdd0cd'); ctx.setLineDash([]);
    label('09:30',start,volBottom+13);
    if (dayWidth>165) label('午休',mid,volBottom+13,'center');
    label('15:00',end,volBottom+13,'right'); label(day.slice(5),mid,volBottom+29,'center','#375653');
  }
  if (days.length>1) {
    const split=x(days[0],242)+dayGap/2;
    line(split,top,split,volBottom,'#a8bcb9');
  }
  const bw = Math.max(.7,dayWidth/243*.78);
  for (const b of bars) {
    const xx=x(b.day.slice(0,10),minutePosition(b.day)), co=Number(b.close), op=Number(b.open);
    const color=co>op?'#b94838':co<op?'#087963':'#667c80';
    line(xx,y(b.high),xx,y(b.low),color); ctx.fillStyle=color;
    ctx.fillRect(xx-bw/2,Math.min(y(op),y(co)),bw,Math.max(1,Math.abs(y(op)-y(co))));
    const height=Number(b.volume)/maxVol*(volBottom-volTop);
    ctx.globalAlpha=.68; ctx.fillRect(xx-bw/2,volBottom-height,bw,height); ctx.globalAlpha=1; plotted.push(xx);
  }
  if (curve) {
    let previousDay;
    ctx.beginPath(); ctx.strokeStyle = '#ad7219'; ctx.lineWidth = 1.6;
    bars.forEach((bar,i) => {
      const day = bar.day.slice(0,10), value = curve[bar.day]?.vwap;
      if (!valid(value)) { previousDay = null; return; }
      if (day === previousDay) ctx.lineTo(plotted[i],y(value));
      else ctx.moveTo(plotted[i],y(value));
      previousDay = day;
    });
    ctx.stroke();
  }
  if (markPrice) {
    const yy=y(reference);
    ctx.setLineDash([4,4]); line(x0,yy,right,yy,'#456a6b'); ctx.setLineDash([]);
    ctx.fillStyle='#214f50'; ctx.fillRect(0,yy-8,x0,16);
    label(price(reference),x0-4,yy+4,'right','white');
  }
  if (picked) { ctx.setLineDash([2,2]); line(plotted[selectedBar],top,plotted[selectedBar],volBottom,'#243e46'); ctx.setLineDash([]); }
}
canvas.addEventListener('pointermove', e => {
  if (!plotted.length) return;
  const xx=e.clientX-canvas.getBoundingClientRect().left;
  const index=plotted.reduce((best,v,i) => Math.abs(v-xx)<Math.abs(plotted[best]-xx)?i:best,0);
  if (index!==selectedBar) { selectedBar=index; draw(); }
});
canvas.addEventListener('pointerleave', () => { selectedBar=-1; draw(); });
canvas.addEventListener('keydown', e => {
  if (plotted.length && ['ArrowRight','ArrowLeft'].includes(e.key)) {
    e.preventDefault(); selectedBar=Math.min(plotted.length-1,Math.max(0,selectedBar+(e.key==='ArrowRight'?1:-1))); draw();
  }
});
new ResizeObserver(draw).observe(canvas);
$('vwap-toggle').onchange = draw;
for (const btn of document.querySelectorAll('[data-period]')) btn.onclick = () => {
  state.period=btn.dataset.period; selectedBar=-1;
  for (const item of $('periods').children) item.setAttribute('aria-pressed',String(item===btn));
  draw();
};
for (const btn of document.querySelectorAll('[data-sort]')) btn.onclick = () => {
  state.order=state.sort===btn.dataset.sort && state.order==='desc'?'asc':'desc';
  state.sort=btn.dataset.sort; loadList();
};
let debounce;
$('search').addEventListener('input', () => {
  clearTimeout(debounce); debounce=setTimeout(() => { state.q=$('search').value.trim(); loadList(); },150);
});
let pollTimer, pollTicket = 0;
function setUpdateState(running) {
  $('update').disabled = running;
  write('update-label',running ? '更新中…' : '更新行情');
}
async function poll() {
  const ticket = ++pollTicket;
  clearTimeout(pollTimer);
  let delay = 2500;
  try {
    const s=await api('/api/status');
    if (ticket !== pollTicket) return;
    const running=s.state==='running';
    const waitingQuotes = running && (!s.preview_id || s.refreshing);
    if (waitingQuotes) delay = 400;
    setUpdateState(Boolean(waitingQuotes));
    const cutoff = list?.filters.cutoff;
    const message = cutoff && s.preview_id ? '正在同步分钟图，时点筛选暂用上次完整行情' : s.message;
    if (s.state!=='idle') note(message+(running && s.total ? '　'+count.format(s.done)+' / '+count.format(s.total):''),s.state==='failed');
    const target = s.published_id || (!cutoff && s.preview_id);
    const expired = state.version.startsWith('preview-') && !s.preview_id;
    if ((target && target !== state.version || expired) && (list?.ready || !$('list-error').hidden)) loadList(true);
  } catch (e) {
    if (ticket === pollTicket) note('连接本地服务失败。'+e.message,true);
  } finally {
    if (ticket === pollTicket) pollTimer = setTimeout(poll,delay);
  }
}
$('update').onclick=async () => {
  setUpdateState(true);
  note('正在获取行情快照…');
  try { await api('/api/update',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}); await poll(); }
  catch (e) { setUpdateState(false); note(e.message,true); await poll(); }
};
loadList();
poll();
