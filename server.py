"""Run the local A-share minute dashboard with python server.py."""
import argparse
import json
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from dashboard_core import StockService, numeric, sort_stocks
from etf_catalog import EtfCatalog
from etf_holdings import EtfHoldings
from futures_catalog import FuturesCatalog
from market_status import MarketStatus, daily_breadth
from minute_context import MinuteContext
from reverse_holdings import ReverseHoldings
from screener import evaluate, matches, parse_filters
from signal_review import SignalReview
from stock_events import StockEvents
from volume_screen import VolumeScreen
from watchlist import WatchStore

DEFAULT_PORT = 40001
ROOT = Path(__file__).resolve().parent
ASSETS = {'/': ('index.html', 'text/html')}
for name in ('dashboard', 'screen-controls', 'watch', 'etfs', 'futures', 'market-status', 'reverse-holdings', 'signal-review'):
    ASSETS[f'/{name}.js'] = (f'{name}.js', 'text/javascript')
    ASSETS[f'/{name}.css'] = (f'{name}.css', 'text/css')


def stock_selection(service, dataset, filters, volume):
    rows, sectors = service.analysis(dataset) if dataset else ([], [])
    status = None
    if dataset and filters.get('cutoff') and volume:
        initial = volume.status(dataset, filters['cutoff'])
        if not initial['local_ready'] and initial['state'] in ('idle','interrupted'):
            volume.start(dataset, rows)
        rows, sectors, status = volume.project(dataset, rows, filters['cutoff'])
    matched = [r for r in rows if matches(r, filters)] if filters else rows
    return rows, sectors, matched, status


