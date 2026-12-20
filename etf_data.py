"""Official mainland ETF listings and exchange-timestamped Sina market quotes."""
import io
import re
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from zoneinfo import ZoneInfo

import akshare as ak
import pandas as pd
import requests

from screener import numeric
from etf_reference import (SSE_LIST, SZSE_INDEX_LIST, enrich_members, load_csi_indices,
                           load_cnindices, load_fund_types)
from market_sessions import session_at


SZSE_LIST = 'https://fund.szse.cn/marketdata/fundslist/index.html'
SINA_LIST = 'https://vip.stock.finance.sina.com.cn/fund_center/index.html#jjhqetf'
SHANGHAI = ZoneInfo('Asia/Shanghai')
EMPTY_QUOTE = dict.fromkeys(('price', 'change', 'amount', 'quote_time', 'bid', 'ask',
                             'spread_bps', 'iopv', 'premium_pct', 'iopv_time', 'iopv_time_kind',
                             'iopv_source_url', 'valuation_time_note'))
SINA_LINE = re.compile(r'var hq_str_((?:sh|sz)[0-9]{6})="([^"]*)";')
# The SSE fund list's published subClass and etfApType codes.
SSE_CATEGORY = {
    '01': '单市场股票（沪）ETF', '02': '单市场债券（沪）ETF', '03': '跨市场股票（沪深京）ETF',
    '04': '跨境ETF', '05': '交易型货币基金', '06': '黄金ETF', '07': '交易型货币基金',
    '08': '跨市场股票（沪深港京）ETF', '09': '单市场股票（科创板）ETF', '31': '跨市场股票（含科创板）ETF',
    '32': '跨市场债券（沪深）ETF', '33': '跨境ETF', '34': '多市场跨境ETF（日内回转）',
    '35': '多市场跨境ETF（非日内回转）', '36': '跨市场债券（银行间）ETF',
    '37': '现金申赎类债券ETF', '38': '商品期货ETF',
}


def _request(url, referer, *, timeout=(5, 15), attempts=2, **params):
    for attempt in range(attempts):
        try:
            response = requests.get(url, params=params, headers={'Referer': referer, 'User-Agent': 'Mozilla/5.0'},
                                    timeout=timeout)
            response.raise_for_status()
            return response
        except (requests.ConnectionError, requests.Timeout):
            if attempt + 1 == attempts:
                raise


def _sse_roster():
    params = {'sqlId': 'FUND_LIST', 'fundType': '00', 'isPagination': 'true',
              'pageHelp.pageSize': 3000, 'pageHelp.cacheSize': 1}
    rows, page_no = [], 1
    while True:
        reply = _request('https://query.sse.com.cn/sseQuery/commonSoaQuery.do', SSE_LIST, **params,
                         **{'pageHelp.pageNo': page_no, 'pageHelp.beginPage': page_no,
                            'pageHelp.endPage': page_no}).json()
        page, meta = reply['result'], reply['pageHelp']
        if reply.get('actionErrors') or not page or int(meta['pageNo']) != page_no:
            raise ValueError('上交所 ETF 名册分页不完整')
        rows.extend(page)
        if len(rows) == int(meta['total']):
            return rows
        if len(rows) > int(meta['total']) or page_no >= int(meta['pageCount']):
            raise ValueError('上交所 ETF 名册条数与交易所公布总数不符')
        page_no += 1


def _szse_roster():
    url = 'https://fund.szse.cn/api/report/ShowReport'
    params = {'CATALOGID': '1000_lf', 'TABKEY': 'tab1', 'selectJjlb': 'ETF'}
    report = _request(url + '/data', SZSE_LIST, **params, SHOWTYPE='JSON').json()[0]
    content = _request(url, SZSE_LIST, **params, SHOWTYPE='xlsx').content
    # The AKShare 1.20.39 wrapper passes raw bytes; pandas 3 requires a file-like object.
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', 'Workbook contains no default style', UserWarning)
        frame = pd.read_excel(io.BytesIO(content), engine='openpyxl', dtype=str, keep_default_na=False)
    if report.get('error') or frame.empty or len(frame) != int(report['metadata']['recordcount']):
        raise ValueError('深交所 ETF 名册条数与交易所公布总数不符')
    if not frame['基金类别'].eq('ETF').all():
        raise ValueError('深交所名册返回了请求类别以外的基金')
    return frame.to_dict('records')


