"""Local stock catalog and atomic, manually triggered AKShare updates."""
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, time, timedelta
from pathlib import Path
from time import monotonic
from zoneinfo import ZoneInfo

import akshare as ak
from akshare.stock.quote import stock_zh_a_sina as sina
from akshare.utils import http
from requests.exceptions import ConnectionError, Timeout

from fetch_profiles import fetch_profile
from screener import analyze, numeric


SHANGHAI = ZoneInfo('Asia/Shanghai')
ORDINARY = '普通账户通常可交易'
SYMBOL = re.compile(r'(?:sh|sz|bj)[0-9]{6}')
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')


def read_json(path):
    with path.open(encoding='utf-8') as stream:
        return json.load(stream)


def save_json(path, data):
    with path.open('w', encoding='utf-8') as stream:
        stream.write(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')))


def market_access(symbol, name):
    code = symbol[2:]
    if symbol.startswith('bj'):
        board, status = '北交所', '需开通北交所权限'
    elif symbol.startswith('sh') and code.startswith(('688', '689')):
        board, status = '科创板', '需开通科创板权限'
    elif symbol.startswith('sz') and code.startswith(('300', '301')):
        board, status = '创业板', '需开通创业板权限'
    elif symbol.startswith('sz') and code.isdigit() and 1001 <= int(code) <= 1199:
        board, status = '沪深主板', '主板存托凭证，非普通A股'
    elif ((symbol.startswith('sh') and code.startswith(('600', '601', '603', '605')))
          or (symbol.startswith('sz') and code.isdigit() and 1 <= int(code) <= 4999)):
        board, status = '沪深主板', ORDINARY
    else:
        board, status = '其他或未知', '交易权限待确认'
    normalized = name.upper().replace(' ', '')
    if normalized.startswith(('XD', 'XR', 'DR')):
        normalized = normalized[2:]
    if normalized.startswith('退市') or normalized.endswith('退'):
        status = '退市整理，需确认交易权限'
    elif normalized.startswith(('ST', '*ST', 'S*ST', 'SST')):
        status = ('风险警示：需确认风险揭示及交易权限' if board == '沪深主板' else status + '；风险警示需确认')
    return board, status


def select_universe(snapshot):
    selected, excluded = [], []
    for row in snapshot:
        code, name = row['代码'], row['名称']
        _, status = market_access(code, name)
        if status == ORDINARY:
            selected.append(row)
        else:
            excluded.append({**row, '排除原因': status})
    return selected, excluded


def sort_stocks(rows, sort, order):
    if sort not in ('price', 'change', 'code') or order not in ('asc', 'desc'):
        raise ValueError('排序参数无效')
    rows = sorted(rows, key=lambda row: row['代码'])
    if sort == 'code':
        return rows if order == 'asc' else rows[::-1]
    field = '最新价' if sort == 'price' else '涨跌幅'
    def key(row):
        value = numeric(row.get(field))
        return (True, 0) if value is None else (False, -value if order == 'desc' else value)
    return sorted(rows, key=key)


def validated_bars(raw, previous, date):
    bars = {}
    for bar in raw:
        stamp = bar['day']
        if stamp[:10] not in (previous, date):
            continue
        if len(stamp) != 19 or stamp[10] != ' ':
            raise ValueError('分钟时间格式异常')
        clock = datetime.fromisoformat(stamp).time()
        if not (time(9, 30) <= clock <= time(11, 30) or time(13) <= clock <= time(15)):
            continue
        op, hi, lo, cl, vol = [numeric(bar.get(k)) for k in ('open', 'high', 'low', 'close', 'volume')]
        if None in (op, hi, lo, cl, vol) or not (0 < lo <= min(op, cl) <= max(op, cl) <= hi and vol >= 0):
            raise ValueError(f'{stamp} 分钟价格或成交量异常')
        bars[stamp] = bar
    return [bars[stamp] for stamp in sorted(bars)]


def trading_minutes(clock):
    """Elapsed minutes in the two continuous sessions, excluding lunch."""
    minute = clock.hour * 60 + clock.minute
    return min(120, max(0, minute - 570)) + min(120, max(0, minute - 780))


def merge_tail(cached, fresh, date):
    """Keep the verified prefix, replacing the open candle and its neighbours."""
    if not fresh or fresh[-1]['day'][:10] != date or fresh[-1]['day'] < cached[-1]['day']:
        return None
    start = fresh[0]['day']
    # Require a common settled anchor and the old last bar. A missing overlap
    # or revised anchor needs a new two-day response, never a guessed splice.
    anchor = next((i for i,b in enumerate(cached) if b['day'] >= start), None)
    if anchor is None or anchor >= len(cached)-1 or cached[anchor] != fresh[0]:
        return None
    if [r['day'] for r in cached[anchor:]] != [r['day'] for r in fresh if r['day'] <= cached[-1]['day']]:
        return None
    return cached[:anchor] + fresh


def load_history(source, previous, date):
    if source:
        try:
            return validated_bars(read_json(source), previous, date)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # A damaged or missing local copy must not prevent a full download.
            pass
    return []


def fetch_minutes(provider, code, previous, date, cached, now, force_full=False):
    if (not force_full and hasattr(provider, 'minute_tail') and len(cached) >= 2 and cached[0]['day'][:10] == previous
            and cached[-1]['day'][:10] == date and now.date().isoformat() == date):
        last = datetime.fromisoformat(cached[-1]['day'])
        length = max(16, trading_minutes(now) - trading_minutes(last) + 10)
        try:
            recent = validated_bars(provider.minute_tail(code, previous, date, length), previous, date)
            merged = merge_tail(cached, recent, date)
            if merged:
                return merged, 'incremental'
        except (KeyError, TypeError, ValueError):
            pass
    bars = validated_bars(provider.minutes(code, previous, date), previous, date)
    if bars and cached and bars[-1]['day'] < cached[-1]['day']:
        raise ValueError('分钟源返回的记录早于已保存行情')
    return bars, 'full'


class AKShareProvider:
    profile = staticmethod(fetch_profile)
    quote_fields = {'trade':'最新价', 'pricechange':'涨跌额', 'changepercent':'涨跌幅',
                    'buy':'买入', 'sell':'卖出', 'settlement':'昨收', 'open':'今开',
                    'high':'最高', 'low':'最低', 'volume':'成交量', 'amount':'成交额'}

    def __init__(self):
        self.local = threading.local()

    def _get(self, url, **params):
        # Reuse connections within each worker, retaining AKShare's proxy settings.
        if not hasattr(self.local, 'session'):
            self.local.session = http.Session()
        for attempt in range(2):
            try:
                response = self.local.session.get(url, params=params, timeout=(4, 6))
                response.raise_for_status()
                return response.text
            except (ConnectionError, Timeout):
                if attempt:
                    raise

    def trading_dates(self):
        dates = {str(day)[:10] for day in ak.stock_zh_index_daily(symbol='sh000001')['date']}
        today = datetime.now(SHANGHAI).date().isoformat()
        if today not in dates:
            index_minutes = ak.stock_zh_a_minute(symbol='sh000001', period='1', adjust='')
            dates.update(str(stamp)[:10] for stamp in index_minutes['day'])
        return sorted(dates)

    def snapshot(self):
        # Same symbol order and fields as stock_zh_a_spot, with bounded parallel I/O.
        count = int(json.loads(self._get(sina.zh_sina_a_stock_count_url)))
        size = 100

        def page(number):
            params = dict(sina.zh_sina_a_stock_payload, page=number, num=size)
            data = json.loads(self._get(sina.zh_sina_a_stock_url, **params))
            if not isinstance(data, list) or len(data) != min(size, count - (number - 1) * size):
                raise RuntimeError(f'行情快照第 {number} 页不完整')
            return [{'代码': r['symbol'], '名称': r['name'], '时间戳': r['ticktime'],
                     **{name: float(r[key]) if r[key] is not None else None
                        for key, name in self.quote_fields.items()}} for r in data]

        with ThreadPoolExecutor(max_workers=10) as pool:
            pages = pool.map(page, range(1, (count + size - 1) // size + 1))
            return [row for batch in pages for row in batch]

    def minutes(self, symbol, previous, date):
        # AKShare's unadjusted 1-minute feed defaults to 1,970 bars. Two A-share
        # sessions need 480, plus room for auction/boundary records.
        return self.minute_tail(symbol, previous, date, 510)

    def minute_tail(self, symbol, previous, date, length):
        raw = self._get('https://quotes.sina.cn/cn/api/jsonp_v2.php/=/CN_MarketDataService.getKLineData',
                        symbol=symbol, scale=1, ma='no', datalen=length)
        try:
            data = json.loads(raw.split('=(', 1)[1].split(');', 1)[0])
            if isinstance(data, list):
                return [bar for bar in data if bar['day'][:10] in (previous, date)]
        except (IndexError, ValueError, KeyError, TypeError):
            pass
        # Preserve AKShare's alternate callback handling on a format change.
        frame = ak.stock_zh_a_minute(symbol=symbol, period='1', adjust='')
        return [] if frame is None or frame.empty else frame.to_dict('records')


def enrich(row, business, boards):
    return {**row, '交易所': '上海证券交易所' if row['代码'].startswith('sh') else '深圳证券交易所',
            '交易权限': ORDINARY, '主营业务': business.get('主营业务', ''),
            '业务资料时间': business.get('获取时间', ''), '资料来源': business.get('来源', ''),
            '申万行业': boards.get('申万行业', ''), '概念板块': boards.get('概念板块', [])}


def cached_profile(before):
    return ({'主营业务': before.get('主营业务'), '获取时间': before.get('业务资料时间'),
             '来源': before.get('资料来源')},
            {'申万行业': before.get('申万行业'), '概念板块': before.get('概念板块', [])})


class MinuteQueue:
    """A per-refresh work list. A chart request moves its symbol to the front."""

    def __init__(self, selected, old_rows, stage):
        self.stage = stage
        self.changed = threading.Condition()
        self.pending = OrderedDict((r['代码'], r) for r in selected)
        self.ready = {}
        self.last_bar = {}
        self.new_quotes = None
        self.refresh = None
        self.accepting = True
        self.closed = False
        self.analysis = analyze([enrich(r, *cached_profile(old_rows.get(r['代码'], {}))) for r in selected])

    def take(self):
        with self.changed:
            return self.pending.popitem(last=False)[1] if self.pending else None

    def finish(self, item, last_bar=''):
        with self.changed:
            self.ready[item['代码']] = item.get('分钟提示')
            self.last_bar[item['代码']] = last_bar
            self.changed.notify_all()
            return len(self.ready)

    def replace_quotes(self, selected, excluded, stamp):
        with self.changed:
            self.new_quotes = selected, excluded, stamp
            for row in selected:
                code = row['代码']
                # Only catch up candles that predate the newer quote's minute.
                if code in self.ready and self.last_bar[code] < stamp[:10] + ' ' + (row.get('时间戳') or '')[:5]:
                    del self.ready[code]
                    self.pending[code] = row
                elif code in self.pending:
                    self.pending[code] = row
            return len(self.ready)

    def read(self, row):
        code = row['代码']
        with self.changed:
            if code in self.pending:
                self.pending.move_to_end(code, last=False)
            self.changed.wait_for(lambda: self.closed or code in self.ready, timeout=25)
            if self.closed:
                raise RuntimeError('行情版本已切换，请刷新列表')
            if code not in self.ready:
                return {**row, '分钟提示': '该股票正在同步，请稍后再查看'}, []
            if self.ready[code]:
                row = {**row, '分钟提示': self.ready[code]}
            path = self.stage / 'minute_data' / (code + '.json')
            return row, read_json(path) if path.is_file() else []

    def close(self):
        # No readers can hold an open file during rename or rollback on Windows.
        with self.changed:
            self.closed = True
            self.changed.notify_all()


class StockService:
    def __init__(self, root, provider=None, now=None, min_universe=4000):
        self.root = Path(root).resolve()
        self.storage = self.root / '.server'
        self.provider = provider or AKShareProvider()
        self.now = now or (lambda: datetime.now(SHANGHAI))
        self.min_universe = min_universe
        self.lock = threading.RLock()
        self.catalog_lock = threading.Lock()
        self.preview = None
        self.cache_id, self.rows, self.sectors = None, [], []
        self.state = {'state': 'idle', 'message': '', 'done': 0, 'total': 0}

    def current_dataset(self):
        pointer = self.storage / 'current.json'
        if pointer.exists():
            run = read_json(pointer)['id']
            if not re.fullmatch('[0-9a-f]{32}', run):
                raise ValueError('版本标识无效')
            path = self.storage / 'runs' / run
            return {**read_json(path / 'metadata.json'), 'path': path}
        for path in sorted((self.root / 'output').glob('*'), reverse=True):
            if DATE.fullmatch(path.name) and (path / 'selected.json').is_file() and (path / 'metadata.json').is_file():
                return {**read_json(path / 'metadata.json'), 'id': 'legacy-' + path.name, 'path': path}
        return None

    def catalog(self, dataset=None):
        return self.analysis(dataset)[0]

    def display_dataset(self):
        with self.lock:
            return self.preview or self.current_dataset()

    def analysis(self, dataset=None):
        dataset = dataset or self.current_dataset()
        if not dataset:
            return [], []
        if dataset.get('preview'):
            return dataset['_analysis']
        with self.catalog_lock:
            if self.cache_id != dataset['id']:
                base = dataset['path']
                if (base / 'catalog.json').exists():
                    rows = read_json(base / 'catalog.json')
                else:
                    rows = []
                    for row in read_json(base / 'selected.json'):
                        file = row['代码'] + '.json'
                        bp, ip = base / 'business' / file, base / 'boards' / file
                        rows.append(enrich(row, read_json(bp) if bp.is_file() else {},
                                           read_json(ip) if ip.is_file() else {}))
                self.rows, self.sectors = analyze(rows)
                self.cache_id = dataset['id']
            return self.rows, self.sectors

    def get_minutes(self, symbol, dataset=None):
        dataset = dataset or self.current_dataset()
        if not SYMBOL.fullmatch(symbol) or not dataset:
            raise KeyError(symbol)
        row = next((row for row in self.catalog(dataset) if row['代码'] == symbol), None)
        if row is None:
            raise KeyError(symbol)
        if dataset.get('preview'):
            row, bars = dataset['_queue'].read(row)
        else:
            path = dataset['path'] / 'minute_data' / (symbol + '.json')
            bars = read_json(path) if path.is_file() else []
        return {'id': dataset['id'], 'stock': row, 'date': dataset['date'], 'previous': dataset['previous'],
                'bars': bars}

    def status(self):
        with self.lock:
            return dict(self.state)

    def _progress(self, **fields):
        with self.lock:
            self.state.update(fields)

    def _begin(self):
        with self.lock:
            if self.state['state'] == 'running':
                raise RuntimeError('已有更新任务正在运行')
            self.state = {'state': 'running', 'message': '正在确认交易日', 'done': 0, 'total': 0}

    def start_update(self):
        with self.lock:
            if self.preview and self.preview['_queue'].accepting and not self.state.get('refreshing'):
                queue = self.preview['_queue']
                self._progress(refreshing=True, message='正在刷新股票报价，分钟图继续同步')
                queue.refresh = threading.Thread(target=self._requote, args=(self.preview,),
                                                 name='stock-quotes', daemon=True)
                queue.refresh.start()
                return
            self._begin()
        threading.Thread(target=self._run, args=(True,), name='market-update', daemon=True).start()

    def _requote(self, preview):
        """Refresh prices during minute collection, without spawning another full run."""
        try:
            selected, excluded, stamp = self._snapshot(preview['date'])
            before = {r['代码']: r for r in self.catalog(preview)}
            if before.keys() != {r['代码'] for r in selected}:
                raise RuntimeError('股票池已变化，请在本轮同步完成后更新')
            analysis = analyze([enrich(r, *cached_profile(before[r['代码']])) for r in selected])
            with self.lock:
                if self.preview is not preview:
                    return
                done = preview['_queue'].replace_quotes(selected, excluded, stamp)
                self.preview = {**preview, 'id':'preview-' + uuid.uuid4().hex, '_analysis':analysis,
                                'universe_count':len(selected)+len(excluded), 'excluded_count':len(excluded),
                                'snapshot_file_mtime_beijing':stamp}
                self._progress(preview_id=self.preview['id'], done=done, refreshing=False,
                               message='股票报价已更新，后台同步分钟图')
        except Exception as exc:
            with self.lock:
                if self.preview is preview:
                    self._progress(refreshing=False, message=f'本次报价刷新失败，继续同步上一份快照。{exc}')

    def update_sync(self):
        self._begin()
        return self._run(False)

    def _run(self, background):
        try:
            meta = self._refresh()
            self._progress(state='done', published_id=meta['id'], sync_seconds=meta['sync_seconds'],
                           message=f"已更新 {meta['selected_count']:,} 只股票，分钟图同步用时 {meta['sync_seconds']} 秒"
                                   f"（增量 {meta['minutes_incremental']:,} 只，复用 {meta['minutes_reused']:,} 只），"
                                   f"当日分钟数据缺失 {meta['minutes_missing']} 只")
            return meta
        except Exception as exc:
            self._progress(state='failed', message=f'本次更新未发布。{exc}')
            if not background:
                raise

    def _snapshot(self, date):
        snapshot = self.provider.snapshot()
        taken = self.now()
        if taken.date().isoformat() != date:
            raise RuntimeError('快照采集跨交易日期，请重新更新')
        codes = {r['代码'] for r in snapshot}
        if (len(codes) < self.min_universe or len(codes) != len(snapshot)
                or not all(SYMBOL.fullmatch(c) for c in codes)):
            raise RuntimeError('全市场快照数量、代码或唯一性校验失败')
        selected, excluded = select_universe(snapshot)
        return selected, excluded, taken.isoformat(timespec='seconds')

    def _refresh(self):
        now = self.now()
        date = now.date().isoformat()
        old = self.current_dataset()
        dates = old.get('trading_dates', []) if old and old['date'] == date else []
        if len(dates) < 2 or dates[-1] != date:
            dates = sorted({str(d)[:10] for d in self.provider.trading_dates() if str(d)[:10] <= date})
        if len(dates) < 2 or dates[-1] != date or now.time() < time(9, 30):
            raise RuntimeError(f'当前尚无 {date} 的交易日行情，保留已有快照')
        previous = dates[-2]
        self._progress(message='正在获取 AKShare 全市场行情快照')
        selected, excluded, stamp = self._snapshot(date)
        if not selected or (old and len(selected) < old['selected_count'] * 0.95):
            raise RuntimeError('筛选数量异常，请核实数据源')
        old_rows = {r['代码']: r for r in self.catalog(old)} if old else {}
        runs = self.storage / 'runs'
        runs.mkdir(parents=True, exist_ok=True)
        temp = self.root / 'temp'
        temp.mkdir(exist_ok=True)
        run = uuid.uuid4().hex
        with tempfile.TemporaryDirectory(dir=temp, prefix='refresh-') as work:
            stage = Path(work) / run
            (stage / 'minute_data').mkdir(parents=True)
            meta = {'id': run, 'date': date, 'previous': previous, 'trading_dates': dates[-31:], 'universe_count': len(selected)+len(excluded),
                    'selected_count': len(selected), 'excluded_count': len(excluded),
                    'source': 'AKShare 新浪全A行情快照', 'snapshot_file_mtime_beijing': stamp}
            queue = MinuteQueue(selected, old_rows, stage)
            sync_start = monotonic()
            with self.lock:
                self.preview = {**meta, 'id': 'preview-' + run, 'preview': True, '_queue': queue,
                                '_analysis':queue.analysis, 'path': runs / run}
                self._progress(preview_id=self.preview['id'], message='已获取新快照，正在同步两日分钟图',
                               done=0, total=len(selected))
            try:
                rows, errors, stats = self._collect(queue, selected, old, old_rows, previous, date, stage)
                meta['sync_seconds'] = round(monotonic() - sync_start, 1)
                valid = len(rows) - len(errors['minutes'])
                if valid < len(selected) * 0.90:
                    raise RuntimeError(f'当日有效分钟行情仅 {valid}/{len(selected)}，保留已有快照')
                if queue.new_quotes:
                    selected, excluded, stamp = queue.new_quotes
                    latest = {r['代码']:r for r in selected}
                    rows = [{**r, **latest[r['代码']]} for r in rows]
                    meta.update(snapshot_file_mtime_beijing=stamp, universe_count=len(selected)+len(excluded),
                                excluded_count=len(excluded))
                save_json(stage / 'selected.json', selected)
                save_json(stage / 'excluded.json', excluded)
                meta.update(minutes_missing=len(errors['minutes']), profile_warnings=len(errors['profiles']), **stats)
                save_json(stage / 'catalog.json', rows)
                save_json(stage / 'metadata.json', meta)
                save_json(stage / 'collection_errors.json', errors)
                pointer = Path(work) / 'current.json'
                save_json(pointer, {'id': run})
                with self.lock:
                    queue.close()
                    stage.rename(runs / run)
                    os.replace(pointer, self.storage / 'current.json')
                    self.preview = None
            finally:
                with self.lock:
                    if not queue.closed:
                        queue.close()
                    self.preview = None
                    self.state.pop('preview_id', None)
        return meta

    def _collect(self, queue, selected, old, old_rows, previous, date, stage):
        rows, failures, modes = {}, {'minutes': {}, 'profiles': {}}, {}
        old_stamp = datetime.fromisoformat(old['snapshot_file_mtime_beijing']) if old else None
        same_day = old and old['date'] == date and old['previous'] == previous
        cutoff = (self.now() - timedelta(days=30)).date().isoformat()

        def needs_profile(row):
            before = old_rows.get(row['代码'], {})
            return (not before.get('主营业务') or not before.get('申万行业')
                    or before.get('名称') != row['名称'] or (before.get('业务资料时间') or '')[:10] < cutoff)

        def fetch(row):
            code = row['代码']
            before = old_rows.get(code, {})
            item = enrich(row, *cached_profile(before))
            file = code + '.json'
            dest = stage / 'minute_data' / file
            source = old['path'] / 'minute_data' / file if old else None
            if code in modes:
                # Catch-up may replace a hard link. Never truncate the published file.
                cached = load_history(dest, previous, date)
                dest.unlink(missing_ok=True)
                source = None
            else:
                cached = load_history(source, previous, date)
            now = self.now()
            same_quote = all(row.get(k) is not None and row[k] == before.get(k)
                             for k in ('最新价', '今开', '最高', '最低', '成交量', '成交额'))
            reconcile_close = same_day and old_stamp.time() < time(15, 10) <= now.time()
            if (same_day and not reconcile_close and source and same_quote and not before.get('分钟提示') and cached
                    and cached[0]['day'][:10] == previous and cached[-1]['day'][:10] == date
                    and numeric(cached[-1]['close']) == numeric(row['最新价'])):
                last = cached[-1]['day'][11:]
                closed = old_stamp.time() >= time(15, 10) and last == '15:00:00'
                lunch = time(11, 31) <= old_stamp.time() <= now.time() < time(13) and last == '11:30:00'
                # During trading, require unchanged cumulative volume and actual
                # coverage of the quote minute. Never turn a quote into a candle.
                tick = row.get('时间戳') or ''
                covered = (len(tick) == 8 and last[:5] >= tick[:5] and row['成交量'] > 0 and
                           sum(numeric(b['volume']) for b in cached if b['day'][:10] == date) == row['成交量'])
                if closed or lunch or covered:
                    try:
                        os.link(source, dest)
                    except OSError:
                        shutil.copyfile(source, dest)
                    return item, '', 'reused', cached[-1]['day']
            issue = ''
            try:
                bars, mode = fetch_minutes(self.provider, code, previous, date, cached, now,
                                           force_full=reconcile_close)
                if not bars or bars[-1]['day'][:10] != date:
                    issue = '数据源未返回本交易日分钟行情'
            except Exception as exc:
                bars, issue, mode = [], str(exc) or '分钟数据获取失败', 'failed'
            # On a date roll, retain real previous-session candles when the provider omits them.
            if cached and not any(b['day'][:10] == previous for b in bars):
                bars = [b for b in cached if b['day'][:10] == previous] + bars
            if issue and cached and cached[-1]['day'][:10] == date:
                bars = cached
                item['分钟提示'] = '本次分钟更新失败，显示上次获取的分钟数据'
            if bars:
                save_json(dest, bars)
            return item, issue, mode, bars[-1]['day'] if bars else ''

        def worker():
            while (row := queue.take()) is not None:
                item, minute_error, mode, last_bar = fetch(row)
                code = item['代码']
                with self.lock:
                    rows[code] = item
                    modes[code] = mode
                    if minute_error:
                        failures['minutes'][code] = minute_error
                    else:
                        failures['minutes'].pop(code, None)
                    self._progress(done=queue.finish(item, last_bar))

        workers = min(32, len(selected))
        with ThreadPoolExecutor(max_workers=workers) as pool, ThreadPoolExecutor(max_workers=4) as profiles:
            jobs = {profiles.submit(self.provider.profile, r['代码'], r['名称']): r['代码']
                    for r in selected if needs_profile(r)}
            pending = set(jobs)
            self._progress(profiles_requested=len(jobs))
            while True:
                futures = [pool.submit(worker) for _ in range(workers)]
                for future in futures:
                    future.result()
                while pending and not queue.pending:
                    _, pending = wait(pending, timeout=.25)
                    if pending:
                        self._progress(message=f'分钟图同步完成，正在更新公司资料 {len(jobs)-len(pending)}/{len(jobs)}')
                with self.lock:
                    if not pending and not self.state.get('refreshing') and not queue.pending:
                        queue.accepting = False
                        break
                    refresh = queue.refresh
                if refresh:
                    refresh.join()
        for future, code in jobs.items():
            try:
                rows[code] = enrich(rows[code], *future.result())
            except Exception as exc:
                failures['profiles'][code] = str(exc)
        stats = {'minutes_reused':sum(m=='reused' for m in modes.values()),
                 'minutes_incremental':sum(m=='incremental' for m in modes.values()),
                 'profiles_requested':len(jobs)}
        return [rows[code] for code in sorted(rows)], failures, stats
