"""Versioned same-clock stock and industry metrics for the ordinary-share universe."""
import json
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from minute_context import MinuteContext, SYMBOL, running_totals
from screener import CUTOFFS, analyze, numeric


CLOCKS = {value + ':00' for value in CUTOFFS}
BATCH = 32
SHANGHAI = ZoneInfo('Asia/Shanghai')


class VolumeScreen:
    def __init__(self, root, context=None):
        self.path = Path(root) / '.server' / 'volume-screen.sqlite3'
        self.context = context or MinuteContext(root)
        self.projections = OrderedDict()
        self.cache_lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript("""
                CREATE TABLE IF NOT EXISTS builds (
                    id TEXT PRIMARY KEY, total INTEGER, local_ready INTEGER DEFAULT 0,
                    revision INTEGER DEFAULT 0, state TEXT DEFAULT 'idle', owner TEXT,
                    heartbeat REAL DEFAULT 0, online INTEGER DEFAULT 0, done INTEGER DEFAULT 0,
                    target INTEGER DEFAULT 0, refs TEXT DEFAULT '[]', message TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS quotes (
                    id TEXT, cutoff TEXT, symbol TEXT, price REAL, amount REAL, volume REAL,
                    covered INTEGER, mean REAL, PRIMARY KEY(id, cutoff, symbol)
                );
            """)

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    @staticmethod
    def _status(db, dataset, cutoff):
        if cutoff not in CUTOFFS:
            raise ValueError('筛选时点无效')
        key = (dataset or {}).get('id', '')
        row = db.execute('SELECT * FROM builds WHERE id=?', (key,)).fetchone()
        details = {'id':key, 'cutoff':cutoff, 'revision':0, 'total':(dataset or {}).get('selected_count', 0),
                   'local_ready':False, 'state':'idle', 'done':0, 'target':0, 'ready':0,
                   'price_ready':0, 'reference_dates':[], 'message':''}
        if not row:
            return details
        details.update({k:row[k] for k in ('revision','total','state','done','target','message')})
        details.update(local_ready=bool(row['local_ready']), reference_dates=json.loads(row['refs']))
        if row['owner'] and row['heartbeat'] < time.time() - 120:
            details.update(state='interrupted', message='上次补取中断，可继续补全')
        if details['local_ready']:
            counts = db.execute("""SELECT count(price), count(CASE WHEN covered=5 AND mean>0
                                  AND amount IS NOT NULL THEN 1 END) FROM quotes WHERE id=? AND cutoff=?""",
                                (key,cutoff)).fetchone()
            details.update(price_ready=counts[0], ready=counts[1])
        return details

    def status(self, dataset, cutoff='10:30'):
        with self.connection() as db:
            db.execute('BEGIN')
            return self._status(db, dataset, cutoff)

    def start(self, dataset, rows, *, online=False):
        """Claim a recoverable job. A second dashboard process can observe or queue it."""
        if not dataset:
            return self.status(dataset)
        key = dataset['id']
        owner = uuid.uuid4().hex
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO builds(id,total) VALUES (?,?)', (key,len(rows)))
            build = db.execute('SELECT * FROM builds WHERE id=?', (key,)).fetchone()
            if build['owner'] and build['heartbeat'] > time.time() - 120:
                if online:
                    db.execute('UPDATE builds SET online=1 WHERE id=?', (key,))
                return self._status(db,dataset,'10:30')
            if build['local_ready'] and not online:
                return self._status(db,dataset,'10:30')
            mode = 'history' if build['local_ready'] else 'local'
            db.execute("""UPDATE builds SET owner=?, heartbeat=?, state=?, online=?, done=0,
                         target=?,message='' WHERE id=?""",
                       (owner,time.time(),mode,int(online),len(rows),key))
        threading.Thread(target=self._build, args=(dataset,rows,owner), daemon=True,
                         name='volume-screen').start()
        return self.status(dataset)

    def _calculate(self, symbol, dataset, refs, snapshots, permitted, online):
        today, prices, baseline = self.context.screen_points(symbol,dataset,refs,snapshots,permitted,online)
        sums = {clock:(amount,volume) for clock,amount,volume in running_totals(today) if clock in permitted}
        result = []
        for cutoff in CUTOFFS:
            clock = cutoff + ':00'
            price = prices.get(clock) if clock in permitted else None
            amount, volume = sums.get(clock, (None,None))
            values = [baseline[d][clock] for d in refs if baseline[d].get(clock) is not None]
            mean = sum(values) / 5 if len(values) == 5 else None
            result.append((dataset['id'],cutoff,symbol,price if price and price > 0 else None,
                           amount,volume,len(values),mean))
        return result

    def _build(self, dataset, rows, owner):
        key = dataset['id']
        try:
            with self.connection() as db:
                initial = db.execute('SELECT * FROM builds WHERE id=? AND owner=?',(key,owner)).fetchone()
            if not initial:
                return
            refs, snapshots = self.context.screen_references(dataset,online=bool(initial['online']))
            permitted = CLOCKS
            raw_stamp = dataset.get('snapshot_file_mtime_beijing')
            if raw_stamp:
                stamp = datetime.fromisoformat(raw_stamp)
                if stamp.tzinfo is not None:
                    stamp = stamp.astimezone(SHANGHAI)
                if stamp.date().isoformat() == dataset['date']:
                    permitted = {clock for clock in CLOCKS if clock <= stamp.strftime('%H:%M:%S')}
            jobs = [row['代码'] for row in rows if SYMBOL.fullmatch(row['代码'])]

            def publish(batch, done, revise):
                with self.connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    claimed = db.execute("""UPDATE builds SET done=?,heartbeat=?,revision=revision+?
                                            WHERE id=? AND owner=?""",
                                         (done,time.time(),int(revise),key,owner)).rowcount
                    if not claimed:
                        raise RuntimeError('该任务已由其他进程接管')
                    db.executemany('INSERT OR REPLACE INTO quotes VALUES (?,?,?,?,?,?,?,?)',batch)

            def run(jobs, online):
                def calculate(symbol):
                    return self._calculate(symbol,dataset,refs,snapshots,permitted,online)
                # Cap in-flight items as well as network concurrency; commits stay short and resumable.
                with ThreadPoolExecutor(max_workers=2 if online else 3) as pool:
                    size = 16 if online else BATCH  # Under the lease even when every source call times out.
                    for offset in range(0,len(jobs),size):
                        group = jobs[offset:offset+size]
                        batch = [item for stock in pool.map(calculate,group) for item in stock]
                        publish(batch,offset+len(group),online)

            local = not initial['local_ready'] or json.loads(initial['refs']) != refs
            if local:
                with self.connection() as db:
                    db.execute("""UPDATE builds SET local_ready=0,state='local',target=?,done=0
                                  WHERE id=? AND owner=?""",(len(jobs),key,owner))
                run(jobs,False)
                # A user may request online history while the first offline scan is in progress.
                if len(refs) < 5 and not initial['online']:
                    with self.connection() as db:
                        queued = db.execute('SELECT online FROM builds WHERE id=? AND owner=?',(key,owner)).fetchone()
                    if queued and queued[0]:
                        new_refs, snapshots = self.context.screen_references(dataset,online=True)
                        if new_refs != refs:
                            refs = new_refs
                            run(jobs,False)
            with self.connection() as db:
                db.execute('BEGIN IMMEDIATE')
                build = db.execute('SELECT * FROM builds WHERE id=? AND owner=?',(key,owner)).fetchone()
                if not build:
                    return
                db.execute('UPDATE builds SET refs=?,local_ready=1,revision=revision+? WHERE id=?',
                           (json.dumps(refs),int(local),key))
                if not build['online']:
                    db.execute("UPDATE builds SET state='ready',owner=NULL WHERE id=?", (key,))
                    return
                # Only symbols with a valid numerator at a requested clock can gain a usable ratio.
                pending = [r[0] for r in db.execute("""SELECT DISTINCT symbol FROM quotes
                    WHERE id=? AND amount IS NOT NULL AND covered<5 ORDER BY symbol""", (key,))]
                db.execute("UPDATE builds SET state='history',done=0,target=?,heartbeat=? WHERE id=?",
                           (len(pending),time.time(),key))
            run(pending,True)
            with self.connection() as db:
                message = '部分交易日历未确认，可稍后重试' if len(refs) < 5 else ''
                db.execute("UPDATE builds SET state='ready',owner=NULL,online=0,message=? WHERE id=? AND owner=?",
                           (message,key,owner))
        except Exception as exc:
            with self.connection() as db:
                db.execute("UPDATE builds SET state='failed',owner=NULL,message=? WHERE id=? AND owner=?",
                           ('时点索引读取失败：' + str(exc),key,owner))

    def project(self, dataset, rows, cutoff):
        """Project the complete immutable catalog, preserving one revision across all industries."""
        with self.connection() as db:
            db.execute('BEGIN')
            status = self._status(db,dataset,cutoff)
            if not status['local_ready']:
                return [], [], status
            cache_key = (dataset['id'],status['revision'],cutoff)
            with self.cache_lock:
                cached = self.projections.get(cache_key)
                if cached is not None:
                    return cached[0], cached[1], status
            metrics = {r['symbol']: r for r in db.execute(
                'SELECT * FROM quotes WHERE id=? AND cutoff=?',(dataset['id'],cutoff))}
        view = []
        for row in rows:
            sample = metrics.get(row['代码'], {})
            latest = numeric(sample['price']) if sample else None
            previous = numeric(row.get('昨收'))
            change = (Decimal(str(latest)) - Decimal(str(previous))
                      if latest is not None and previous and previous > 0 else None)
            amount = sample['amount'] if sample else None
            mean = sample['mean'] if sample else None
            ratio = amount / mean if amount is not None and mean and mean > 0 else None
            view.append({**row, '筛选时点':cutoff, '时间戳':cutoff+':00' if latest is not None else None,
                         '快照价':row.get('最新价'), '快照时间戳':row.get('时间戳'), '快照成交量':row.get('成交量'),
                         '最新价':latest,'涨跌额':float(change) if change is not None else None,
                         '涨跌幅':float(100 * change / Decimal(str(previous))) if change is not None else None,
                         '成交额':amount, '成交量':sample['volume'] if sample else None,
                         '买入':None, '卖出':None, '今开':None, '最高':None, '最低':None,
                         '同刻成交额倍数':ratio, '前五日同刻均额':mean, '基准日数':sample['covered'] if sample else 0})
        view, sectors = analyze(view)
        with self.cache_lock:
            self.projections[cache_key] = (view,sectors)
            if len(self.projections) > 4:
                self.projections.popitem(last=False)
        return view, sectors, status