def _szse_indices():
    response = _request('https://fund.szse.cn/api/report/ShowReport', SZSE_INDEX_LIST,
                        CATALOGID='fund_etf', TABKEY='tab1', SHOWTYPE='xlsx')
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', 'Workbook contains no default style', UserWarning)
        frame = pd.read_excel(io.BytesIO(response.content), dtype=str, keep_default_na=False)
    result = {}
    for code, value in zip(frame['证券代码'], frame['拟合指数']):
        parts = value.strip().split(maxsplit=1)
        if parts and parts[0] not in {'-', '--'}:
            result['sz' + code] = (parts[0].upper(), parts[1] if len(parts) > 1 else '')
    return result


def _members(sh_rows, sz_rows, today, sz_indices=None, csi=None, cnindex=None, fund_types=None):
    members = {}
    sh_indices = {}

    def add(market, code, name, category, listed, manager):
        if not re.fullmatch('[0-9]{6}', code) or not name or name == '-':
            raise ValueError('交易所 ETF 代码或名称不完整')
        listed_date = date.fromisoformat(listed)
        if listed_date > today:
            return
        symbol = market + code
        if symbol in members:
            raise ValueError(f'交易所 ETF 名册代码重复 {symbol}')
        members[symbol] = {'symbol': symbol, 'name': name, 'exchange': '上交所' if market == 'sh' else '深交所',
                           'category': category, 'listed_date': listed_date.isoformat(), 'manager': manager}

    for row in sh_rows:
        if row['fundType'] == '00':
            category = SSE_CATEGORY.get(row['subClass'], 'ETF')
            if row['etfApType'] == '1' and row['subClass'] in {'01', '03', '08', '09', '31'}:
                category = '主动股票ETF'
            add('sh', row['fundCode'], row['secNameFull'], category, row['listingDate'], row['companyName'])
            if row['etfApType'] != '1' and row.get('INDEX_CODE'):
                sh_indices['sh' + row['fundCode']] = (row['INDEX_CODE'].strip().upper(),
                                                       (row.get('INDEX_NAME') or '').strip())
    for row in sz_rows:
        if row['基金类别'] == 'ETF':
            add('sz', row['基金代码'], row['基金简称'], row['投资类别'] or 'ETF', row['上市日期'], row['基金管理人'])
    if {symbol[:2] for symbol in members} != {'sh', 'sz'}:
        raise ValueError('沪深 ETF 名册未完整取得')
    enrich_members(members, sh_indices, sz_indices or {}, csi or {}, cnindex or {}, fund_types or {})
    return members


def _quote(price, change, amount, stamp=None):
    price, amount = numeric(price), numeric(amount)
    price = price if price is not None and price > 0 else None
    return {'price': price, 'change': numeric(change) if price is not None else None,
            'amount': amount if amount is not None and amount >= 0 else None, 'quote_time': stamp}


