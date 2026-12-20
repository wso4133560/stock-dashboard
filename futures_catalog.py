"""Domestic futures quotes, independent of the stock and ETF refresh queues."""
import json
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

import akshare as ak
from akshare.utils import http
from requests import RequestException

from dashboard_core import SHANGHAI, read_json, save_json
from screener import numeric


EXCHANGES = {'shfe':'上期所', 'dce':'大商所', 'czce':'郑商所', 'cffex':'中金所',
             'ine':'上期能源', 'gfex':'广期所'}
FEED = 'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQFuturesData'
MINUTES = 'https://stock2.finance.sina.com.cn/futures/api/jsonp.php/=/InnerFuturesNewService.getFewMinLine'
CONTRACT = re.compile(r'([A-Z]+)([0-9]{2})(0[1-9]|1[0-2])')


def positive(value):
    number = numeric(value)
    return number if number is not None and number > 0 else None


def contracts(product, batch, today):
    """Skip synthetic continuous symbols and obsolete months still in the feed."""
    rows = []
    for raw in batch:
        symbol = str(raw.get('symbol', '')).upper()
        match = CONTRACT.fullmatch(symbol)
        exchange = EXCHANGES.get(raw.get('exchange'))
        if not match or not exchange:
            continue
        try:
            stamp = datetime.strptime(f"{raw['tradedate']} {raw['ticktime']}", '%Y-%m-%d %H:%M:%S')
        except (KeyError, ValueError):
            continue
        if (stamp.date() < today - timedelta(days=15)
                or symbol[-4:] < max(today, stamp.date()).strftime('%y%m')):
            continue
        price = positive(raw.get('trade'))
        previous = positive(raw.get('presettlement')) or positive(raw.get('prevsettlement'))
        delta = round(price - previous, 6) if price and previous else None
        rows.append({'symbol':symbol, 'product':match[1], 'name':product.removesuffix('期货'),
                     'exchange':exchange, 'price':price, 'previous':previous, 'delta':delta,
                     'change':round(100 * delta / previous, 4) if delta is not None else None,
                     'open':positive(raw.get('open')), 'high':positive(raw.get('high')),
                     'low':positive(raw.get('low')), 'volume':numeric(raw.get('volume')),
                     'bid':positive(raw.get('bidprice1')), 'ask':positive(raw.get('askprice1')),
                     'bid_size':numeric(raw.get('bidvol1')), 'ask_size':numeric(raw.get('askvol1')),
                     'position':numeric(raw.get('position')), 'time':stamp.isoformat(sep=' '),
                     'main':False})
    if rows:
        # The feed's synthetic 0 suffix can be missing or named like a delivery month.
        # Rank actual contracts only, using volume to break open-interest ties.
        leader = max(rows, key=lambda r: (r['position'] or 0, r['volume'] or 0))
        if (leader['position'] or 0) > 0:
            leader['main'] = True
    return rows


def minute_bars(payload):
    """Read AKShare's Sina minute feed, retaining the original candle timestamps."""
    batch = json.loads(payload.partition('=(')[2].partition(');')[0])
    indexed = {}
    if isinstance(batch, list):
        for raw in batch:
            if not isinstance(raw, dict):
                continue
            stamp = str(raw.get('d'))
            try:
                datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S')
            except ValueError:
                continue
            op, high, low, close = (positive(raw.get(k)) for k in 'ohlc')
            if not all((op, high, low, close)) or low > min(op, close) or high < max(op, close):
                continue
            volume = numeric(raw.get('v'))
            indexed[stamp] = dict(time=stamp, open=op, high=high, low=low, close=close,
                                  volume=volume if volume is not None and volume >= 0 else None)
    if not indexed:
        raise ValueError('暂无有效分钟线')
    return [indexed[t] for t in sorted(indexed)[-120:]]


