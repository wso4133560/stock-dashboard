'use strict';
(() => {
  const byId = id => document.getElementById(id);
  const button = byId('update-both');
  const progress = byId('both-progress');
  const comparison = byId('market-difference');
  const markets = [['stocks','股票','stock-clock'],['etfs','ETF','etf-clock'],['futures','期货','futures-clock']];
  let timer, reading = false, pending = false, submitting = false, combined = false, previous, requestError = '';
  let showResults = false;
  function paint(data) {
    for (const [key,,id] of markets) {
      const row = data[key], clock = byId(id);
      clock.textContent = row.at ? row.at.slice(5,16) : '时间待核实';
      clock.dateTime = row.at?.replace(' ','T') || '';
      const label = key === 'futures' ? '主力合约交易日及行情中位时间，夜盘交易日可能与自然日不同' : '北京时间（行情中位时间）';
      clock.title = row.at ? row.at + ' ' + label + ' · 有时间 ' + row.dated + '/' + row.total : '';
    }
    comparison.textContent = '股票与 ETF · ' + data.comparison.label;
    comparison.dataset.warning = String(data.comparison.state !== 'aligned');
    const running = key => data[key].job.state === 'running';
    const stockJob = data.stocks.job;
    const waitingStock = running('stocks') && (!stockJob.preview_id || Boolean(stockJob.refreshing));
    const waitingQuotes = waitingStock || running('etfs') || running('futures');
    const anyRunning = markets.some(([key]) => running(key)) || data.etfs.job.supplementing;
    button.disabled = (waitingStock && running('etfs') && running('futures')) || (combined && waitingQuotes);
    button.textContent = combined && waitingQuotes ? '刷新报价中…' : '一起更新';
    progress.hidden = !showResults && !anyRunning && !requestError;
    if (!progress.hidden) {
      if (requestError) progress.textContent = requestError;
      else progress.replaceChildren(...markets.map(([key,name]) => {
        const job = data[key].job, line = document.createElement('span');
        line.dataset.state = job.state;
        line.dataset.market = key;
        const title = document.createElement('strong');
        title.textContent = name + '　';
        const count = running(key) && job.total ? ' '+job.done+'/'+job.total : '';
        line.append(title,(job.message || (running(key) ? '更新中' : '就绪')) + count);
        return line;
      }));
    }
    const changed = previous && (previous.etfs.revision !== data.etfs.revision ||
      (previous.etfs.job.supplementing && !data.etfs.job.supplementing));
    const etfStarted = running('etfs') && previous?.etfs.job.state !== 'running';
    const stockChanged = previous && previous.stocks.version !== data.stocks.version;
    const futuresChanged = previous && (previous.futures.revision !== data.futures.revision ||
      previous.futures.job.state !== data.futures.job.state);
    previous = data;
    if (changed || (etfStarted && window.etfUI?.active())) window.etfUI?.refresh();
    if (futuresChanged || running('futures')) window.futuresUI?.sync(data.futures.job);
    if (stockChanged) poll();
    if (!anyRunning) combined = false;
    return waitingQuotes ? 350 : anyRunning ? 2000 : 30000;
  }
  async function read() {
    clearTimeout(timer);
    if (reading || submitting) { pending = true; return; }
    reading = true;
    pending = false;
    let delay = 30000;
    try {
      const data = await api('/api/market/status');
      if (!submitting) delay = paint(data);
    } catch (error) {
      comparison.textContent = '行情时间暂不可用';
      comparison.dataset.warning = 'true';
      delay = 8000;
    } finally {
      reading = false;
      timer = setTimeout(read,pending ? 200 : delay);
    }
  }
  button.addEventListener('click',async () => {
    if (submitting) return;
    submitting = true;
    requestError = '';
    button.disabled = true;
    button.textContent = '刷新报价中…';
    clearTimeout(timer);
    try {
      const data = await api('/api/market/update',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
      combined = true;
      showResults = true;
      paint(data);
      poll();
    } catch (error) {
      progress.hidden = false;
      button.textContent = '一起更新';
      requestError = '联合更新请求失败。' + error.message;
      progress.textContent = requestError;
    } finally {
      submitting = false;
      if (requestError) button.disabled = false;
      await read();
    }
  });
  window.addEventListener('market-data-change',read);
  read();
})();
