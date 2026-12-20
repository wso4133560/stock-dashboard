"""Publish a separate, manually refreshed snapshot for the ETF tab."""
import json
import os
import re
import tempfile
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from dashboard_core import SHANGHAI, read_json


class EtfCatalog:
    def __init__(self, root, fetcher=None):
        self.root = Path(root)
        self.path = self.root / '.server' / 'etfs.json'
        self.fetcher = fetcher
        self.latest = self.pending = None
        self.valuation_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='etf-reference')
        self.valuation_jobs = []
        self.supplementing = False
        self.lock = threading.RLock()
        self.state = {'state':'idle', 'message':''}

    def status(self):
        with self.lock:
            return dict(self.state)

    def read(self):
        with self.lock:
            snapshot = read_json(self.path) if self.path.is_file() else {'items':[], 'meta':{}}
            return {**snapshot, 'status':dict(self.state)}

    def _begin(self):
        with self.lock:
            if self.state['state'] == 'running':
                raise RuntimeError('ETF 名单正在更新')
            self.state = {'state':'running','message':'正在获取沪深 ETF 报价'}

    def start_update(self):
        self._begin()
        threading.Thread(target=self._collect, args=(True,), name='etf-update', daemon=True).start()

    def refresh(self):
        self._begin()
        return self._collect(False)

    def _collect(self, background):
        try:
            if self.fetcher is not None:
                result = self.fetcher()
            else:
                from etf_data import fetch_etfs
                result = fetch_etfs(self.read(), start_valuations=self._start_valuations)
            rows = result['items']
            symbols = [row['symbol'] for row in rows]
            counts = Counter(s[:2] for s in symbols)
            if (set(counts) != {'sh','sz'} or len(set(symbols)) != len(rows)
                    or not all(re.fullmatch(r'(?:sh|sz)[0-9]{6}', s) for s in symbols)
                    or any(not r['name'] or not r['exchange'] for r in rows)):
                raise ValueError('沪深 ETF 名单不完整、代码无效或重复')
            meta = {k:v for k,v in result.items() if k != 'items'}
            meta.update(fetched_at=datetime.now(SHANGHAI).isoformat(timespec='seconds'),
                        total=len(rows), exchanges=dict(counts), quoted_count=sum(r.get('price') is not None for r in rows))
            snapshot = {'meta':meta, 'items':rows}
            with self.lock:
                self._write(snapshot)
                self.latest = snapshot
                self.state = {'state':'done','message':f'已更新 {len(rows):,} 只沪深场内 ETF'}
                if self.fetcher is None and result.get('roster_date'):
                    self.pending = snapshot, self.valuation_jobs
                    self.state.update(supplementing=True, message='报价已更新，后台核对参考净值')
                    if not self.supplementing:
                        self.supplementing = True
                        threading.Thread(target=self._supplement, name='etf-iopv', daemon=True).start()
            return snapshot
        except Exception as exc:
            with self.lock:
                self.state = {'state':'failed','message':f'本次 ETF 更新未发布。{exc}'}
            if not background:
                raise

    def _write(self, snapshot):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        work = self.root / 'temp'
        work.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work, prefix='etf-') as folder:
            pending = Path(folder) / 'etfs.json'
            pending.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(',',':')),
                               encoding='utf-8')
            os.replace(pending, self.path)

    def _start_valuations(self, symbols):
        # Start both feeds together to maximize timestamp matches. Cancel only
        # unstarted work from an older click, keeping the total concurrency bounded.
        from etf_data import _iopv_batch
        for job in self.valuation_jobs:
            job.cancel()
        self.valuation_jobs = [self.valuation_pool.submit(_iopv_batch, symbols[i:i+120])
                               for i in range(0, len(symbols), 120)]

    def _supplement(self):
        from etf_data import supplement_valuations
        # At most one valuation pass and one pending snapshot, even after repeated clicks.
        while True:
            with self.lock:
                if self.pending is None:
                    self.supplementing = False
                    return
                (snapshot, jobs), self.pending = self.pending, None
            note = ''
            try:
                enriched = supplement_valuations(snapshot, jobs)
                if not enriched:
                    note = '，暂无匹配参考净值'
                with self.lock:
                    if enriched and self.latest is snapshot:
                        self._write(enriched)
            except Exception:
                note = '，参考净值暂不可用'
            with self.lock:
                if self.latest is snapshot and self.state.get('supplementing'):
                    self.state = {'state':'done', 'message':f"已更新 {len(snapshot['items']):,} 只沪深场内 ETF" + note}
