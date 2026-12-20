'use strict';

(() => {
  const panel = document.getElementById('screen-controls');
  const search = document.getElementById('search');
  if (!panel || !search) return;

  const storageKey = 'ashare-dashboard.screen-presets.v1';
  const fields = new Map();
  const numbers = ['min_amount', 'min_change', 'max_change', 'min_excess', 'min_price', 'max_price',
    'min_snapshot_price', 'max_snapshot_price', 'min_amount_ratio'];
  const nonnegative = new Set(['min_amount', 'min_price', 'max_price','min_snapshot_price','max_snapshot_price','min_amount_ratio']);
  const clocks = ['09:45','10:00','10:30','11:00','11:30','13:30','14:00','14:30','15:00'];
  const labels = {min_amount:'成交额下限', min_change:'涨跌幅下限', max_change:'涨跌幅上限',
    min_excess:'行业超额下限', min_price:'所选时点价格下限', max_price:'所选时点价格上限',
    min_snapshot_price:'快照价下限', max_snapshot_price:'快照价上限', min_amount_ratio:'五日同刻成交额倍数下限'};
  const searchFields = ['代码', '名称', '交易所', '主营业务', '申万行业', '概念板块'];
  let committed = {}, timer, sectors = [], sectorSignature, activePreset = '', presets = [];

  function node(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (className) el.className = className;
    return el;
  }
  function button(text, className) {
    const el = node('button', text, className);
    el.type = 'button';
    return el;
  }
  function option(value, label = value) {
    const el = node('option', label);
    el.value = value;
    return el;
  }
  function toggleButton(label, target) {
    const el = button(label, 'sc-tool');
    el.setAttribute('aria-controls', target.id);
    el.setAttribute('aria-expanded', 'false');
    el.onclick = () => {
      target.hidden = !target.hidden;
      el.setAttribute('aria-expanded', String(!target.hidden));
    };
    return el;
  }

  function numericField(key, placeholder) {
    const input = node('input');
    input.id = 'screen-' + key;
    input.type = 'number';
    input.step = 'any';
    if (nonnegative.has(key)) input.min = '0';
    input.placeholder = placeholder;
    input.setAttribute('aria-label', labels[key] + (key === 'min_amount' ? '（亿元）' :
      key.endsWith('price') ? '（元）' : key === 'min_excess' ? '（百分点）' : key === 'min_amount_ratio' ? '（倍）' : '（%）'));
    input.setAttribute('aria-describedby', 'screen-validation');
    fields.set(key, input);
    return input;
  }
  function fieldGroup(title, ...inputs) {
    const group = node('div', undefined, 'sc-group');
    const label = node('label', title);
    label.htmlFor = inputs[0].id;
    const controls = node('div', undefined, 'sc-field');
    for (const input of inputs) {
      if (controls.childElementCount) {
        const dash = node('span', '至');
        dash.setAttribute('aria-hidden', 'true');
        controls.append(dash);
      }
      controls.append(input);
    }
    group.append(label, controls);
    return group;
  }
  const primary = node('div', undefined, 'sc-fields sc-primary');
  const snapshotRange = fieldGroup('快照价范围（元）', numericField('min_snapshot_price', '下限'), numericField('max_snapshot_price', '上限'));
  snapshotRange.title = '使用最近一次行情快照的价格，包含上下限。留空的一侧不限。';
  primary.append(snapshotRange,
    fieldGroup('涨跌幅区间（%）', numericField('min_change', '下限'), numericField('max_change', '上限')),
    fieldGroup('成交额下限（亿元）', numericField('min_amount', '不限')),
    fieldGroup('行业超额下限（百分点）', numericField('min_excess', '不限')));
  fields.get('min_excess').title = '个股涨跌幅减去本股票池同行业中位数。行业至少有 5 只有效样本时计算。';

  const timed = node('div', undefined, 'sc-fields sc-timed');
  const cutoff = node('select');
  cutoff.id = 'screen-cutoff';
  cutoff.append(option('', '行情快照'), ...clocks.map(clock => option(clock, '截至 ' + clock)));
  const ratioInput = numericField('min_amount_ratio', '如 1.5');
  ratioInput.title = '截至所选时点的累计成交额 ÷ 前五个交易日同刻累计成交额均值。';
  timed.append(fieldGroup('筛选时点（北京时间）', cutoff), fieldGroup('五日同刻成交额倍数下限', ratioInput));
  const volumeInfo = node('div', undefined, 'sc-volume-info');
  const volumeText = node('span');
  volumeText.setAttribute('role','status');
  const updateHistory = button('补全五日历史','sc-action');
  volumeInfo.append(volumeText,updateHistory);
  volumeInfo.hidden = true;
  let pollTimer, latestVolume, volumeRequest = 0;

  function displayVolume(data) {
    volumeInfo.hidden = !committed.cutoff;
    if (!committed.cutoff) return;
    if (!data) {
      volumeText.textContent = '正在读取 ' + committed.cutoff + ' 的量价和行业基准…';
      updateHistory.disabled = true;
      return;
    }
    const working = ['local','history'].includes(data.state);
    const progress = working ? ' · ' + (data.state === 'local' ? '读取分钟' : '补取历史') +
      ' ' + data.done + '/' + data.target : '';
    const base = data.local_ready ? '五日同刻倍数覆盖 ' + data.ready + '/' + data.total +
      ' 只，同刻价格覆盖 ' + data.price_ready + ' 只' : '正在准备全池同刻数据';
    volumeText.textContent = committed.cutoff + ' · ' + base + progress + (data.message ? ' · ' + data.message : '');
    volumeText.title = '价格、涨跌幅、累计成交额及行业超额均截至 ' + committed.cutoff +
      '。五日基准日：' + (data.reference_dates?.join('、') || '待确认') + '。需五日均有完整同刻累计成交额且均值大于零。';
    updateHistory.disabled = working || data.ready === data.total;
  }
  function updateVolume(data) {
    clearTimeout(pollTimer);
    ++volumeRequest;
    latestVolume = data?.cutoff === committed.cutoff ? data : undefined;
    displayVolume(latestVolume);
    if (latestVolume && ['local','history'].includes(latestVolume.state)) scheduleVolumePoll();
  }
  function scheduleVolumePoll() {
    const ticket = volumeRequest, clock = committed.cutoff;
    pollTimer = setTimeout(async () => {
      try {
        const data = await api('/api/volume/status?cutoff=' + encodeURIComponent(clock));
        if (ticket !== volumeRequest || clock !== committed.cutoff) return;
        if (latestVolume?.id !== data.id || (!latestVolume?.local_ready && data.local_ready) ||
            (latestVolume?.revision !== data.revision && data.state === 'ready')) return reload();
        displayVolume(data);
        if (['local','history'].includes(data.state)) scheduleVolumePoll();
      } catch (error) {
        if (ticket !== volumeRequest) return;
        volumeText.textContent = '无法读取历史补取进度：' + error.message;
        updateHistory.disabled = false;
      }
    }, 3000);
  }
  updateHistory.onclick = async () => {
    const clock = committed.cutoff, ticket = volumeRequest;
    updateHistory.disabled = true;
    try {
      await api('/api/volume/update',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
      if (clock === committed.cutoff && ticket === volumeRequest) reload();
    } catch (error) {
      if (ticket !== volumeRequest) return;
      volumeText.textContent = '补取失败：' + error.message;
      updateHistory.disabled = false;
    }
  };

  const advanced = node('div', undefined, 'sc-fields sc-advanced');
  advanced.id = 'screen-more';
  advanced.hidden = true;
  const industry = node('select');
  industry.id = 'screen-industry';
  industry.append(option('', '全部行业'));
  advanced.append(fieldGroup('所选时点价格（元）', numericField('min_price', '下限'), numericField('max_price', '上限')),
    fieldGroup('申万行业', industry));

  const saved = node('div', undefined, 'sc-presets');
  saved.id = 'screen-presets';
  saved.hidden = true;
  const chosen = node('select');
  chosen.setAttribute('aria-label', '选择已保存的筛选预设');
  const applySaved = button('应用', 'sc-action'), deleteSaved = button('删除', 'sc-action');
  const presetName = node('input');
  presetName.type = 'text';
  presetName.maxLength = 60;
  presetName.placeholder = '为当前条件命名';
  presetName.setAttribute('aria-label', '新预设名称');
  const saveButton = button('保存当前条件', 'sc-action');
  const chooseLine = node('div', undefined, 'sc-preset-line'), nameLine = node('div', undefined, 'sc-preset-line');
  chooseLine.append(chosen, applySaved, deleteSaved);
  nameLine.append(presetName, saveButton);
  const presetStatus = node('p', '', 'sc-feedback');
  presetStatus.setAttribute('role', 'status');
  saved.append(chooseLine, nameLine, presetStatus);

  const toolbar = node('div', undefined, 'sc-toolbar');
  const moreButton = toggleButton('更多条件', advanced), presetToggle = toggleButton('筛选预设', saved);
  const reset = button('清空条件', 'sc-reset');
  const selectedIndustry = button('', 'sc-industry-chip');
  selectedIndustry.hidden = true;
  toolbar.append(moreButton, presetToggle, reset);
  const invalid = node('p', '', 'sc-feedback sc-invalid');
  invalid.id = 'screen-validation';
  invalid.setAttribute('role', 'status');
  panel.append(primary,timed,volumeInfo, toolbar, advanced, saved, selectedIndustry, invalid);

  function normalize(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw Error('筛选条件格式有误');
    const result = {};
    for (const key of numbers) {
      const value = raw[key];
      if (value === undefined || value === '' || value === null) continue;
      const n = Number(value);
      if (!['string','number'].includes(typeof value) ||
          (typeof value === 'string' && !value.trim()) || !Number.isFinite(n) ||
          (nonnegative.has(key) && n < 0)) {
        throw Object.assign(Error(labels[key] + (nonnegative.has(key) ? '须为非负数' : '须为有效数字')), {keys:[key]});
      }
      result[key] = n;
    }
    for (const [min, max, label] of [['min_change','max_change','涨跌幅'], ['min_price','max_price','所选时点价格'],
      ['min_snapshot_price','max_snapshot_price','快照价']]) {
      if (result[min] > result[max]) {
        throw Object.assign(Error(label + '下限不能高于上限'), {keys:[min,max]});
      }
    }
    for (const key of ['industry','q']) {
      if (raw[key] == null || raw[key] === '') continue;
      if (typeof raw[key] !== 'string') throw Error('筛选条件格式有误');
      if (raw[key].trim()) result[key] = raw[key].trim();
    }
    const time = raw.cutoff || (result.min_amount_ratio !== undefined ? '10:30' : '');
    if (time) {
      if (!clocks.includes(time)) throw Error('筛选时点无效');
      result.cutoff = time;
    }
    return result;
  }
  function readInputs() {
    const raw = {industry:industry.value, q:search.value, cutoff:cutoff.value};
    for (const [key, input] of fields) {
      if (input.validity.badInput) throw Object.assign(Error(labels[key] + '须为有效数字'), {keys:[key]});
      raw[key] = input.value;
    }
    return normalize(raw);
  }
  function validation(error) {
    for (const [key,input] of fields) input.setAttribute('aria-invalid', String(!!error?.keys?.includes(key)));
    invalid.textContent = error?.message || '';
  }
  function query() {
    const result = {...committed};
    delete result.q;
    return result;
  }
  function updateSummary() {
    const extras = ['min_price','max_price','industry'].filter(k => committed[k] !== undefined).length;
    moreButton.textContent = extras ? '更多条件 · ' + extras : '更多条件';
    presetToggle.textContent = activePreset ? '预设 · ' + activePreset : '筛选预设';
    presetToggle.title = activePreset;
    selectedIndustry.hidden = !committed.industry;
    selectedIndustry.textContent = committed.industry ? '行业 · ' + committed.industry + ' ×' : '';
    selectedIndustry.setAttribute('aria-label', '清除行业筛选' + (committed.industry || ''));
    updateSectorSelection();
  }
  function persist() {
    try {
      localStorage.setItem(storageKey, JSON.stringify({presets, active:activePreset}));
      return true;
    } catch {
      presetStatus.textContent = '浏览器无法保存预设。请检查本地存储权限或可用空间。';
      return false;
    }
  }
  function detachPreset() {
    if (!activePreset) return;
    activePreset = '';
    persist();
    updateSummary();
  }
  function reload() {
    state.q = search.value.trim();
    loadList();
  }
  function commitInputs() {
    clearTimeout(timer);
    try {
      const next = readInputs();
      validation();
      const changed = JSON.stringify(next) !== JSON.stringify(committed);
      if (next.cutoff !== committed.cutoff) {
        cutoff.value = next.cutoff || '';
        clearTimeout(pollTimer);
        ++volumeRequest;
        latestVolume = undefined;
      }
      committed = next;
      if (changed) {
        detachPreset();
        updateSummary();
        displayVolume(latestVolume);
        reload();
      }
      return true;
    } catch (error) { validation(error); return false; }
  }
  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(commitInputs, 180);
  }
  for (const input of fields.values()) input.addEventListener('input', schedule);
  cutoff.onchange = () => {
    if (!cutoff.value) ratioInput.value = '';
    commitInputs();
  };
  industry.onchange = commitInputs;
  search.addEventListener('input', () => {
    if ((committed.q || '') !== search.value.trim()) {
      if (search.value.trim()) committed.q = search.value.trim();
      else delete committed.q;
      detachPreset();
    }
  });
  selectedIndustry.onclick = () => { industry.value = ''; commitInputs(); };

  function setIndustryOptions(selected) {
    const names = new Set(sectors.map(item => item.industry));
    if (selected) names.add(selected);
    const sorted = Array.from(names).sort((a,b) => a.localeCompare(b, 'zh-CN'));
    industry.replaceChildren(option('', '全部行业'), ...sorted.map(name => option(name)));
    industry.value = selected;
  }
  function apply(raw, name = '', refresh = true) {
    let next;
    try { next = normalize(raw); }
    catch (error) { validation(error); return false; }
    clearTimeout(timer);
    validation();
    for (const [key, input] of fields) input.value = next[key] ?? '';
    cutoff.value = next.cutoff || '';
    setIndustryOptions(next.industry || '');
    search.value = next.q || '';
    committed = next;
    updateVolume();
    activePreset = name;
    if (name) chosen.value = name;
    updateSummary();
    if (refresh) { persist(); reload(); }
    return true;
  }
  reset.onclick = () => apply({});

  function refreshPresets(selection = activePreset) {
    chosen.replaceChildren(option('', presets.length ? '选择已存预设' : '暂无已存预设'),
      ...presets.map(entry => option(entry.name)));
    chosen.value = selection;
    chosen.disabled = !presets.length;
    applySaved.disabled = deleteSaved.disabled = !chosen.value;
  }
  chosen.onchange = () => {
    applySaved.disabled = deleteSaved.disabled = !chosen.value;
    presetStatus.textContent = '';
  };
  applySaved.onclick = () => {
    const entry = presets.find(item => item.name === chosen.value);
    if (entry && apply(entry.filters, entry.name)) presetStatus.textContent = '已应用“' + entry.name + '”';
  };
  function savePreset() {
    const name = presetName.value.trim();
    if (!name) { presetStatus.textContent = '请先填写预设名称'; presetName.focus(); return; }
    if (presets.some(item => item.name === name)) { presetStatus.textContent = '已有同名预设，请换一个名称'; return; }
    if (!commitInputs()) { presetStatus.textContent = '请先修正筛选条件'; return; }
    const previous = activePreset;
    presets.push({name, filters:{...committed}});
    activePreset = name;
    if (!persist()) { presets.pop(); activePreset = previous; return; }
    presetName.value = '';
    refreshPresets();
    updateSummary();
    presetStatus.textContent = '已保存“' + name + '”';
  }
  saveButton.onclick = savePreset;
  presetName.onkeydown = event => { if (event.key === 'Enter' && !event.isComposing) savePreset(); };
  deleteSaved.onclick = () => {
    const name = chosen.value, previous = presets, previousActive = activePreset;
    presets = presets.filter(entry => entry.name !== name);
    if (name === activePreset) activePreset = '';
    if (!persist()) { presets = previous; activePreset = previousActive; return; }
    refreshPresets();
    updateSummary();
    presetStatus.textContent = '已删除“' + name + '”';
  };

  const sectorPanel = document.getElementById('sector-panel');
  let sectorBody, sectorInfo, sectorMore, sectorViewport, sectorSort = 'median_change', descending = true, expanded = false;
  const sortButtons = new Map();
  const signed = n => (n > 0 ? '+' : '') + n.toFixed(2);
  const finite = n => n !== null && n !== undefined && n !== '' && Number.isFinite(Number(n));
  function updateSectorSelection() {
    if (!sectorBody) return;
    for (const tr of sectorBody.rows) {
      const selected = tr.dataset.industry === committed.industry;
      tr.classList.toggle('sc-selected', selected);
      tr.querySelector('button').setAttribute('aria-pressed', String(selected));
    }
  }
  function numericOrder(a, b, key, desc) {
    const x = a[key], y = b[key];
    if (!finite(x) || !finite(y)) return Number(finite(y)) - Number(finite(x));
    return desc ? y - x : x - y;
  }
  function drawSectors() {
    if (!sectorBody) return;
    const other = sectorSort === 'median_change' ? 'rising_share' : 'median_change';
    const sorted = [...sectors].sort((a,b) => numericOrder(a,b,sectorSort,descending) ||
      numericOrder(a,b,other,descending) || b.sample - a.sample || a.industry.localeCompare(b.industry, 'zh-CN'));
    const fragment = document.createDocumentFragment();
    for (const [i, item] of (expanded ? sorted : sorted.slice(0,3)).entries()) {
      const tr = node('tr'), nameCell = node('td');
      tr.dataset.industry = item.industry;
      const industryButton = button(item.industry, 'sc-sector-name');
      industryButton.title = '查看' + item.industry + '股票';
      nameCell.append(node('span', String(i + 1), 'sc-rank'), industryButton);
      const median = finite(item.median_change) ? Number(item.median_change) : null;
      const medianCell = node('td', median === null ? '—' : signed(median) + '%',
        median > 0 ? 'up' : median < 0 ? 'down' : '');
      const share = finite(item.rising_share) ? Number(item.rising_share).toFixed(1) + '%' : '—';
      tr.append(nameCell, medianCell, node('td', share), node('td', item.rising + ' / ' + item.sample));
      fragment.append(tr);
    }
    sectorBody.replaceChildren(fragment);
    sectorInfo.textContent = sectors.length ? '本股票池 · ' + sectors.length + ' 个行业' : '暂无行业样本';
    sectorMore.hidden = sectors.length <= 3;
    sectorMore.textContent = expanded ? '仅看前 3 名' : '查看全部行业';
    sectorMore.setAttribute('aria-expanded', String(expanded));
    for (const [key, control] of sortButtons) {
      const active = key === sectorSort;
      control.button.textContent = control.label + (active ? (descending ? ' ↓' : ' ↑') : ' ↕');
      control.button.parentElement.setAttribute('aria-sort', active ? (descending ? 'descending' : 'ascending') : 'none');
    }
    updateSectorSelection();
  }
  if (sectorPanel) {
    sectorPanel.classList.add('sc-sector');
    sectorPanel.setAttribute('role', 'region');
    sectorPanel.setAttribute('aria-labelledby', 'screen-sector-title');
    const head = node('div', undefined, 'sc-sector-head');
    const title = node('h2', '行业热度');
    title.id = 'screen-sector-title';
    sectorInfo = node('span', '正在读取行业样本…', 'sc-sector-info');
    sectorInfo.title = '样本为本股票池内成交量大于零且有有效涨跌幅的股票。上涨占比等于上涨家数除以行业样本数。';
    sectorMore = button('查看全部行业', 'sc-sector-more');
    sectorMore.hidden = true;
    sectorMore.setAttribute('aria-controls', 'screen-sector-rows');
    head.append(title, sectorInfo, sectorMore);
    sectorViewport = node('div', undefined, 'sc-sector-viewport');
    const table = node('table', undefined, 'sc-sector-table');
    table.setAttribute('aria-labelledby', title.id);
    const header = node('tr');
    for (const [key,label] of [['industry','行业'],['median_change','涨跌幅中位数'],['rising_share','上涨占比'],['sample','上涨 / 样本']]) {
      const th = node('th');
      th.scope = 'col';
      if (key === 'median_change' || key === 'rising_share') {
        const sortButton = button(label);
        sortButton.title = '按' + label + '排序';
        sortButton.onclick = () => {
          descending = sectorSort === key ? !descending : true;
          sectorSort = key;
          drawSectors();
          sectorViewport.scrollTop = 0;
        };
        sortButtons.set(key, {button:sortButton, label});
        th.append(sortButton);
      } else th.textContent = label;
      header.append(th);
    }
    const thead = node('thead');
    thead.append(header);
    sectorBody = node('tbody');
    sectorBody.id = 'screen-sector-rows';
    sectorBody.onclick = event => {
      const tr = event.target.closest('tr');
      if (tr && sectorBody.contains(tr)) {
        industry.value = tr.dataset.industry;
        if (commitInputs()) {
          selectedIndustry.focus({preventScroll:true});
          panel.scrollIntoView({block:'nearest'});
        }
      }
    };
    sectorMore.onclick = () => {
      expanded = !expanded;
      sectorViewport.scrollTop = 0;
      drawSectors();
    };
    table.append(thead, sectorBody);
    sectorViewport.append(table);
    sectorPanel.append(head, sectorViewport);
  }

  function updateSectors(data) {
    if (!Array.isArray(data)) return;
    const signature = JSON.stringify(data);
    if (sectorSignature === signature) return;
    sectorSignature = signature;
    sectors = data.filter(item => typeof item?.industry === 'string' && item.industry);
    setIndustryOptions(industry.value);
    drawSectors();
  }
  function reasons(row) {
    const f = committed, facts = [];
    if (f.cutoff && row['筛选时点'] !== f.cutoff) return '';
    const value = key => finite(row[key]) ? Number(row[key]) : null;
    if (f.min_snapshot_price !== undefined || f.max_snapshot_price !== undefined) {
      const price = value(row['筛选时点'] ? '快照价' : '最新价');
      if (price !== null) facts.push('快照价 ' + price.toFixed(2) + ' 元');
    }
    if (f.cutoff) {
      const ratio = value('同刻成交额倍数');
      const covered = row['基准日数'] ?? 0;
      const money = n => n >= 1e8 ? (n/1e8).toFixed(2) + '亿' : (n/1e4).toFixed(1) + '万';
      const mean = value('前五日同刻均额'), amount = value('成交额');
      if (ratio !== null && amount !== null && mean !== null) {
        facts.push(f.cutoff + ' · 同刻成交额 ' + ratio.toFixed(2) + ' 倍（' +
          money(amount) + ' / 五日均额 ' + money(mean) + '）');
      } else {
        facts.push(f.cutoff + ' · ' + (covered < 5 ? '基准覆盖 ' + covered + '/5 日' :
          mean === 0 ? '五日均额为零' : '当日累计额缺失'));
      }
    }
    if (f.min_amount !== undefined && value('成交额') !== null) {
      facts.push('成交额 ' + (value('成交额') / 1e8).toFixed(2) + ' 亿元');
    }
    if ((f.min_change !== undefined || f.max_change !== undefined) && value('涨跌幅') !== null) {
      facts.push('涨跌幅 ' + signed(value('涨跌幅')) + '%');
    }
    if (f.min_excess !== undefined && value('行业超额') !== null) facts.push('行业超额 ' + signed(value('行业超额')) + ' 个百分点');
    if ((f.min_price !== undefined || f.max_price !== undefined) && value('最新价') !== null) facts.push('股价 ' + value('最新价').toFixed(2) + ' 元');
    if (f.industry && row['申万行业']) facts.push(row['申万行业']);
    if (f.q) {
      const source = searchFields.find(key => String(row[key] ?? '').toLowerCase().includes(f.q.toLowerCase()));
      if (source) facts.push(source + '含“' + f.q + '”');
    }
    return facts.join(' · ');
  }

  try {
    const stored = JSON.parse(localStorage.getItem(storageKey) || '{}');
    if (Array.isArray(stored?.presets)) {
      for (const item of stored.presets) {
        if (typeof item?.name !== 'string' || !item.name.trim() || item.name.length > 60 ||
            presets.some(entry => entry.name === item.name)) continue;
        try { presets.push({name:item.name, filters:normalize(item.filters)}); }
        catch { /* Skip a damaged entry while retaining the other named presets. */ }
      }
    }
    const active = presets.find(entry => entry.name === stored?.active);
    if (active) apply(active.filters, active.name, false);
  } catch { /* Storage may be disabled or contain an outdated record. */ }
  refreshPresets();
  updateSummary();
  window.screenControls = {query, updateSectors, updateVolume, reasons, apply: filters => apply(filters)};
})();
