'use strict';
(() => {
  const panel = document.getElementById('reverse-holdings');
  if (!panel) return;
  panel.innerHTML = `
    <div class="sectionhead">
      <h3>持有这只股票的 ETF</h3>
      <button class="reverse-update" type="button">更新持仓索引</button>
    </div>
    <p class="reverse-coverage" role="status"></p>
    <div class="reverse-results" tabindex="0" role="region" aria-label="连续滚动持仓 ETF" hidden>
      <table aria-label="ETF 披露持仓"><thead><tr><th scope="col">ETF / 查看持仓</th>
        <th scope="col">占基金净值</th><th scope="col">持仓截至</th></tr></thead><tbody></tbody></table>
    </div>
    <p class="reverse-note">按各基金最近取得的披露明细匹配。来源每期最多返回 100 项，未列出的股票仍可能被持有。</p>`;
  const find = selector => panel.querySelector(selector);
  const coverage = find('.reverse-coverage'), update = find('.reverse-update');
  const results = find('.reverse-results'), body = find('tbody');
  const number = new Intl.NumberFormat('zh-CN');
  let symbol, request, timer, lastRows, items = [], running = false, submitting = false, retryRead = false;

  function drawRows() {
    const signature = JSON.stringify(items);
    if (signature !== lastRows) {
      const fragment = document.createDocumentFragment();
      for (const item of items) {
        const row = document.createElement('tr');
        const link = document.createElement('a');
        link.textContent = item.name;
        link.href = '/?view=etf&fund=' + encodeURIComponent(item.symbol);
        const code = document.createElement('small');
        code.textContent = item.symbol.toUpperCase();
        row.insertCell().append(link, code);
        const weights = item.weights || [item.weight];
        const weight = row.insertCell();
        weight.textContent = weights.map(w => w == null ? '—' : w.toFixed(2) + '%').join(' / ');
        if (weights.length > 1) {
          const detail = document.createElement('small');
          detail.textContent = '来源分列 ' + weights.length + ' 项';
          weight.append(detail);
        }
        row.insertCell().textContent = item.report_date;
        fragment.append(row);
      }
      body.replaceChildren(fragment);
      lastRows = signature;
    }
    results.hidden = !items.length;
  }

  async function api(path, options) {
    const response = await fetch(path, {cache: 'no-store', ...options});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || '服务请求失败');
    return data;
  }

  function poll() {
    clearTimeout(timer);
    if (running && symbol) timer = setTimeout(() => load(symbol), 3000);
  }

  function render(data) {
    const c = data.coverage, scan = data.scan;
    retryRead = false;
    running = scan.state === 'running';
    items = data.items;
    drawRows();
    const prefix = items.length ? number.format(items.length) + ' 只 ETF 披露持有。' :
      '已取得的披露明细中暂无匹配。';
    const counters = '已查询 ' + number.format(c.checked) + ' / ' + number.format(c.total) +
      ' 只 ETF。有股票明细 ' + number.format(c.disclosed) + ' 只，暂无明细 ' + number.format(c.empty) + ' 只。';
    const progress = running ? ' 正在更新 ' + number.format(scan.attempted) + ' / ' + number.format(scan.scheduled) + '。' : '';
    const failures = scan.failures ? ' 本次有 ' + number.format(scan.failures) + ' 只读取失败，可再次更新。' : '';
    coverage.textContent = c.total ? prefix + counters + progress + failures : '暂无 ETF 名录，请先到 ETF 页面更新名单。';
    if (scan.state === 'failed') coverage.append(' 扫描中断，可继续更新。');
    update.disabled = running || submitting || !c.total || c.fresh === c.total;
    update.textContent = running ? '更新中…' : c.total && c.fresh === c.total ? '24 小时内已更新' :
      c.pending ? '补全持仓索引' : '更新持仓索引';
    poll();
  }

  async function load(wanted) {
    if (!wanted || wanted !== symbol) return;
    request?.abort();
    const current = new AbortController();
    request = current;
    try {
      const data = await api('/api/holding-funds/' + encodeURIComponent(wanted), {signal: current.signal});
      if (!current.signal.aborted) render(data);
    } catch (error) {
      if (current.signal.aborted) return;
      coverage.textContent = 'ETF 持仓索引读取失败。' + error.message;
      retryRead = true;
      update.disabled = false;
      update.textContent = '重新读取';
      poll();
    }
  }

  function show(next) {
    clearTimeout(timer);
    request?.abort();
    symbol = next;
    running = retryRead = false;
    results.scrollTop = 0;
    items = [];
    drawRows();
    update.disabled = true;
    update.textContent = '更新持仓索引';
    coverage.textContent = next ? '正在读取 ETF 持仓索引…' : '';
    if (next) load(next);
  }

  update.addEventListener('click', async () => {
    if (!symbol || submitting) return;
    if (retryRead) return load(symbol);
    if (running) return;
    const selected = symbol;
    submitting = true;
    update.disabled = true;
    try {
      await api('/api/holding-funds/update', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
    } catch (error) {
      if (selected === symbol) {
        coverage.textContent = '持仓更新请求失败。' + error.message;
        update.disabled = false;
      }
      return;
    } finally {
      submitting = false;
      if (selected !== symbol && symbol) load(symbol);
    }
    if (selected === symbol) load(symbol);
  });

  window.reverseHoldings = {show};
})();
