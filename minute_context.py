"""Session VWAP and five-session same-minute turnover for the A-share dashboard."""
import json
import math
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path


SYMBOL = re.compile(r'(?:sh|sz|bj)[0-9]{6}')
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
SINA = 'AKShare 新浪不复权 1 分钟'
# Sina's A-share candles end at the labelled minute. Lunch and the 14:57–15:00
# closing auction do not require continuous-trading bars. Retain optional bars if supplied.
CLOCKS = tuple(f'{m // 60:02}:{m % 60:02}:00' for m in (*range(570, 691), *range(780, 901)))
OPTIONAL = {'09:30:00', '13:00:00', '14:58:00', '14:59:00'}
CLOCK_SET = set(CLOCKS)
UPSTREAM = ThreadPoolExecutor(max_workers=3, thread_name_prefix='minute-source')
SLOTS = threading.BoundedSemaphore(3)


def _trade_dates():
    import akshare as ak
    return [str(day) for day in ak.stock_zh_index_daily(symbol='sh000001')['date']]


def _history(symbol):
    import akshare as ak
    frame = ak.stock_zh_a_minute(symbol=symbol, period='1', adjust='')
    return frame.to_dict('records') if frame is not None else []


class SourceBusy(Exception):
    pass


def _request(fetch, *args):
    # AKShare sets its own HTTP timeouts. Bound the dashboard wait as well, without
    # changing global AKShare settings shared with the manual market updater.
    if not SLOTS.acquire(blocking=False):
        raise SourceBusy('行情源忙')
    try:
        future = UPSTREAM.submit(fetch, *args)
    except BaseException:
        SLOTS.release()
        raise
    future.add_done_callback(lambda _: SLOTS.release())
    return future.result(timeout=9)


def _date(value):
    if isinstance(value, str) and DATE.fullmatch(value):
        try:
            date.fromisoformat(value)
            return True
        except ValueError:
            pass
    return False


def _number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and n >= 0 and not isinstance(value, bool) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _points(bars, cutoff):
    days = {}
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        stamp = bar.get('day')
        if not isinstance(stamp, str) or len(stamp) != 19 or stamp[10] != ' ':
            continue
        day, clock = stamp[:10], stamp[11:]
        if day > cutoff or not _date(day) or clock not in CLOCK_SET:
            continue
        amount, volume = _number(bar.get('amount')), _number(bar.get('volume'))
        if volume is not None and amount is not None:
            if (volume == 0) != (amount == 0):
                amount = volume = None
            elif volume > 0:
                low, high = _number(bar.get('low')), _number(bar.get('high'))
                unit_price = amount / volume
                # Accept small differences caused by Sina's monetary precision.
                if ((low and unit_price < low * 0.999 - 0.01)
                        or (high and unit_price > high * 1.001 + 0.01)):
                    amount = volume = None
        days.setdefault(day, {})[clock] = [amount, volume]
    return days


def running_totals(points):
    """Yield the cumulative yuan and shares observed through each minute."""
    amount, volume = 0.0, 0.0
    for clock in CLOCKS:
        row = points.get(clock)
        if row is None:
            if clock not in OPTIONAL:
                amount = volume = None
            continue
        amount = amount + row[0] if amount is not None and row[0] is not None else None
        volume = volume + row[1] if volume is not None and row[1] is not None else None
        yield clock, amount, volume


def _accumulate(points):
    return {clock: (amount, amount / volume if amount is not None and volume else None)
            for clock, amount, volume in running_totals(points)}


