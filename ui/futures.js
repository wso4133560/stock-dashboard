'use strict';
(() => {
  const el = key => document.getElementById('futures-' + key);
  const fields = [
    ['name','品种 / 合约'], ['price','最新价'], ['change','涨跌幅'], ['amplitude','振幅'],
    ['volume','成交量'], ['position','持仓量'], ['position_delta','增减仓'],
    ['delta','涨跌额'], ['previous','昨结算'], ['open','今开'], ['high','最高'], ['low','最低'],
    ['exchange','交易所'], ['time','交易日 / 时间']
  ];
  const groups = {
    '贵金属':'AU AG PT PD', '有色金属':'CU AL ZN PB SN NI BC AD AO',
    '黑色系':'RB HC I J JM SS WR SF SM ZC', '能源':'SC BU FU LU PG',
    '化工':'MA TA EG EB SA FG PP V L SH BR NR RU PX PR UR PL BZ PF',
    '油脂油料':'A B M Y OI P PK RS RM SO', '农副产品':'C CS RR CF CY SR AP CJ JD LH',
    '新能源':'LC LI SI PS', '股指':'IF IH IC IM', '国债':'T TF TS TL',
    '轻工航运':'BB FB LG SP OP CM EC'
  };
  const sectors = new Map(Object.entries(groups).flatMap(([group,codes]) =>
    codes.split(' ').map(code => [code,group])));
  const number = new Intl.NumberFormat('zh-CN',{maximumFractionDigits:6});
  const collator = new Intl.Collator('zh-CN',{numeric:true});
  const scopes = document.querySelectorAll('[data-futures-scope]');
  const ranks = el('rank').querySelectorAll('[data-rank]');
  const narrow = matchMedia('(max-width: 1040px)');
  const fmt = v => v == null ? '—' : number.format(v);
  const signed = v => (v > 0 ? '+' : '') + fmt(v);
  const pct = v => v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(2) + '%';
  const amount = v => v >= 10000 ? (v/10000).toFixed(2)+'万' : fmt(v);
  const nameOf = r => r.name==='郑醇' ? '甲醇' : r.name;
  const label = r => nameOf(r)+' '+r.symbol;
  const timeOf = stamp => stamp?.slice(0,19).replace('T',' ') || '—';
  const starKey = 'futures.favorites.v1';
  let stars = new Set();
  try { stars = new Set(JSON.parse(localStorage.getItem(starKey) || '[]')); } catch {}
  let items = [], scope = 'main', sort = 'volume', direction = -1, group = '', onlyStars = false;
  let active = false, timer, ticket = 0, attempted = false, selected = '', meta = {}, expanded = false;
  let scale = 1, period = '5', chartKey = '', requestId = 0, chartController;
  const chart = createFuturesChart(el,fmt);
  function button(text, action, className) {
    const b=element('button',text,className);
    b.type='button';
    b.onclick=action;
    return b;
  }
  function order(key, dir) {
    sort=key; direction=dir;
    render(true,true);
  }
  for (const [key,title] of fields) {
    const th = element('th');
    th.scope = 'col';
    const b = button(title+' ',()=>order(key,key===sort ? -direction : ['exchange','name'].includes(key) ? 1 : -1));
    b.append(element('span'));
    th.append(b);
    el('head').append(th);
  }
  function compare(a,b) {
    const x=a[sort], y=b[sort];
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    const diff = typeof x === 'number' ? x-y : collator.compare(x,y);
    return diff * direction || collator.compare(a.symbol,b.symbol);
  }

  function heatmap() {
    const buckets=new Map();
    for (const row of items) {
      if (!row.main) continue;
      if (!buckets.has(row.group)) buckets.set(row.group,[]);
      if (row.change!=null) buckets.get(row.group).push(row.change);
    }
    if (!buckets.has(group)) group='';
    const data=Array.from(buckets,([name,rates])=>({
      name, count:rates.length, mean:rates.length ? rates.reduce((a,b)=>a+b,0)/rates.length : null
    })).sort((a,b)=>(b.mean??-Infinity)-(a.mean??-Infinity));
    const all=button('全部板块',()=>chooseGroup(''));
    all.dataset.group='';
    all.append(element('small','主力均值'));
    const cells=data.map(({name,mean,count})=>{
      const b=button(name,()=>chooseGroup(group===name?'':name),grade(mean));
      b.dataset.group=name;
      b.title=name+' · '+count+' 个有效主力合约等权平均';
      b.append(element('strong',pct(mean)));
      if (mean) b.style.backgroundColor='rgba('+(mean>0?'224,77,60':'5,146,111')+','+(.05+Math.min(.20,Math.abs(mean)*.062))+')';
      return b;
    });
    el('heat').replaceChildren(all,...cells);
    el('heat').hidden=!cells.length;
  }
  function chooseGroup(name) {
    group=name;
    if (narrow.matches) el('desk').classList.remove('show-detail');
    render();
  }
  function favorite(row) {
    const starred=stars.has(row.symbol);
    const b=button(starred?'★':'☆',event=>{
      event.stopPropagation();
      if (starred) stars.delete(row.symbol); else stars.add(row.symbol);
      try { localStorage.setItem(starKey,JSON.stringify([...stars])); }
      catch { el('stars').title='浏览器禁止保存，自选仅本页有效'; }
      if (onlyStars) render(false);
      else { const next=favorite(row); b.replaceWith(next); next.focus({preventScroll:true}); }
    },'fq-star');
    b.setAttribute('aria-pressed',String(starred));
    b.title=(starred?'取消自选 ':'加入自选 ')+label(row);
    b.setAttribute('aria-label',b.title);
    return b;
  }
  function tableRow(row) {
    const tr=element('tr');
    tr.dataset.symbol=row.symbol;
    tr.classList.toggle('selected',row.symbol===selected);
    tr.onclick=()=>selectRow(row,true);
    for (const [key] of fields) {
      const cell=element('td'), v=row[key];
      if (key==='name') {
        const identity=element('div',undefined,'fq-identity');
        const link=button(nameOf(row),null,'fq-name');
        link.title=label(row)+' · '+row.group+' · '+row.exchange;
        const code=element('small',row.symbol);
        if (scope==='all' && row.main) code.append(element('b','主力'));
        else code.append(element('span',row.group,'fq-tag'));
        link.append(code);
        identity.append(favorite(row),link);
        cell.append(identity);
      } else if (key==='time') {
        cell.append(v.slice(11),element('small',v.slice(0,10)));
      } else if (key==='exchange') cell.textContent=v;
      else if (v==null) cell.textContent='—';
      else if (key==='change') {
        cell.className=grade(v);
        cell.textContent=pct(v);
        const track=element('div',undefined,'fq-change'), bar=element('i');
        bar.style.width=Math.abs(v)/scale*50+'%';
        track.append(bar);
        cell.append(track);
      } else if (key==='amplitude') {
        cell.textContent=v.toFixed(2)+'%';
        if (row.price!=null && row.high>row.low && row.price>=row.low && row.price<=row.high) {
          const track=element('div',undefined,'fq-range'), dot=element('i');
          dot.style.left=100*(row.price-row.low)/(row.high-row.low)+'%';
          track.append(dot);
          cell.append(track);
        }
        cell.title='最低 '+fmt(row.low)+' · 最新 '+fmt(row.price)+' · 最高 '+fmt(row.high);
      } else if (key==='volume' || key==='position') {
        cell.textContent=amount(v);
        cell.title=fmt(v)+' 手';
      } else if (key==='position_delta') {
        cell.textContent=signed(v);
        cell.title='较 '+timeOf(meta.compared_at)+' 快照（手）';
        cell.className=v>0?'fq-add':v<0?'fq-reduce':'';
      } else {
        cell.textContent=key==='delta' ? signed(v) : fmt(v);
        if (key==='delta' || key==='price') cell.className=grade(row.delta);
      }
      tr.append(cell);
    }
    return tr;
  }
  function breadth(rows) {
    const summary=el('summary'), track=element('div',undefined,'fq-breadth');
    summary.replaceChildren();
    for (const [title,style] of [['上涨','up'],['平盘',''],['下跌','down'],['缺报','missing']]) {
      const total=rows.filter(r=>(r.delta==null?'missing':grade(r.delta))===style).length;
      if (style==='missing' && !total) continue;
      const piece=element('span',title);
      piece.append(element('strong',total,style));
      summary.append(piece);
      const band=element('i',undefined,style);
      band.style.flexGrow=total;
      track.append(band);
    }
    summary.append(track);
  }
  function render(reset=true, first=false) {
    const search=el('search').value.trim().normalize('NFKC').toUpperCase(), exchange=el('exchange').value;
    const rows=items.filter(r => (scope==='all' || r.main) && (!exchange || exchange===r.exchange)
      && (!group || group===r.group) && (!onlyStars || stars.has(r.symbol))
      && [r.name,nameOf(r),r.symbol,r.exchange,r.group].some(s=>s.toUpperCase().includes(search)));
    rows.sort(compare);
    for (const b of scopes) b.setAttribute('aria-pressed',String(b.dataset.futuresScope===scope));
    for (const b of el('heat').children) b.setAttribute('aria-pressed',String(b.dataset.group===group));
    for (const b of ranks) {
      b.setAttribute('aria-pressed',String(sort===b.dataset.rank && direction===(b.hasAttribute('data-asc')?1:-1)));
      if (b.dataset.rank==='position_delta') {
        b.disabled=!rows.some(r=>r.position_delta!=null);
        b.title=b.disabled?'再更新一次期货以对比持仓量':'对比 '+timeOf(meta.compared_at)+' 快照';
      }
    }
    el('stars').setAttribute('aria-pressed',String(onlyStars));
    el('stars').textContent=onlyStars?'★ 自选':'☆ 自选';
    for (const [i,th] of Array.from(el('head').children).entries()) {
      const chosen=fields[i][0]===sort;
      th.setAttribute('aria-sort',chosen ? (direction===1 ? 'ascending' : 'descending') : 'none');
      th.querySelector('span').textContent=chosen ? (direction===1 ? '↑' : '↓') : '↕';
    }
    el('count').textContent=rows.length+' 个合约';
    breadth(rows);
    const row=(!first && rows.find(r=>r.symbol===selected)) || rows[0];
    selected=row?.symbol || '';
    scale=Math.max(.01,...rows.map(r=>Math.abs(r.change || 0)));
    el('body').replaceChildren(...rows.map(tableRow));
    el('empty').hidden=!!row;
    el('empty').textContent=!items.length?'暂无本地行情，可点击右上角“更新期货”。':
      onlyStars && !stars.size?'暂无自选合约。关闭自选筛选，点击品种旁的 ☆ 加入。':'未找到匹配的合约，请调整筛选条件或切换至全部月份。';
    if (reset) el('scroll').scrollTop=0;
    if (row) selectRow(row);
    else {
      el('detail').hidden=true;
      el('desk').classList.remove('show-detail');
      layout();
      cancelChart();
    }
  }
  function display(data) {
    meta=data.meta;
    items=data.items.map(r=>({...r,group:sectors.get(r.product)||'其他',
      amplitude:r.previous>0 && r.low>0 && r.high>=r.low ? 100*(r.high-r.low)/r.previous : null}));
    el('asof').textContent=meta.fetched_at?'北京时间 '+timeOf(meta.fetched_at)+' 快照':'尚无本地期货快照';
    if (meta.fetched_at) el('asof').append(element('span','涨跌对比昨结算'));
    const exchange=el('exchange'), previous=exchange.value;
    const options=Array.from(new Set(items.map(r => r.exchange))).sort(collator.compare);
    exchange.replaceChildren(new Option('全部交易所',''),...options.map(name=>new Option(name,name)));
    if (options.includes(previous)) exchange.value=previous;
    heatmap();
    render(false);
    return meta.failed?.length ? '本次未取到以下品种的行情　'+meta.failed.join('、') : '';
  }

  function status(message,busy=false,error=false) {
    el('update').disabled=busy;
    el('update').textContent=busy ? '更新中…' : '↻ 更新期货';
    el('status').hidden=!message;
    el('status').textContent=message;
    el('status').classList.toggle('warning',error);
  }
  async function request(action) {
    const current=++ticket;
    clearTimeout(timer);
    try {
      let job, notice='';
      if (action==='update') {
        attempted=true;
        status('正在获取国内期货行情…',true);
        job=await api('/api/futures/update',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
        window.dispatchEvent(new Event('market-data-change'));
      } else if (action==='poll') {
        job=await api('/api/futures/status');
        if (current!==ticket) return;
        if (job.state!=='running') return request('read');
      } else {
        const data=await api('/api/futures');
        if (current!==ticket) return;
        notice=display(data);
        job=data.status;
        if (!items.length && !attempted && job.state==='idle') return request('update');
      }
      if (current!==ticket) return;
      if (job.state==='running') {
        status('正在获取国内期货行情…'+(job.total ? '　'+job.done+' / '+job.total+' 个品种' : ''),true);
        if (active) timer=setTimeout(()=>request('poll'),500);
      } else if (action==='update') return request('read');
      else {
        status(job.state==='failed' ? job.message : notice,false,job.state==='failed' || !!notice);
        window.dispatchEvent(new Event('market-data-change'));
      }
    } catch (error) {
      if (current!==ticket) return;
      if (error.status===409 && action==='update') return request('poll');
      status('期货行情请求失败。'+error.message,false,true);
    }
  }
  function cancelChart() {
    ++requestId;
    chartController?.abort();
    chartKey='';
  }
  async function loadChart() {
    if (!active || !selected || !el('detail').offsetWidth) return;
    const key=[selected,period,meta.fetched_at].join('/');
    if (chartKey===key) return;
    cancelChart();
    chartKey=key;
    const id=requestId;
    const note=el('chart-note');
    for (const b of el('detail').querySelectorAll('[data-period]')) b.setAttribute('aria-pressed',String(b.dataset.period===period));
    chart.set([]);
    note.hidden=false;
    note.textContent='正在读取 '+selected+' 分钟线…';
    chartController=new AbortController();
    try {
      const data=await api('/api/futures/minutes/'+selected+'?period='+period,{signal:chartController.signal});
      if (id!==requestId) return;
      note.hidden=true;
      const last=data.bars.at(-1).time;
      const quote=items.find(r=>r.symbol===selected).time;
      // Only compare like dates. The feed labels night quotes with their trading day.
      const lag=quote.slice(0,10)===last.slice(0,10) ?
        (Date.parse(quote.replace(' ','T')+'+08:00')-Date.parse(last.replace(' ','T')+'+08:00'))/60000 : null;
      el('period-end').classList.toggle('fq-lag',lag>Number(period)+1);
      el('period-end').title='末根 K 线标记时间 '+last+'，报价时间 '+quote+'。当前周期可能尚未结束。';
      chart.set(data.bars);
    } catch (e) {
      if (id!==requestId) return;
      chartKey='';
      note.replaceChildren('分钟线暂不可用',button('重试',loadChart));
    }
  }
  function selectRow(row,open=false) {
    selected=row.symbol;
    if (open) {
      expanded=false;
      el('desk').classList.toggle('show-detail',narrow.matches);
      el('body').querySelector('.selected')?.classList.remove('selected');
      el('body').querySelector('[data-symbol="'+selected+'"]')?.classList.add('selected');
    }
    el('detail').hidden=false;
    layout();
    if (open && narrow.matches) el('detail').scrollIntoView({block:'start'});
    const identity=element('div'), quote=element('div');
    identity.append(element('h2',nameOf(row)),element('span',row.symbol),
      element('small',row.exchange+' · '+row.group+(row.main?' · 主力':'')));
    quote.className=grade(row.delta);
    quote.append(element('strong',fmt(row.price)),element('small',signed(row.delta)+'　'+pct(row.change)));
    el('title').replaceChildren(identity,quote);
    const facts=el('facts');
    facts.replaceChildren();
    for (const [key,title] of [['open','今开'],['previous','昨结算'],['high','最高'],['low','最低'],
      ['volume','成交量'],['position','持仓量'],['position_delta','增减仓'],['amplitude','振幅']]) {
      const cell=element('div',title);
      const text=key==='amplitude' && row.amplitude!=null?row.amplitude.toFixed(2)+'%':
        key==='position_delta'?signed(row[key]):fmt(row[key]);
      cell.append(element('strong',text));
      facts.append(cell);
    }
    facts.append(element('small','行情 '+row.time+'　·　'+(meta.compared_at?'增减仓对比 '+timeOf(meta.compared_at).slice(5):'下次更新后显示增减仓')));
    const book=el('book');
    book.replaceChildren();
    for (const [title,key] of [['买一','bid'],['卖一','ask']]) {
      const line=element('div',title);
      line.append(element('strong',fmt(row[key])),element('span',row[key] && row[key+'_size']!=null?fmt(row[key+'_size'])+' 手':'—'));
      book.append(line);
    }
    const months=items.filter(r=>r.product===row.product && r.exchange===row.exchange).sort((a,b)=>collator.compare(a.symbol,b.symbol));
    const header=element('div');
    for (const title of ['合约','最新价','价差','持仓量']) header.append(element('span',title));
    el('months').replaceChildren(header,...months.map(r=>{
      const line=button(undefined,()=>{
        el('search').value=nameOf(r);
        scope='all'; onlyStars=false; selected=r.symbol;
        render();
        if (narrow.matches) el('detail').scrollIntoView({block:'start'});
        else el('body').querySelector('.selected')?.scrollIntoView({block:'nearest'});
      });
      line.setAttribute('aria-pressed',String(row.symbol===r.symbol));
      const gap=r.price!=null && row.price!=null?Number((r.price-row.price).toFixed(6)):null;
      const code=element('span',r.symbol);
      if (r.main) code.append(element('b','主'));
      line.append(code,element('span',fmt(r.price)),element('span',r.symbol===selected?'基准':signed(gap),grade(gap)),element('span',amount(r.position)));
      return line;
    }));
    loadChart();
  }
  function layout() {
    const wide=expanded && !narrow.matches;
    el('desk').classList.toggle('table-only',wide || el('detail').hidden);
    el('expand').textContent=wide?'显示图表':'展开表格';
    el('expand').setAttribute('aria-pressed',String(wide));
  }
  for (const b of el('detail').querySelectorAll('[data-period]')) b.onclick=()=>{period=b.dataset.period;loadChart();};
  for (const b of ranks) b.onclick=()=>{
    el('scroll').scrollLeft=0;
    order(b.dataset.rank,b.hasAttribute('data-asc')?1:-1);
  };
  el('expand').onclick=()=>{expanded=!expanded; layout(); loadChart();};
  el('back').onclick=()=>{
    el('desk').classList.remove('show-detail');
    el('list').scrollIntoView({block:'start'});
    el('body').querySelector('.selected .fq-name')?.focus({preventScroll:true});
  };
  narrow.addEventListener('change',()=>{el('desk').classList.remove('show-detail');layout();loadChart();});
  el('stars').onclick=()=>{onlyStars=!onlyStars;render();};
  for (const b of scopes) b.onclick=()=>{scope=b.dataset.futuresScope;render();};
  el('search').oninput=()=>render();
  el('search').placeholder='品种 / 代码 / 板块';
  el('exchange').onchange=()=>render();
  el('clear').onclick=()=>{
    el('search').value=el('exchange').value=group='';
    onlyStars=false; scope='main'; sort='volume'; direction=-1;
    el('scroll').scrollLeft=0;
    render(true,true);
  };

  el('update').onclick=()=>request('update');
  window.futuresUI={
    activate(visible) {
      active=visible;
      if (active) request('read');
      else { clearTimeout(timer); ticket++; cancelChart(); }
    },
    sync(job) {
      if (!active) return;
      if (job.state==='running') {
        const count=job.total ? '　'+job.done+' / '+job.total+' 个品种' : '';
        status('正在获取国内期货行情…'+count,true);
      } else request('read');
    }
  };
})();

// Candles are equally spaced by returned bar, excluding exchange breaks.
function createFuturesChart(el,fmt) {
  const canvas=el('chart'), ctx=canvas.getContext('2d');
  let data=[], hover=-1, start=0, step=1, left=0;
  const ink='#304954', muted='#64787f', up='#c44436', down='#008067';
  function line(x,y,x2,y2,color) {
    ctx.strokeStyle=color;
    ctx.beginPath(); ctx.moveTo(x,y); ctx.lineTo(x2,y2); ctx.stroke();
  }
  function text(str,x,y,color=muted,align='left') {
    ctx.textAlign=align; ctx.fillStyle=color; ctx.fillText(str,x,y);
  }
  function draw() {
    const w=canvas.clientWidth,h=canvas.clientHeight,dpr=window.devicePixelRatio || 1;
    if (!w || !h || !data.length) return;
    canvas.width=Math.round(w*dpr); canvas.height=Math.round(h*dpr);
    ctx.scale(dpr,dpr);
    ctx.font='11px "Segoe UI", sans-serif';
    start=Math.max(0,data.length-Math.floor((w-54)/5));
    const bars=data.slice(start);
    const min=Math.min(...bars.map(b=>b.low)), max=Math.max(...bars.map(b=>b.high));
    const pad=(max-min)*.09 || max*.001;
    const top=10, bottom=h-79, base=h-21, peak=Math.max(1,...bars.map(b=>b.volume || 0));
    const y=p=>top+(bottom-top)*(max+pad-p)/(max-min+2*pad);
    const precision=Math.min(6,Math.max(0,2-Math.floor(Math.log10(max-min || pad))));
    const ticks=Array.from({length:5},(_,i)=>(max+pad-i*(max-min+2*pad)/4).toFixed(precision));
    left=Math.max(...ticks.map(v=>ctx.measureText(v).width))+9;
    step=(w-left)/bars.length;
    const x=i=>left+(i+.5)*step;
    for (let i=0;i<ticks.length;i++) {
      const pos=top+(bottom-top)*i/4;
      line(left,pos,w,pos,'#e6ecec');
      if (Math.abs(pos-y(data[hover>=start?hover:data.length-1].close))>14) text(ticks[i],left-7,pos+4,muted,'right');
    }
    text('成交量',left-7,bottom+21,muted,'right');
    const width=Math.max(1,Math.min(10,step*.69));
    bars.forEach((b,i)=>{
      const color=b.close>b.open?up:b.close<b.open?down:muted;
      const cx=x(i);
      line(cx,y(b.low),cx,y(b.high),color);
      ctx.fillStyle=color;
      ctx.fillRect(cx-width/2,y(Math.max(b.open,b.close)),width,Math.max(1,Math.abs(y(b.close)-y(b.open))));
      if (b.volume) {
        ctx.fillStyle=color+'aa';
        ctx.fillRect(cx-width/2,base,width,-(base-bottom-8)*b.volume/peak);
      }
      if (i && b.time.slice(0,10)!==bars[i-1].time.slice(0,10)) {
        ctx.setLineDash([3,4]); line(cx-step/2,top,cx-step/2,base,'#bed1cd'); ctx.setLineDash([]);
      }
    });
    const stamps=Math.min(bars.length,Math.max(2,Math.floor((w-left)/91)));
    for (let i=0;i<stamps;i++) {
      const j=Math.round(i*(bars.length-1)/Math.max(1,stamps-1));
      text(bars[j].time.slice(5,16),!i?left:i===stamps-1?w:x(j),h-4,muted,!i?'left':i===stamps-1?'right':'center');
    }
    const index=hover>=start && hover<data.length?hover:data.length-1;
    const bar=data[index], cy=y(bar.close), cx=x(index-start);
    if (hover>=start) {
      ctx.setLineDash([3,3]); line(cx,top,cx,base,ink); line(left,cy,w,cy,ink); ctx.setLineDash([]);
    }
    const indicator=fmt(bar.close);
    const size=ctx.measureText(indicator).width+9;
    ctx.fillStyle=ink; ctx.fillRect(0,cy-8,size,16);
    text(indicator,4,cy+4,'white');
    el('period-end').textContent='末根 K 线 '+data.at(-1).time.slice(5,16);
    el('readout').textContent=bar.time.slice(5,16)+'　开 '+fmt(bar.open)+'　高 '+fmt(bar.high)+'　低 '+fmt(bar.low)+'　收 '+fmt(bar.close)+'　量 '+fmt(bar.volume);
  }
  canvas.onpointermove=e=>{
    if (!data.length) return;
    const index=start+Math.floor((e.clientX-canvas.getBoundingClientRect().left-left)/step);
    const next=Math.max(start,Math.min(data.length-1,index));
    if (next!==hover) {hover=next;draw();}
  };
  canvas.onpointerleave=canvas.onblur=()=>{hover=-1;draw();};
  canvas.onkeydown=e=>{
    if (!data.length || !['ArrowLeft','ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    hover=Math.min(data.length-1,Math.max(start,(hover<0?data.length-1:hover)+(e.key==='ArrowRight'?1:-1)));
    draw();
  };
  new ResizeObserver(draw).observe(canvas);
  return {set(bars) {
    data=bars; hover=-1;
    el('period-end').textContent=el('readout').textContent='';
    ctx.clearRect(0,0,canvas.width,canvas.height);
    draw();
  }};
}