def fetch_futures(progress):
    # Same feed as AKShare futures_zh_realtime. Use the mark directly to
    # retain raw quote precision and apply per-request timeouts.
    marks = ak.futures_symbol_mark().to_dict('records')
    local = threading.local()
    today = datetime.now(SHANGHAI).date()

    def fetch(mark):
        if not hasattr(local, 'session'):
            local.session = http.Session()
        for attempt in range(2):
            try:
                response = local.session.get(FEED, params=dict(node=mark['mark'], page=1, num=100,
                                             sort='position', asc=0, base='futures'), timeout=(4, 7))
                response.raise_for_status()
                batch = response.json()
                if not isinstance(batch, list) or not all(isinstance(r, dict) for r in batch):
                    raise ValueError('期货行情格式异常')
                return contracts(mark['symbol'], batch, today)
            except (RequestException, ValueError):
                if attempt:
                    raise

    rows, failed = [], []
    with ThreadPoolExecutor(max_workers=10) as pool:
        jobs = {pool.submit(fetch, mark):mark['symbol'] for mark in marks}
        for i, job in enumerate(as_completed(jobs), 1):
            try:
                rows.extend(job.result())
            except (RequestException, ValueError):
                failed.append(jobs[job])
            progress(i, len(jobs))
    if len(failed) > len(marks)*.1 or len({r['exchange'] for r in rows}) < len(EXCHANGES):
        raise ValueError('交易所或品种行情返回不完整')
    return rows, sorted(failed)


class FuturesCatalog:
    def __init__(self, root, fetcher=None):
        self.root = Path(root)
        self.path = self.root / '.server' / 'futures.json'
        self.fetcher = fetcher or fetch_futures
        self.lock = threading.RLock()
        self.charts = {}
        self.chart_slots = threading.BoundedSemaphore(4)
        self.state = {'state':'idle'}

    def minutes(self, symbol, period):
        if period not in ('1', '5', '15'):
            raise ValueError('仅支持 1、5、15 分钟')
        if not CONTRACT.fullmatch(symbol) or not any(r['symbol'] == symbol for r in self.read()['items']):
            raise KeyError(symbol)
        key = (symbol, period)
        with self.lock:
            cached = self.charts.get(key)
            if cached and time.monotonic() - cached[0] < 30:
                return cached[1]
        if not self.chart_slots.acquire(timeout=2):
            raise RuntimeError('分钟线请求较多，请稍后重试')
        try:
            response = http.get(MINUTES, params={'symbol':symbol, 'type':period}, timeout=(3, 6))
            response.raise_for_status()
            data = {'symbol':symbol, 'period':period, 'bars':minute_bars(response.text)}
        except (RequestException, ValueError) as exc:
            raise RuntimeError('暂时无法获取该合约的分钟线') from exc
        finally:
            self.chart_slots.release()
        with self.lock:
            if len(self.charts) >= 64:
                self.charts.pop(next(iter(self.charts)))
            self.charts[key] = time.monotonic(), data
        return data

    def status(self):
        with self.lock:
            return dict(self.state)

    def read(self):
        with self.lock:
            data = read_json(self.path) if self.path.exists() else {'meta':{},'items':[]}
            return {**data, 'status':self.status()}

    def start_update(self):
        with self.lock:
            if self.state['state'] == 'running':
                raise RuntimeError('期货价格正在更新')
            self.state = {'state':'running','message':'正在更新期货报价','done':0,'total':0}
        threading.Thread(target=self._refresh, daemon=True, name='futures-quotes').start()

    def _progress(self, done, total):
        with self.lock:
            self.state.update(done=done, total=total)

    def _refresh(self):
        try:
            rows, failed = self.fetcher(self._progress)
            main = sum(r['main'] for r in rows)
            snapshot = self.read()
            old = snapshot['meta']
            if (not main or len(set(r['symbol'] for r in rows)) != len(rows)
                    or main < old.get('main_count', 0)*.9
                    or sum(bool(r['price']) for r in rows if r['main']) < main*.9):
                raise ValueError('期货合约数量或有效报价异常')
            meta = {'fetched_at':datetime.now(SHANGHAI).isoformat(timespec='seconds'),
                    'main_count':main, 'failed':failed}
            if old.get('fetched_at'):
                meta['compared_at'] = old['fetched_at']
                previous = {r['symbol']: r.get('position') for r in snapshot['items']}
                rows = [dict(r, position_delta=r['position'] - previous[r['symbol']]
                             if previous.get(r['symbol']) is not None and r.get('position') is not None
                             else None) for r in rows]
            temp = self.root / 'temp'
            temp.mkdir(exist_ok=True)
            self.path.parent.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=temp, prefix='futures-') as folder:
                pending = Path(folder) / 'quotes.json'
                save_json(pending, {'meta':meta, 'items':sorted(rows,key=lambda r:r['symbol'])})
                with self.lock:
                    os.replace(pending, self.path)
                    note = f'，{len(failed)} 个品种未取到' if failed else ''
                    self.state = {'state':'done', 'message':f'已更新 {main} 个主力合约，共 {len(rows)} 个月份合约{note}'}
        except Exception as exc:
            with self.lock:
                self.state = {'state':'failed', 'message':f'期货更新失败，未替换本地快照。{exc}'}