def _parse_sina_quotes(text, requested):
    quotes = {}
    for symbol, payload in SINA_LINE.findall(text):
        fields = payload.split(',')
        if symbol not in requested or len(fields) < 32:
            continue
        try:
            stamp = datetime.strptime(f'{fields[30]} {fields[31]}', '%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
        price, previous = numeric(fields[3]), numeric(fields[2])
        change = round((price / previous - 1) * 100, 3) if price and previous and previous > 0 else None
        quote = _quote(price, change, fields[9], stamp.isoformat(sep=' '))
        # Use level-one resting orders (shares, RMB/ETF unit). Headline bid/ask
        # fields 6/7 can retain earlier quotes when the actual book is one-sided.
        bid, ask = _book_price(fields[11], fields[10]), _book_price(fields[21], fields[20])
        spread = (ask - bid) / ((ask + bid) / 2) * 10000 if bid and ask and ask >= bid else None
        quote.update(bid=bid, ask=ask, spread_bps=round(spread, 4) if spread is not None else None)
        quotes[symbol] = quote
    return quotes


def _book_price(value, size):
    price, size = numeric(value), numeric(size)
    return price if price and price > 0 and size and size > 0 else None


def _iopv_batch(symbols):
    # Same-row last price, indicative value and instrument update timestamp.
    secids = [('1.' if s.startswith('sh') else '0.') + s[2:] for s in symbols]
    data = _request('https://push2.eastmoney.com/api/qt/ulist.np/get', 'https://quote.eastmoney.com/',
                    timeout=(5, 8), attempts=1,
                    secids=','.join(secids), fltt=2, fields='f2,f12,f13,f124,f297,f441').json()
    values = {}
    for row in (data.get('data') or {}).get('diff', []):
        exchange = {1: 'sh', 0: 'sz'}.get(row.get('f13'))
        if not exchange:
            continue
        symbol = exchange + str(row.get('f12'))
        value, price, seconds = (numeric(row.get(f)) for f in ('f441','f2','f124'))
        if symbol not in symbols or not (value and value > 0 and price and price > 0 and seconds):
            continue
        try:
            stamp = datetime.fromtimestamp(seconds, SHANGHAI)
        except (ValueError, OSError, OverflowError):
            continue
        if stamp.strftime('%Y%m%d') != str(row.get('f297')):
            continue
        values[symbol] = (price, value, stamp.replace(tzinfo=None))
    return values


def _valuation(symbol, quote, reference):
    if reference is None or not quote.get('quote_time'):
        return {}
    price, iopv, stamp = reference
    trade_time = datetime.fromisoformat(quote['quote_time'])
    # Both sources must identify the same trade price within one IOPV refresh
    # interval. The time describes a snapshot; separate recomputation time is
    # unavailable. A closing/after-hours snapshot can carry the last IOPV.
    if (quote.get('price') != price or trade_time.date() != stamp.date()
            or abs((trade_time - stamp).total_seconds()) > 15):
        return {}
    clocks = [t.strftime('%H:%M:%S') for t in (trade_time, stamp)]
    same_session = (all('09:30:00' <= t <= '11:30:00' for t in clocks)
                    or all('13:00:00' <= t <= '15:00:00' for t in clocks))
    if same_session:
        time_note = 'IOPV时间为行情快照时刻，未单独披露净值计算时刻。'
    else:
        when = '收盘后' if max(clocks) > '15:00:00' else '非连续交易时段'
        time_note = f'{when}参考净值的独立计算时刻未确认，未计算折溢价。'
    return {'iopv': iopv, 'premium_pct': round((price / iopv - 1) * 100, 4) if same_session else None,
            'iopv_time': stamp.isoformat(sep=' '), 'iopv_time_kind': '行情快照',
            'iopv_source_url': f'https://quote.eastmoney.com/{symbol}.html', 'valuation_time_note': time_note}


def _dated_batch(symbols):
    url = 'https://hq.sinajs.cn/list=' + ','.join(symbols)
    reply = _request(url, 'https://finance.sina.com.cn/', timeout=(3, 5))
    text = reply.content.decode('gb18030', errors='replace')
    if not SINA_LINE.search(text):
        raise ValueError('新浪 ETF 批量行情格式异常')
    return _parse_sina_quotes(text, set(symbols))


def _akshare_quotes():
    frame = ak.fund_etf_category_sina(symbol='ETF基金')
    return {r['代码']: _quote(r['最新价'], r['涨跌幅'], r['成交额']) for r in frame.to_dict('records')}


def _assemble(members, dated, ak_quotes, references=None):
    items, dates = [], set()
    fallbacks = missing = 0
    for symbol in sorted(members):
        if symbol in dated:
            quote = dated[symbol]
            dates.add(quote['quote_time'][:10])
        elif symbol in ak_quotes:
            quote = ak_quotes[symbol]
            fallbacks += 1
        else:
            quote = EMPTY_QUOTE
            missing += 1
        valuation = _valuation(symbol, quote, (references or {}).get(symbol))
        item = {**members[symbol], **EMPTY_QUOTE, **quote, **valuation}
        item['underlying_session'] = (session_at(item.get('investment_market'), item['quote_time'])
                                      if item.get('asset_type') == 'equity' else None)
        items.append(item)
    if missing == len(items):
        raise ValueError('新浪与 AKShare 均未返回名册内 ETF 行情')
    coverage = {
        'exchange_counts': dict(Counter(row['exchange'] for row in items)),
        'akshare_matches': len(members.keys() & ak_quotes.keys()),
        'dated_quotes': len(items) - fallbacks - missing, 'akshare_fallback_quotes': fallbacks,
        'missing_quotes': missing, 'available_prices': sum(row['price'] is not None for row in items),
        'quote_dates': sorted(dates),
        'asset_counts': dict(Counter(row.get('asset_type', 'unknown') for row in items)),
        'index_matches': sum(bool(row.get('index_key')) for row in items),
        'two_sided_books': sum(row['spread_bps'] is not None for row in items),
        'matched_iopv': sum(row['iopv'] is not None for row in items),
        'premium_count': sum(row['premium_pct'] is not None for row in items),
        'roster_urls': {'上交所': SSE_LIST, '深交所': SZSE_LIST},
    }
    source = '沪深交易所基金名册、新浪财经 ETF 行情'
    if ak_quotes:
        source += '（含 AKShare 新浪 ETF 板块核对）'
    if coverage['matched_iopv']:
        source += '、东方财富同价同时段行情快照 IOPV'
    return {'items': items, 'source': source, 'source_url': SINA_LIST,
            'quote_date': next(iter(dates)) if len(dates) == 1 and not fallbacks else None,
            'coverage': coverage}


def _optional(job):
    try:
        return job.result()
    except Exception:
        # Third-party references can be delayed, offline or change format.
        # Keep every confirmed exchange listing and its primary market quote.
        return {}


def _roster(today):
    with ThreadPoolExecutor(max_workers=8) as pool:
        sh_job = pool.submit(_sse_roster)
        sz_job = pool.submit(_szse_roster)
        extra = [pool.submit(f) for f in (_szse_indices, load_csi_indices, load_cnindices, load_fund_types)]
        return _members(sh_job.result(), sz_job.result(), today, *[_optional(job) for job in extra])


def fetch_etfs(cached=None, start_valuations=None):
    """Reuse only today's exchange metadata. Always replace every quote and valuation."""
    today = datetime.now(SHANGHAI).date()
    meta = (cached or {}).get('meta', {})
    roster_date = meta.get('roster_date') or meta.get('fetched_at', '')[:10]
    if (roster_date == today.isoformat() and meta.get('coverage', {}).get('roster_urls')
            and len(cached['items']) == meta.get('total') and cached['items']):
        members = {r['symbol']: {k:v for k,v in r.items() if k not in EMPTY_QUOTE and k != 'underlying_session'}
                   for r in cached['items']}
    else:
        members = _roster(today)
    symbols = sorted(members)
    if start_valuations:
        start_valuations(symbols)
    with ThreadPoolExecutor(max_workers=8) as pool:
        batches = [symbols[i:i + 220] for i in range(0, len(symbols), 220)]
        jobs = [(batch, pool.submit(_dated_batch, batch)) for batch in batches]
        dated = {}
        failed = []
        for batch, job in jobs:
            try:
                dated.update(job.result())
            except (requests.RequestException, ValueError):
                failed.extend(batch)
        ak_quotes = _optional(pool.submit(_akshare_quotes)) if members.keys() - dated.keys() else {}
        if any(s not in ak_quotes for s in failed):
            raise ValueError('ETF 行情批次获取不完整，保留上次快照')
    return {**_assemble(members, dated, ak_quotes), 'roster_date': today.isoformat()}


def supplement_valuations(snapshot, jobs):
    """Return a separate snapshot so late estimates can never mutate newer prices."""
    refs = {s:v for job in jobs for s,v in _optional(job).items()}
    if jobs and all(job.cancelled() or job.exception() for job in jobs):
        raise RuntimeError('参考净值源暂不可用')
    rows = [{**r, **_valuation(r['symbol'], r, refs.get(r['symbol']))} for r in snapshot['items']]
    count = sum(r['iopv'] is not None for r in rows)
    if not count:
        return None
    meta = snapshot['meta']
    coverage = dict(meta['coverage'], matched_iopv=count,
                    premium_count=sum(r['premium_pct'] is not None for r in rows))
    return {'items':rows, 'meta':dict(meta, coverage=coverage,
                                     source=meta['source'] + '、东方财富同价同时段行情快照 IOPV')}
