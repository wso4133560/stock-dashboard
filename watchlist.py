"""Local watch entries keep the original quote and screen when snapshots change."""
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from dashboard_core import SYMBOL, numeric
from screener import evaluate, parse_filters


class WatchStore:
    def __init__(self, root):
        self.path = Path(root) / '.server' / 'watchlist.sqlite3'

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('''CREATE TABLE IF NOT EXISTS watch (
                symbol TEXT PRIMARY KEY, name TEXT NOT NULL, added_at TEXT NOT NULL,
                entry_price REAL NOT NULL, snapshot_at TEXT NOT NULL,
                reason TEXT NOT NULL, filters TEXT NOT NULL)''')
            yield db

    def review(self, dataset, rows, at_cutoff=None):
        items = []
        if self.path.exists():
            by_code = {row['代码']:row for row in rows}
            with self.connection() as db:
                for stored in db.execute('SELECT * FROM watch ORDER BY added_at DESC, symbol'):
                    item = dict(stored)
                    filters = json.loads(item['filters'])
                    row = by_code.get(item['symbol'])
                    check = row
                    if row and filters.get('cutoff'):
                        check = at_cutoff(item['symbol'], filters['cutoff']) if at_cutoff else None
                    latest = numeric(row.get('最新价')) if row else None
                    latest = latest if latest and latest > 0 else None
                    items.append({**item, 'filters':filters, 'available':row is not None,
                                  'date':(dataset or {}).get('date'), 'latest_price':latest,
                                  'return_pct':(latest / item['entry_price'] - 1) * 100 if latest else None,
                                  'matches':evaluate(check, filters) if check and filters else None})
        return {'id':(dataset or {}).get('id'), 'items':items}

    def change(self, body, dataset, rows, now):
        action, symbol = body.get('action'), body.get('symbol')
        if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
            raise ValueError('股票代码无效')
        reason = body.get('reason','')
        if not isinstance(reason,str) or len(reason) > 500:
            raise ValueError('观察理由最多 500 字')
        if action == 'add':
            if not dataset or body.get('version') != dataset['id']:
                raise RuntimeError('行情已变更，请刷新后重新加入观察')
            row = next((r for r in rows if r['代码'] == symbol),None)
            if row is None:
                raise ValueError('该股票已离开股票池')
            price = numeric(row.get('最新价'))
            if price is None or price <= 0:
                raise ValueError('当前缺少有效入选价格')
            raw = body.get('filters', {})
            if not isinstance(raw,dict):
                raise ValueError('筛选条件格式无效')
            filters = parse_filters(raw)
            with self.connection() as db:
                db.execute('''INSERT INTO watch VALUES (?,?,?,?,?,?,?)
                              ON CONFLICT(symbol) DO NOTHING''',
                           (symbol, row['名称'], now.isoformat(timespec='seconds'), price,
                            dataset['snapshot_file_mtime_beijing'], reason.strip(),
                            json.dumps(filters, ensure_ascii=False, allow_nan=False)))
        elif action == 'edit':
            with self.connection() as db:
                if db.execute('UPDATE watch SET reason=? WHERE symbol=?',(reason.strip(),symbol)).rowcount == 0:
                    raise KeyError(symbol)
        elif action == 'remove':
            with self.connection() as db:
                db.execute('DELETE FROM watch WHERE symbol=?',(symbol,))
        else:
            raise ValueError('自选操作无效')
