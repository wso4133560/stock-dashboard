"""Immutable screening cohorts and forward observations from local A-share closing snapshots."""

import hashlib
import json
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date, datetime, time
from functools import lru_cache
from pathlib import Path
from statistics import fmean, median
from zoneinfo import ZoneInfo

from screener import MIN_SECTOR_SAMPLE, numeric


SHANGHAI = ZoneInfo('Asia/Shanghai')
HORIZONS = (1, 5, 20)
CLOSE = time(15)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))


def _digest(data):
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def _day(value):
    try:
        return date.fromisoformat(value).isoformat() if len(value) == 10 else None
    except (ValueError, TypeError):
        return None


def _stamp(value):
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return stamp.astimezone(SHANGHAI) if stamp.tzinfo else stamp.replace(tzinfo=SHANGHAI)


def _when(day, clock):
    return datetime.combine(date.fromisoformat(day), clock, tzinfo=SHANGHAI)


def _clock(value, day):
    try:
        if len(value) <= 8:
            return time.fromisoformat(value)
        stamp = _stamp(value)
        return stamp.time() if stamp.date().isoformat() == day else None
    except (TypeError, ValueError):
        return None


def _positive(value):
    n = numeric(value)
    return n if n is not None and n > 0 and not isinstance(value, bool) else None


def _load(path):
    with path.open(encoding='utf-8') as stream:
        return json.load(stream)


@lru_cache(maxsize=32)
def _closing_prices(base, day, collected_clock):
    """Published version folders are immutable. Keep quoted former pool members as well."""
    prices = {}
    selected = base / 'selected.json'
    for path in (selected if selected.is_file() else base / 'catalog.json', base / 'excluded.json'):
        if not path.is_file():
            continue
        for row in _load(path):
            clock = _clock(row.get('时间戳'), day)
            price = _positive(row.get('最新价'))
            if clock is not None and CLOSE <= clock <= collected_clock and price and _positive(row.get('成交量')):
                prices[row['代码']] = price
    return prices


def _archive(root):
    edges = defaultdict(set)
    dates = set()
    closings = defaultdict(list)

    def calendar(sequence):
        verified = sorted({d for d in sequence if _day(d)})
        dates.update(verified)
        for previous, current in zip(verified, verified[1:]):
            edges[previous].add(current)

    cache = root / '.server' / 'minute_history' / 'calendar.json'
    if cache.is_file():
        calendar(_load(cache).get('dates', []))
    for parent in (root / 'output', root / '.server' / 'runs'):
        for path in parent.glob('*/metadata.json'):
            meta = _load(path)
            day, previous = _day(meta.get('date')), _day(meta.get('previous'))
            if not day:
                continue
            dates.add(day)
            if previous and previous < day:
                dates.add(previous)
                edges[previous].add(day)
            calendar(meta.get('trading_dates', []))
            try:
                taken = _stamp(meta.get('snapshot_file_mtime_beijing'))
            except (ValueError, TypeError):
                continue
            if taken.date().isoformat() == day and taken.time() >= CLOSE:
                closings[day].append((taken, meta.get('id') or 'legacy-' + path.parent.name, path.parent))
    return edges, dates, closings


def _frozen_row(row, day, cutoff, snapshot_entry=False):
    name = (row.get('申万行业') or '').strip()
    price = _positive(row.get('快照价' if snapshot_entry else '最新价'))
    quote_time = row.get('快照时间戳') if snapshot_entry else (cutoff or row.get('时间戳'))
    clock = _clock(quote_time, day) if price else None
    volume = row.get('快照成交量' if snapshot_entry else '成交量')
    return {'symbol': row['代码'], 'name': row.get('名称') or row['代码'],
            'industry': '' if name in ('--', '-', '暂无') else name,
            'entry_price': price, 'entry_traded': bool(_positive(volume)),
            'quote_clock': clock.isoformat() if clock else None,
            'signal_values': {field:numeric(row.get(field)) for field in (
                '成交额', '成交量', '涨跌幅', '行业超额', '行业涨跌幅中位数', '行业样本数',
                '同刻成交额倍数', '基准日数', '前五日同刻均额') if field in row}}


def _pct(start, end):
    return (end / start - 1) * 100