def stock_page(service, query, volume=None):
    filters = parse_filters(query)
    # A fixed-time screen needs the complete minute universe from one publication.
    dataset = service.current_dataset() if filters.get('cutoff') else service.display_dataset()
    rows, sectors, matched, status = stock_selection(service, dataset, filters, volume)
    if status and 'volume_revision' in query and str(status['revision']) != str(query['volume_revision']):
        raise RuntimeError('分钟参照已更新，请重新读取筛选结果')
    size = max(1, min(100, int(query.get('page_size', '30'))))
    page = max(1, int(query.get('page', '1')))
    matched = sort_stocks(matched, query.get('sort', 'change'), query.get('order', 'desc'))
    pages = max(1, (len(matched) + size - 1) // size)
    page = min(page, pages)
    changes = [numeric(r.get('涨跌幅')) for r in rows]
    meta = {k: v for k, v in (dataset or {}).items() if k not in ('path','trading_dates') and not k.startswith('_')}
    overview = {}
    if page == 1:
        snapshot_rows = service.catalog(dataset) if status is not None else rows
        overview = {'sectors': sectors, 'daily_breadth': daily_breadth(snapshot_rows, dataset['date']) if dataset else None}
    return {'meta': meta, 'total': len(matched), 'pages': pages, 'page': page, 'page_size': size,
            **overview,
            **({'volume_screen':status} if status else {}),
            **({'focus_matches':any(r['代码'] == query['focus'] for r in matched)} if query.get('focus') else {}),
            'up': sum(v is not None and v > 0 for v in changes),
            'down': sum(v is not None and v < 0 for v in changes), 'flat': changes.count(0),
            'items': matched[(page - 1) * size:page * size]}


def make_server(service, port=DEFAULT_PORT):
    watch = WatchStore(service.root)
    etfs = EtfCatalog(service.root)
    futures = FuturesCatalog(service.root)
    market = MarketStatus(service, etfs, futures)
    holdings = EtfHoldings(service.root)
    reverse = ReverseHoldings(service.root, etfs, holdings)
    context = MinuteContext(service.root)
    volume = VolumeScreen(service.root, context)
    reviews = SignalReview(service.root)
    events = StockEvents(service.root)

    class Handler(BaseHTTPRequestHandler):
        def send_data(self, status, data, content_type='application/json'):
            if content_type == 'application/json':
                data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', content_type + '; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def do_GET(self):
            url = urlsplit(self.path)
            query = {k: values[-1] for k, values in parse_qs(url.query).items()}
            try:
                if url.path in ASSETS:
                    name, mime = ASSETS[url.path]
                    self.send_data(200, (ROOT / 'ui' / name).read_bytes(), mime)
                elif url.path == '/api/stocks':
                    self.send_data(200, stock_page(service, query, volume))
                elif url.path == '/api/status':
                    self.send_data(200, service.status())
                elif url.path == '/api/market/status':
                    self.send_data(200, market.read())
                elif url.path == '/api/volume/status':
                    self.send_data(200, volume.status(service.current_dataset(),query.get('cutoff','10:30')))
                elif url.path == '/api/screen-runs':
                    self.send_data(200,reviews.detail(query['id']) if 'id' in query else reviews.list_runs())
                elif url.path == '/api/futures':
                    self.send_data(200, futures.read())
                elif url.path == '/api/futures/status':
                    self.send_data(200, futures.status())
                elif url.path.startswith('/api/futures/minutes/'):
                    self.send_data(200, futures.minutes(url.path.removeprefix('/api/futures/minutes/'),
                                                        query.get('period', '5')))
                elif url.path == '/api/etfs':
                    self.send_data(200, etfs.read())
                elif url.path == '/api/etfs/status':
                    self.send_data(200, etfs.status())
                elif url.path.startswith('/api/etfs/holdings/'):
                    symbol = url.path.removeprefix('/api/etfs/holdings/')
                    if not any(row['symbol'] == symbol for row in etfs.read()['items']):
                        return self.send_data(404, {'error': 'ETF 名单中没有这个代码'})
                    self.send_data(200, holdings.get(symbol))
                elif url.path.startswith('/api/holding-funds/'):
                    symbol = url.path.removeprefix('/api/holding-funds/')
                    row = next((r for r in service.catalog(service.display_dataset()) if r['代码'] == symbol),None)
                    if row is None:
                        return self.send_data(404, {'error':'股票池中没有这个代码'})
                    self.send_data(200,reverse.lookup(symbol,row['名称']))
                elif url.path == '/api/watchlist':
                    dataset = service.display_dataset()
                    rows = service.catalog(dataset) if dataset else []
                    projected = {}
                    def at_cutoff(symbol, cutoff):
                        if cutoff not in projected:
                            timed, _, _, _ = stock_selection(service,service.current_dataset(),{'cutoff':cutoff},volume)
                            projected[cutoff] = {r['代码']:r for r in timed}
                        return projected[cutoff].get(symbol)
                    self.send_data(200, watch.review(dataset,rows,at_cutoff))
                elif url.path.startswith(('/api/minutes/', '/api/context/', '/api/events/')):
                    version = query.get('version')
                    dataset = service.display_dataset() if not version or version.startswith('preview-') else service.current_dataset()
                    if version and (not dataset or version != dataset['id']):
                        return self.send_data(409, {'error': '快照已更新，请刷新列表'})
                    endpoint, symbol = url.path.removeprefix('/api/').split('/',1)
                    if endpoint == 'events':
                        row = next((r for r in service.catalog(dataset) if r['代码'] == symbol),None)
                        if row is None or not dataset:
                            raise KeyError(symbol)
                        result = events.get(symbol,dataset,row)
                    else:
                        result = service.get_minutes(symbol,dataset)
                        if endpoint == 'context':
                            result = context.get(symbol,dataset,result['bars'])
                    self.send_data(200,result)
                else:
                    self.send_data(404, {'error': '页面不存在'})
            except KeyError:
                self.send_data(404, {'error': '找不到该记录'})
            except RuntimeError as exc:
                self.send_data(409, {'error': str(exc)})
            except ValueError as exc:
                self.send_data(400, {'error': str(exc)})
            except Exception as exc:
                self.log_error('dashboard error: %r', exc)
                self.send_data(500, {'error': '本地数据读取失败'})

        def do_POST(self):
            if self.path not in ('/api/update','/api/watchlist','/api/etfs/update','/api/market/update',
                                 '/api/holding-funds/update','/api/volume/update','/api/screen-runs','/api/futures/update'):
                return self.send_data(404, {'error': '页面不存在'})
            host = self.headers.get('Host', '')
            if (host not in (f'localhost:{self.server.server_port}', f'127.0.0.1:{self.server.server_port}')
                    or self.headers.get('Origin', 'http://' + host) != 'http://' + host
                    or self.headers.get_content_type() != 'application/json'):
                return self.send_data(403, {'error': '请在本机行情页面执行更新'})
            try:
                if self.path == '/api/market/update':
                    return self.send_data(202,market.start())
                if self.path == '/api/holding-funds/update':
                    return self.send_data(202,reverse.start_update())
                if self.path == '/api/volume/update':
                    dataset = service.current_dataset()
                    if not dataset:
                        raise ValueError('请先更新股票行情')
                    return self.send_data(202,volume.start(dataset,service.catalog(dataset),online=True))
                if self.path == '/api/futures/update':
                    futures.start_update()
                    return self.send_data(202, futures.status())
                if self.path == '/api/etfs/update':
                    etfs.start_update()
                    return self.send_data(202,etfs.status())
                if self.path in ('/api/watchlist','/api/screen-runs'):
                    size = int(self.headers.get('Content-Length','0'))
                    if not 0 < size <= 16384:
                        raise ValueError('请求长度无效')
                    body = json.loads(self.rfile.read(size))
                    if not isinstance(body,dict):
                        raise ValueError('请求必须为 JSON 对象')
                    dataset = service.current_dataset()
                    raw_filters = body.get('filters',{})
                    if not isinstance(raw_filters,dict):
                        raise ValueError('筛选条件格式无效')
                    filters = parse_filters(raw_filters)
                    if self.path == '/api/screen-runs':
                        if not dataset or body.get('version') != dataset['id']:
                            raise RuntimeError('行情快照已变更，请刷新筛选结果')
                        if not filters:
                            raise ValueError('请先设置筛选条件')
                        rows, _, matched, status = stock_selection(service, dataset, filters, volume)
                        sample_key = str(status['revision']) if status else ''
                        if status and (not status['local_ready'] or str(body.get('sample_key','')) != sample_key):
                            raise RuntimeError('分钟参照已变更，请刷新筛选结果')
                        unknown = sum(evaluate(row,filters) is None for row in rows)
                        result = reviews.capture(dataset,filters,rows,matched,recorded_at=service.now(),
                                                 unknown_count=unknown,sample_key=sample_key)
                        return self.send_data(200,result)
                    if str(body.get('version', '')).startswith('preview-'):
                        dataset = service.display_dataset()
                    rows = service.catalog(dataset) if dataset else []
                    watch.change(body,dataset,rows,service.now())
                    return self.send_data(200,{'ok':True})
                service.start_update()
            except (ValueError, TypeError, UnicodeError) as exc:
                return self.send_data(400,{'error':str(exc)})
            except KeyError:
                return self.send_data(404,{'error':'观察记录不存在'})
            except RuntimeError as exc:
                return self.send_data(409, {'error': str(exc)})
            except Exception as exc:
                self.log_error('write error: %r', exc)
                return self.send_data(500, {'error':'本地保存失败'})
            self.send_data(202, service.status())

    class LocalServer(ThreadingHTTPServer):
        allow_reuse_address = False

    return LocalServer(('127.0.0.1', port), Handler)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='沪深主板分钟行情')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--open', action='store_true', help='启动后用默认浏览器打开，已运行时直接打开')
    args = parser.parse_args()
    address = f'http://127.0.0.1:{args.port}/'
    if args.open:
        try:
            with urlopen(address + 'api/stocks?page_size=1', timeout=5) as response:
                existing = json.load(response)
            if 'items' in existing and 'meta' in existing and 'flat' in existing:
                webbrowser.open(address)
                sys.exit(0)
        except (OSError, ValueError):
            pass
    service = StockService(ROOT)
    with make_server(service, args.port) as server:
        address = f'http://127.0.0.1:{server.server_port}/'
        print(address, flush=True)
        if args.open:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            sys.exit(0)
