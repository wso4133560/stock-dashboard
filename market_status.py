"""Coordinate stock, ETF and futures refreshes without coupling their publications."""
from datetime import datetime
from threading import Lock

from dashboard_core import SHANGHAI
from screener import numeric


def _quote_time(raw, day):
    if not isinstance(raw, str):
        return None
    if day and len(raw) == 8:
        raw = day + ' ' + raw
    if len(raw) < 16 or raw[10] not in ' T':
        return None
    try:
        stamp = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return stamp.astimezone(SHANGHAI).replace(tzinfo=None) if stamp.tzinfo else stamp


def daily_breadth(rows, day):
    counts = {'date': day, 'total': len(rows), 'up': 0, 'down': 0, 'flat': 0, 'unavailable': 0}
    for row in rows:
        change = numeric(row.get('涨跌幅'))
        stamp = _quote_time(row.get('时间戳'), day)
        if (not stamp or stamp.date().isoformat() != day or change is None
                or (numeric(row.get('最新价')) or 0) <= 0 or (numeric(row.get('成交量')) or 0) <= 0):
            counts['unavailable'] += 1
        elif change > 0:
            counts['up'] += 1
        elif change < 0:
            counts['down'] += 1
        else:
            counts['flat'] += 1
    return counts


def quotation_clock(rows, field, day, price_field):
    stamps = []
    for row in rows:
        if (numeric(row.get(price_field)) or 0) > 0:
            stamp = _quote_time(row.get(field), day)
            if stamp:
                stamps.append(stamp.isoformat(sep=' ', timespec='seconds'))
    stamps.sort()
    return {'at': stamps[len(stamps)//2] if stamps else None, 'first': stamps[0] if stamps else None,
            'last': stamps[-1] if stamps else None, 'dated': len(stamps), 'total': len(rows)}


def compare_clocks(stock, etf):
    if not stock['at'] or not etf['at']:
        return {'state': 'unknown', 'label': '行情时间不完整'}
    if any(clock['first'][:10] != clock['last'][:10] for clock in (stock, etf)):
        return {'state': 'mixed', 'label': '同一名单含多个交易日的行情'}
    if stock['at'][:10] != etf['at'][:10]:
        return {'state': 'cross_day', 'label': '行情来自不同交易日'}
    gap = abs(datetime.fromisoformat(stock['at']) - datetime.fromisoformat(etf['at'])).total_seconds()
    if gap > 300:
        return {'state': 'gap', 'label': f'行情时间相差约 {round(gap / 60)} 分钟'}
    return {'state': 'aligned', 'label': '行情时间相差不超过 5 分钟'}


class MarketStatus:
    def __init__(self, stocks, etfs, futures):
        self.stocks, self.etfs, self.futures = stocks, etfs, futures
        self.lock = Lock()
        self.cache = {}

    def _file_clock(self, key, publisher, field):
        job = publisher.status()
        try:
            info = publisher.path.stat()
            revision = f'{info.st_mtime_ns}-{info.st_ino}'
        except FileNotFoundError:
            revision = None
        if key not in self.cache or self.cache[key][0] != revision:
            snapshot = publisher.read()
            rows = snapshot['items']
            if key == 'futures':
                rows = [row for row in rows if row.get('main')]
            clock = quotation_clock(rows, field, None, 'price')
            self.cache[key] = revision, {**clock, 'version':snapshot['meta'].get('fetched_at'),
                                         'revision':revision}
        return {**self.cache[key][1], 'job':job}

    def read(self):
        with self.lock:
            # A publisher marks its job done after installing its snapshot. Read the
            # job first so a completed status never accompanies the replaced version.
            stock_job = self.stocks.status()
            dataset = self.stocks.display_dataset() if stock_job.get('preview_id') else self.stocks.current_dataset()
            sid = (dataset or {}).get('id')
            if 'stocks' not in self.cache or self.cache['stocks'][0] != sid:
                rows = self.stocks.catalog(dataset) if dataset else []
                clock = quotation_clock(rows, '时间戳', (dataset or {}).get('date'), '最新价')
                self.cache['stocks'] = sid, {**clock, 'version': sid}
            stocks = {**self.cache['stocks'][1], 'job': stock_job}
            etfs = self._file_clock('etfs', self.etfs, 'quote_time')
            futures = self._file_clock('futures', self.futures, 'time')
        # Futures use a trading date which may differ from the calendar date at night.
        return {'stocks': stocks, 'etfs': etfs, 'futures': futures, 'comparison': compare_clocks(stocks, etfs)}

    def start(self):
        for publisher in (self.stocks, self.etfs, self.futures):
            try:
                publisher.start_update()
            except RuntimeError:
                # A single-tab refresh already owns this publisher. Join that job.
                if publisher.status()['state'] not in ('running', 'done', 'failed'):
                    raise
        return self.read()