def _read(path, fallback):
    try:
        with path.open(encoding='utf-8') as file:
            return json.load(file)
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        return fallback


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, encoding='utf-8', delete=False) as file:
        tmp = Path(file.name)
        try:
            json.dump(data, file, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
        except BaseException:
            file.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _previous_five(day, links):
    result = []
    while len(result) < 5 and day in links and links[day] < day:
        day = links[day]
        result.append(day)
    return result[::-1]


def _merge(cache, points, origin, rank):
    """Keep per-minute provenance; among equally usable observations prefer a newer snapshot."""
    cache['sources'][origin] = rank
    changed = False
    for day, rows in points.items():
        stored = cache['days'].setdefault(day, {})
        for clock, pair in rows.items():
            previous = stored.get(clock)
            if previous is not None:
                quality = (pair[0] is not None, pair[1] is not None, rank)
                old = (previous[0] is not None, previous[1] is not None, cache['sources'][previous[2]])
                if quality < old:
                    continue
            candidate = [*pair, origin]
            if previous != candidate:
                stored[clock] = candidate
                changed = True
    return changed


def _summarize(days, visible, refs, cache, issue=''):
    series, summaries = {}, {}
    sums = {day: _accumulate(cache['days'].get(day, {}))
            for dates in refs.values() for day in dates}
    for day in days:
        rows = _accumulate(visible.get(day, {}))
        dates = refs.get(day, [])
        covered = []
        partial = 0
        invalid, missing_vwap, zero = False, False, False
        for clock, (amount, vwap) in rows.items():
            covered = [ref for ref in dates if sums[ref].get(clock, (None,))[0] is not None]
            mean = sum(sums[ref][clock][0] for ref in covered) / 5 if len(covered) == 5 else None
            series[day + ' ' + clock] = {
                'vwap': vwap, 'cumulative_amount': amount, 'reference_count': len(covered),
                'reference_mean_amount': mean, 'amount_ratio': amount / mean if amount is not None and mean else None,
            }
            partial += len(covered) < 5
            invalid |= amount is None
            missing_vwap |= vwap is None
            zero |= mean == 0
        reasons = []
        if not rows:
            reasons.append('本快照缺少该日分钟行情')
        else:
            if len(dates) < 5:
                reasons.append(f'已确认前 {len(dates)}/5 个连续交易日')
            if partial:
                reasons.append(f'{partial} 个时刻缺少五日同刻累计额，{max(rows)[:5]} 覆盖 {len(covered)}/5 日')
                if issue:
                    reasons.append(issue)
            if invalid:
                reasons.append('当日累计额所需的分钟成交额缺失或异常')
            if zero:
                reasons.append('部分时刻的前五日平均累计成交额为零')
        summaries[day] = {'reference_dates': dates, 'covered_dates': covered,
                          'reason': '；'.join(reasons),
                          'vwap_reason': ('本快照缺少该日分钟行情' if not rows else
                                          '部分时刻的累计量额不完整或累计成交量为零' if missing_vwap else ''),
                          'reference_sources': {ref: sorted({r[2] for r in cache['days'].get(ref, {}).values()})
                                                for ref in dates}}
    return series, summaries


class MinuteContext:
    def __init__(self, root, history_fetch=None, calendar_fetch=None):
        self.root = Path(root).resolve()
        self.dir = self.root / '.server' / 'minute_history'
        self.history_fetch = history_fetch or _history
        self.calendar_fetch = calendar_fetch or _trade_dates
        self.calendar_lock = threading.Lock()
        self.symbol_locks = [threading.Lock() for _ in range(127)]
        self.snapshot_lock = threading.Lock()
        self.snapshot_id, self.snapshots = None, []

    def _snapshots(self, dataset):
        with self.snapshot_lock:
            if self.snapshot_id == dataset['id']:
                return self.snapshots
            entries = []
            for parent in (self.root / 'output', self.root / '.server' / 'runs'):
                for meta in parent.glob('*/metadata.json'):
                    path = meta.parent
                    if path == Path(dataset['path']):
                        continue
                    item = _read(meta, {})
                    if _date(item.get('date')) and item['date'] <= dataset['date']:
                        entries.append({**item, 'path': path, 'id': item.get('id', 'legacy-' + path.name)})
            self.snapshot_id, self.snapshots = dataset['id'], [*entries, dataset]
            return self.snapshots

    def _references(self, targets, snapshots, online=True):
        def references(calendar):
            links = dict(zip(calendar[1:], calendar))
            for snapshot in snapshots:
                dates = sorted({d for d in (snapshot.get('trading_dates') or ()) if _date(d)})
                links.update(zip(dates[1:], dates))
                d, prev = snapshot['date'], snapshot.get('previous')
                if _date(prev) and prev < d:
                    links[d] = prev
            return {day: _previous_five(day, links) for day in targets}

        path = self.dir / 'calendar.json'
        with self.calendar_lock:
            record = _read(path, {})
            refs = references(record.get('dates', []))
            if all(len(ref) == 5 for ref in refs.values()):
                return refs, ''
            now = time.time()
            if online and record.get('retry_after', 0) <= now:
                try:
                    dates = sorted({d for d in _request(self.calendar_fetch) if _date(d)})
                    if len(dates) >= 2:
                        # This feed supplies the index's entire trading history.
                        record['dates'] = dates
                        refs = references(dates)
                    record['retry_after'] = now + 300
                except Exception as exc:
                    record['retry_after'] = now + (8 if isinstance(exc, SourceBusy) else 90)
                _write(path, record)
            return refs, '' if all(len(v) == 5 for v in refs.values()) else '上证交易日历覆盖不足'

    def screen_references(self, dataset, online=False):
        snapshots = self._snapshots(dataset)
        refs, _ = self._references([dataset['date']], snapshots, online=online)
        return refs[dataset['date']], snapshots

    def _refresh_history(self, symbol, through, cache, missing_dates=()):
        now = time.time()
        attempt = cache.get('attempt', {})
        last = attempt.get('date', '')
        # A recent successful fetch already inspected all history before its target session.
        already_checked = last == through or (
            bool(missing_dates) and max(missing_dates) < last and not attempt.get('error'))
        if already_checked and attempt.get('retry_after', 0) > now:
            return False
        try:
            remote = _points(_request(self.history_fetch, symbol), through)
            remote.pop(through, None)  # The displayed session remains frozen at its snapshot.
            _merge(cache, remote, SINA, '1-sina')
            error, delay = '', 3600 if remote else 300
        except Exception as exc:
            error, delay = ('历史分钟行情源忙，请稍后再试', 8) if isinstance(exc, SourceBusy) else (
                '历史分钟行情暂时无法获取，已保留本地记录', 90)
        cache['attempt'] = {'date': through, 'retry_after': now + delay, 'error': error}
        return True

    def screen_points(self, symbol, dataset, refs, snapshots, cutoffs, online=False):
        """Use the frozen session for today's quote and share prior candles with the chart."""
        name = symbol + '.json'
        current_file = Path(dataset['path']) / 'minute_data' / name
        bars = _read(current_file, [])
        through = dataset['date']
        visible = _points(bars, through)
        today = visible.get(through, {})
        prices = {bar['day'][11:]: _number(bar.get('close')) for bar in bars
                  if isinstance(bar, dict) and str(bar.get('day', ''))[:10] == through}
        path = self.dir / name
        with self.symbol_locks[int(symbol[2:]) % len(self.symbol_locks)]:
            cache = _read(path, {'days': {}, 'sources': {}, 'imported': []})
            # Legacy and refreshed same-day snapshots often hardlink the same candles.
            for snapshot in snapshots:
                if snapshot['id'] == dataset['id']:
                    continue
                if not {snapshot['date'], snapshot.get('previous')} & set(refs):
                    continue
                origin = '快照 ' + snapshot['id']
                if origin in cache['imported']:
                    continue
                other = Path(snapshot['path']) / 'minute_data' / name
                if other.is_file() and (not current_file.exists() or not other.samefile(current_file)):
                    prior = _points(_read(other, []), through)
                    _merge(cache, prior, origin,
                           '2-' + str(snapshot.get('snapshot_file_mtime_beijing') or snapshot['date']))
                cache['imported'].append(origin)
            _merge(cache, visible, '快照 ' + dataset['id'],
                   '2-' + str(dataset.get('snapshot_file_mtime_beijing') or through))

            def amounts():
                return {d: {c: a for c, a, _ in running_totals(cache['days'].get(d, {})) if c in cutoffs}
                        for d in refs}

            baseline = amounts()
            required = {c for c,a,_ in running_totals(today) if c in cutoffs and a is not None}
            missing = {d for d, points in baseline.items() if any(points.get(c) is None for c in required)}
            if online and missing and self._refresh_history(symbol,through,cache,missing):
                baseline = amounts()
                _write(path, cache)
            return today, prices, baseline

    def get(self, symbol, dataset, bars):
        if not SYMBOL.fullmatch(symbol):
            raise KeyError(symbol)
        days = (dataset['previous'], dataset['date'])
        if not all(_date(day) for day in days):
            raise ValueError('交易日期无效')
        visible = {d: rows for d, rows in _points(bars, days[-1]).items() if d in days}
        snapshots = self._snapshots(dataset)
        refs, calendar_issue = self._references(visible, snapshots) if visible else ({}, '')
        path = self.dir / (symbol + '.json')
        with self.symbol_locks[int(symbol[2:]) % len(self.symbol_locks)]:
            cache = _read(path, {'days': {}, 'sources': {}, 'imported': []})
            dirty = False
            for snapshot in snapshots:
                origin = '快照 ' + snapshot['id']
                rank = '2-' + str(snapshot.get('snapshot_file_mtime_beijing') or snapshot['date'])
                if snapshot['id'] == dataset['id']:
                    dirty |= _merge(cache, visible, origin, rank)
                elif origin not in cache['imported']:
                    raw = _read(Path(snapshot['path']) / 'minute_data' / (symbol + '.json'), [])
                    _merge(cache, _points(raw, snapshot['date']), origin, rank)
                    cache['imported'].append(origin)
                    dirty = True
            series, summaries = _summarize(days, visible, refs, cache, calendar_issue)
            # Only contact Sina when some chart timestamp lacks a known reference.
            needs_history = any(point['reference_count'] < len(refs[stamp[:10]])
                                for stamp, point in series.items())
            if needs_history:
                dirty |= self._refresh_history(symbol,days[-1],cache)
                attempt = cache.get('attempt', {})
                issue = '；'.join(filter(None, (calendar_issue, attempt.get('error'))))
                series, summaries = _summarize(days, visible, refs, cache, issue)
            if dirty:
                _write(path, cache)
        return {'id': dataset['id'], 'symbol': symbol, 'series': series, 'dates': summaries,
                'source': SINA + '，本地快照及历史缓存；成交额单位元、成交量单位股'}
