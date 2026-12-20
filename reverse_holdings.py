"""Find the ETF reports that disclose a given mainland stock."""
import logging
import os
import re
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from itertools import islice
from pathlib import Path
from time import monotonic

from report_cache import load_entry, save_entry


SYMBOL = re.compile(r'(sh|sz)([0-9]{6})')


def stock_identity(item):
    """Old reports lack a quote market. Match those only with an exact stock name as well."""
    code = item.get('code')
    if not isinstance(code, str) or not re.fullmatch(r'[0-9]{6}', code):
        return None
    if 'quote_id' in item:
        quote = item['quote_id']
        if quote == '1.' + code:
            return 'sh' + code, None
        if quote == '0.' + code:
            return 'sz' + code, None
        return None
    name = ''.join(str(item.get('name') or '').split())
    if name and code.startswith(('0', '3', '6')):
        return ('sh' if code.startswith('6') else 'sz') + code, name
    return None


def indexed_report(report, checked_at):
    state, report_date = report.get('state'), report.get('report_date')
    items = report.get('items')
    if state not in ('ready', 'empty') or not isinstance(items, list):
        return None
    if state == 'ready' and (not report_date or not items):
        return None
    stamp = datetime.fromisoformat(checked_at)
    if stamp.tzinfo is None:
        return None
    positions = {}
    for item in items:
        key = stock_identity(item)
        if key:
            positions.setdefault(key[0], []).append((key[1], item.get('weight')))
    return {'state': state, 'report_date': report_date, 'checked_at': stamp, 'positions': positions}


def stored_report(path):
    entry = load_entry(path)
    if entry:
        try:
            return indexed_report(entry['value'], entry['checked_at'])
        except (ValueError, TypeError, AttributeError):
            pass
    return None