def _drawdown(entry, prices):
    peak = entry
    worst = 0.0
    for price in prices:
        if price is None:
            return None
        peak = max(peak, price)
        worst = min(worst, _pct(peak, price))
    return worst


class SignalReview:
    def __init__(self, root, now=None):
        self.root = Path(root)
        self.path = self.root / '.server' / 'screen-runs.sqlite3'
        self.now = now or (lambda: datetime.now(SHANGHAI))

    @contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS cohorts (id TEXT PRIMARY KEY, payload BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, cohort TEXT NOT NULL, header TEXT NOT NULL, members BLOB NOT NULL,
                    recorded_at TEXT NOT NULL
                );
            ''')
            yield db

    def capture(self, dataset, filters, all_rows, matched_rows, recorded_at=None, unknown_count=None, sample_key=''):
        """Caller supplies the same complete, version-checked projection that served the filter."""
        if not dataset or not filters:
            raise ValueError('留档需要行情版本和已生效的筛选条件')
        version, day = dataset['id'], dataset['date']
        snapshot_at = _stamp(dataset['snapshot_file_mtime_beijing'])
        cutoff = filters.get('cutoff')
        cutoff_at = _when(day, time.fromisoformat(cutoff)) if cutoff else snapshot_at
        # The mixed screen only becomes observable when its snapshot is available.
        mixed = bool(cutoff and ('min_snapshot_price' in filters or 'max_snapshot_price' in filters))
        entry_at = snapshot_at if mixed else cutoff_at
        recorded = _stamp(recorded_at or self.now())
        if snapshot_at.date().isoformat() != day or cutoff_at > snapshot_at or recorded < entry_at:
            raise ValueError('筛选时点与快照或记录时间不符')
        key = _digest(_json([version, sample_key, filters]))
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT header FROM runs WHERE id=?', (key,)).fetchone()
            if existing:
                return json.loads(existing[0])
            pool = sorted((_frozen_row(r, day, cutoff, mixed) for r in all_rows), key=lambda r:r['symbol'])
            members = sorted(r['代码'] for r in matched_rows)
            pool_codes = {r['symbol'] for r in pool}
            if (len(pool_codes) != len(pool) or len(set(members)) != len(members)
                    or not set(members).issubset(pool_codes)):
                raise ValueError('候选名单和基准股票池不一致')
            if unknown_count is not None and not 0 <= unknown_count <= len(pool) - len(members):
                raise ValueError('无法判断的股票数超出股票池范围')
            header = {'id':key, 'version':version, 'sample_key':sample_key, 'date':day,
                      'snapshot_at':snapshot_at.isoformat(timespec='seconds'),
                      'recorded_at':recorded.isoformat(timespec='seconds'),
                      'entry_at':entry_at.isoformat(timespec='seconds'), 'filters':filters,
                      'entry_basis':'minute' if cutoff and not mixed else 'snapshot',
                      'count':len(members), 'pool_count':len(pool), 'unknown_count':unknown_count}
            body = _json(pool)
            cohort = _digest(body)
            db.execute('INSERT OR IGNORE INTO cohorts VALUES (?,?)', (cohort, zlib.compress(body.encode())))
            db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (key, cohort, _json(header),
                       zlib.compress(_json(members).encode()), header['recorded_at']))
            return header

    def list_runs(self):
        if not self.path.is_file():
            return {'items': []}
        with self._db() as db:
            return {'items':[json.loads(header) for header, in db.execute(
                'SELECT header FROM runs ORDER BY recorded_at DESC, rowid DESC')]}

    def detail(self, run_id):
        if not self.path.is_file():
            raise KeyError(run_id)
        with self._db() as db:
            result = db.execute('''SELECT r.header, c.payload, r.members FROM runs r
                                   JOIN cohorts c ON c.id=r.cohort WHERE r.id=?''', (run_id,)).fetchone()
        if result is None:
            raise KeyError(run_id)
        header = json.loads(result[0])
        pool = json.loads(zlib.decompress(result[1]))
        members = set(json.loads(zlib.decompress(result[2])))
        items = [{**r, 'horizons':{}} for r in pool if r['symbol'] in members]
        now = _stamp(self.now())
        edges, dates, closings = _archive(self.root)
        day = header['date']
        path = []
        current = day
        while len(path) < max(HORIZONS) and len(edges[current]) == 1:
            current, = edges[current]
            path.append(current)
        calendar_gap = any(d > current and _when(d, time.min) <= now for d in dates)
        recorded = _stamp(header['recorded_at'])
        late = bool(path and recorded >= _when(path[0], time(9, 30)))
        # Only mature horizons need local price files. Use the earliest valid post-close
        # observation per symbol, allowing later same-day versions to fill omissions.
        mature_days = [h for h in HORIZONS if len(path) >= h and _when(path[h-1], CLOSE) <= now]
        include_day_zero = _stamp(header['entry_at']).time() < CLOSE
        prices, sources = {}, {}
        relevant = ([day] if include_day_zero else []) + path[:max(mature_days, default=0)]
        for d in relevant if mature_days and items and not late else []:
            prices[d], sources[d] = {}, []
            for captured, version, base in sorted(closings[d]):
                if captured <= now:
                    sources[d].append(version)
                    for symbol, value in _closing_prices(base, d, captured.time()).items():
                        prices[d].setdefault(symbol, value)
        summaries = {}
        for horizon in HORIZONS:
            target = path[horizon-1] if len(path) >= horizon else None
            if late:
                status = 'retrospective'
            elif target is None and calendar_gap:
                status = 'calendar_unknown'
            elif target is None or horizon not in mature_days:
                status = 'pending'
            else:
                status = 'mature'
            interval = ([day] if include_day_zero else []) + path[:horizon]
            summaries[str(horizon)] = _horizon(items, pool, prices, interval, horizon, target, status)
        return {**header, 'as_of':now.isoformat(timespec='seconds'), 'horizons':summaries,
                'close_sources':sources, 'items':items}


def _horizon(items, pool, prices, interval, horizon, target, phase):
    groups, base_counts = defaultdict(list), defaultdict(int)
    finals = prices.get(target, {})
    if phase == 'mature' and items:
        for peer in pool:
            name = peer['industry']
            if name:
                base_counts[name] += 1
                last = finals.get(peer['symbol'])
                if peer['entry_price'] and peer['entry_traded'] and last:
                    groups[name].append(_pct(peer['entry_price'], last))
    medians = {name: median(values) for name, values in groups.items() if len(values) >= MIN_SECTOR_SAMPLE}
    returns, excesses, drawdowns = [], [], []
    missing = defaultdict(int)
    for item in items:
        metrics = {'status':phase}
        item['horizons'][str(horizon)] = metrics
        if phase != 'mature':
            continue
        start, symbol, name = item['entry_price'], item['symbol'], item['industry']
        end = finals.get(symbol)
        valid_start = start and item['entry_traded']
        ret = _pct(start, end) if valid_start and end else None
        bench = medians.get(name)
        excess = ret - bench if ret is not None and bench is not None else None
        dd = _drawdown(start, (prices[d].get(symbol) for d in interval)) if valid_start and end else None
        reason = ('entry' if not valid_start else 'close' if end is None else
                  'industry' if not name else 'peers' if bench is None else '')
        metrics.update(status='missing' if reason else 'ready', reason=reason, close_price=end, return_pct=ret,
                       benchmark_pct=bench, peer_count=base_counts[name], peer_valid=len(groups[name]),
                       excess_pp=excess, max_drawdown_pct=dd)
        if reason:
            missing[reason] += 1
        if ret is not None:
            returns.append(ret)
        if excess is not None:
            excesses.append(excess)
        if dd is not None:
            drawdowns.append(dd)
    return {'days':horizon, 'target_date':target, 'phase':phase, 'count':len(items),
            'pending_count':len(items) if phase == 'pending' else 0,
            'calendar_unknown_count':len(items) if phase == 'calendar_unknown' else 0,
            'retrospective_count':len(items) if phase == 'retrospective' else 0,
            'missing_count':sum(missing.values()), 'missing_reasons':dict(missing),
            'return_count':len(returns), 'excess_count':len(excesses), 'drawdown_count':len(drawdowns),
            'mean_return_pct':fmean(returns) if returns else None,
            'mean_excess_pp':fmean(excesses) if excesses else None,
            'outperform_rate':100 * sum(x > 0 for x in excesses) / len(excesses) if excesses else None,
            'worst_drawdown_pct':min(drawdowns, default=None)}