class ReverseHoldings:
    def __init__(self, root, catalog, holdings, workers=4):
        self.directory = Path(root) / '.server' / 'etf-holdings'
        self.catalog, self.holdings = catalog, holdings
        self.workers = max(1, min(4, workers))
        self.lock = threading.RLock()
        self.catalog_stamp = None
        self.funds = {}
        self.dir_stamp = None
        self.next_local_check = 0.0
        self.file_stamps = {}
        self.reports = {}
        self.scan = {'state': 'idle', 'attempted': 0, 'scheduled': 0, 'failures': 0}
        self.checkpoint = self.directory.parent / 'reverse-holdings-index-v1.json'
        self.checkpoint_due = 0.0
        self.saved_stamps = {}
        self._restore_index()

    def _restore_index(self):
        snapshot = load_entry(self.checkpoint)
        if snapshot is None:
            return
        try:
            reports, stamps = {}, {}
            for fund, (stamp, report) in snapshot['value'].items():
                report['checked_at'] = datetime.fromisoformat(report['checked_at'])
                if (not SYMBOL.fullmatch(fund) or report['checked_at'].tzinfo is None or
                        report['state'] not in ('ready', 'empty') or not isinstance(report['positions'], dict)):
                    return
                reports[fund] = report
                stamps[fund] = stamp
            self.reports, self.file_stamps, self.saved_stamps = reports, stamps, stamps.copy()
        except (TypeError, KeyError, ValueError, AttributeError):
            pass

    def _save_index(self, force):
        # Most of the 1,700+ source files are unchanged on service restarts. One local checkpoint
        # avoids reopening each of those files. Per-fund caches and their timestamps remain authoritative.
        if (len(self.reports) < 64 or self.saved_stamps == self.file_stamps or
                not force and monotonic() < self.checkpoint_due):
            return
        self.checkpoint_due = monotonic() + 45
        records = {fund: [self.file_stamps[fund], {**report, 'checked_at': report['checked_at'].isoformat()}]
                   for fund, report in self.reports.items() if fund in self.file_stamps}
        try:
            save_entry(self.checkpoint, {'checked_at': self.holdings.now().isoformat(), 'value': records})
            self.saved_stamps = self.file_stamps.copy()
        except OSError as exc:
            logging.getLogger(__name__).warning('Could not cache ETF reverse index: %s', exc)

    def _sync_local(self, force=False):
        # Reads only the local artifacts. Existing reports survive restarts and forward ETF lookups
        # become searchable as soon as their atomic cache replacement is seen.
        if not force and monotonic() < self.next_local_check:
            return
        self.next_local_check = monotonic() + 2
        try:
            info = self.catalog.path.stat()
            catalog_stamp = (info.st_mtime_ns, info.st_size, info.st_ino)
        except FileNotFoundError:
            catalog_stamp = None
        if catalog_stamp != self.catalog_stamp:
            self.funds = {r['symbol']: r for r in self.catalog.read()['items']}
            self.catalog_stamp = catalog_stamp
        dir_stamp = self.directory.stat().st_mtime_ns if self.directory.is_dir() else None
        if dir_stamp == self.dir_stamp and not force and (dir_stamp is not None or not self.file_stamps):
            self._save_index(force)
            return
        self.dir_stamp = dir_stamp
        if dir_stamp is None:
            self.file_stamps.clear()
            self.reports.clear()
            return
        stamps = {}
        with os.scandir(self.directory) as entries:
            for file in entries:
                if not file.name.endswith('.json') or not SYMBOL.fullmatch(file.name[:-5]):
                    continue
                fund = file.name[:-5]
                try:
                    stamps[fund] = file.stat().st_mtime_ns
                except FileNotFoundError:
                    continue
                if self.file_stamps.get(fund) == stamps[fund]:
                    continue
                report = stored_report(Path(file.path))
                if report:
                    self.reports[fund] = report
                else:
                    self.reports.pop(fund, None)
        for removed in self.file_stamps.keys() - stamps.keys():
            self.reports.pop(removed, None)
        self.file_stamps = stamps
        self._save_index(force)

    def lookup(self, symbol, stock_name):
        if not SYMBOL.fullmatch(symbol):
            raise KeyError(symbol)
        name = ''.join(stock_name.split())
        with self.lock:
            self._sync_local()
            now = self.holdings.now()
            total = len(self.funds)
            disclosed = empty = fresh = 0
            matches = []
            for fund, row in self.funds.items():
                report = self.reports.get(fund)
                if report is None:
                    continue
                fresh += timedelta(0) <= now - report['checked_at'] < timedelta(days=1)
                if report['state'] == 'empty':
                    empty += 1
                    continue
                disclosed += 1
                weights = [w for legacy_name, w in report['positions'].get(symbol, [])
                           if legacy_name is None or name == legacy_name]
                if weights:
                    matches.append({'symbol': fund, 'name': row['name'],
                                    'weight': weights[0] if len(weights) == 1 else None,
                                    'weights': weights, 'report_date': report['report_date']})
            matches.sort(key=lambda r: (r['weight'] is None, -(r['weight'] or 0), r['symbol']))
            return {'symbol': symbol, 'items': matches, 'scan': dict(self.scan),
                    'coverage': {'total': total, 'checked': disclosed + empty, 'disclosed': disclosed,
                                 'empty': empty, 'pending': total - disclosed - empty, 'fresh': fresh}}

    def start_update(self):
        with self.lock:
            if self.scan['state'] == 'running':
                return dict(self.scan)
            self._sync_local(force=True)
            if not self.funds:
                raise ValueError('请先在 ETF 页面更新沪深 ETF 名录')
            now = self.holdings.now()
            todo = [s for s in self.funds if s not in self.reports or
                    not timedelta(0) <= now - self.reports[s]['checked_at'] < timedelta(days=1)]
            # On resume, fill untouched reports before refreshing older disclosures.
            todo.sort(key=lambda s: (s in self.reports, '股票' not in (self.funds[s].get('category') or ''),
                                     -(self.funds[s].get('amount') or 0), s))
            self.scan = {'state': 'running' if todo else 'done', 'scheduled': len(todo),
                         'attempted': 0, 'failures': 0}
            if todo:
                threading.Thread(target=self._collect, args=(todo,), name='reverse-holdings',
                                 daemon=True).start()
            return dict(self.scan)

    def _record_result(self, fund, future):
        report = None
        failed = True
        try:
            result = future.result()
            if 'checked_at' in result:
                path = self.directory / (fund + '.json')
                stamp = path.stat().st_mtime_ns
                report = stored_report(path)
            failed = (report is None or bool(result.get('stale')) or
                      report['checked_at'] != datetime.fromisoformat(result['checked_at']))
        except Exception:
            logging.getLogger(__name__).exception('ETF disclosure lookup failed for %s', fund)
        with self.lock:
            if report:
                self.reports[fund] = report
                self.file_stamps[fund] = stamp
            self.scan['attempted'] += 1
            self.scan['failures'] += failed

    def _collect(self, todo):
        try:
            with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix='etf-report') as pool:
                # Only submit the active four. Stopping the server need not drain the entire catalog.
                queue = iter(todo)
                active = {pool.submit(self.holdings.get, fund): fund for fund in islice(queue, self.workers)}
                while active:
                    done, _ = wait(active, return_when=FIRST_COMPLETED)
                    for future in done:
                        self._record_result(active.pop(future), future)
                        fund = next(queue, None)
                        if fund is not None:
                            active[pool.submit(self.holdings.get, fund)] = fund
            with self.lock:
                self._sync_local(force=True)
                self.scan['state'] = 'done'
        except Exception:
            logging.getLogger(__name__).exception('ETF disclosure scan interrupted')
            with self.lock:
                self.scan['state'] = 'failed'
