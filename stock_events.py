"""Dated exchange trading evidence and material issuer disclosures for the minute dashboard."""
import html
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from urllib.parse import urlencode

import requests
from urllib3.util import Timeout

from report_cache import load_entry, save_entry


BEIJING = timezone(timedelta(hours=8))
SSE_PAGE = 'https://www.sse.com.cn/disclosure/dealinstruc/suspension/stock/'
SSE_API = 'https://query.sse.com.cn/sseQuery/commonSoaQuery.do'
SZSE_PAGE = 'https://www.szse.cn/certificate/individual/index.html?code='
SZSE_API = 'https://www.szse.cn/api/market/ssjjhq/'
CNINFO = 'https://www.cninfo.com.cn'
CNINFO_SEARCH = CNINFO + '/new/commonUrl/pageOfSearch?url=disclosure/list/search'
LOOKUP_SECONDS = 12
PAGE_LIMIT = 4
ITEM_LIMIT = 15

# Classify the published title. The category describes the document, not its effective date.
TOPICS = [
    ('停复牌', r'停复牌|停牌|复牌|恢复交易'),
    ('风险与监管', r'风险提示|风险警示|异常波动|严重异常|立案|行政处罚|监管措施|监管函|问询函|退市|终止上市|破产|重整|违约|冻结|诉讼|仲裁'),
    ('经营业绩', r'年度报告|半年度报告|[一二三四1234](?:季度|季)(?:度)?报告|业绩预告|业绩快报|业绩修正|业绩预增|业绩预亏|业绩预减|业绩亏损|减值准备'),
    ('资产与控制权', r'重组|收购|资产出售|出售.{0,6}(?:资产|股权)|资产置换|控制权|实际控制人变更|权益变动|要约'),
    ('分红与回购', r'权益分派|利润分配|分红|派息|回购'),
    ('股份变动', r'增持|减持|解除限售|限售股|解禁|质押|股权激励|解除质押|股权转让'),
    ('融资与交易', r'发行股份|发行股票|向特定对象发行|增发|配股|可转(?:换公司)?债|债券.{0,10}(?:发行|兑付)|关联交易|重大合同|重大交易|重大投资|重大事项|对外担保|中标'),
]


def _json_request(url, params, deadline, *, post=False):
    remaining = deadline - monotonic()
    if remaining < 0.15:
        raise TimeoutError('查询超时')
    ref = CNINFO + '/' if url.startswith(CNINFO + '/') else (
        SSE_PAGE if url.startswith(SSE_API) else 'https://www.szse.cn/')
    timeout = Timeout(total=min(remaining, 6), connect=min(remaining, 3))
    with requests.request('POST' if post else 'GET', url, headers={
        'User-Agent': 'Mozilla/5.0', 'Referer': ref, 'Accept': 'application/json',
    }, timeout=timeout, **{'data' if post else 'params': params}) as response:
        response.raise_for_status()
        return response.json()


def _number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value >= 0 else None
    except (TypeError, ValueError):
        return None


def _sse_trading(symbol, day, previous, deadline):
    compact = day.replace('-', '')
    first = (date.fromisoformat(day) - timedelta(days=366)).strftime('%Y%m%d')
    params = {'sqlId': 'GW_PL_JYTS_TFPXX', 'isPagination': 'true', 'productCode': symbol[2:],
              'keyWords': '', 'startStopDate': first, 'endStopDate': compact,
              'pageHelp.pageSize': 25, 'pageHelp.pageNo': 1, 'pageHelp.cacheSize': 1,
              'pageHelp.beginPage': 1, 'pageHelp.endPage': 1}
    reply = _json_request(SSE_API, params, deadline)
    rows = reply['result']
    total = int(reply['pageHelp']['total'])
    if reply.get('actionErrors') or not isinstance(rows, list) or len(rows) != total:
        raise ValueError('交易所记录不完整')
    stock_rows = [r for r in rows if r['productCode'] == symbol[2:] and r['controlType'] == 'TR']
    for row in sorted(stock_rows, key=lambda r: r['startStopDate'], reverse=True):
        start, end = row['startStopDate'], row['endStopDate']
        if not re.fullmatch(r'\d{8}', start) or (end and not re.fullmatch(r'\d{8}', end)):
            raise ValueError('交易所未给出有效停牌日期')
        if start > compact:
            continue
        start_iso = date.fromisoformat(start[:4] + '-' + start[4:6] + '-' + start[6:]).isoformat()
        reason = row.get('stopReason') or '详见停复牌信息'
        if row['type'] == 'LXTP' and (not end or compact <= end):
            return {'status': 'suspended', 'label': '连续停牌', 'full_day': True,
                    'detail': f'上交所记录显示，自 {start_iso} 起连续停牌。{reason}。'}
        if row['type'] == 'LSTP' and start == compact:
            period = {'WH': '全天', 'AM': '上午', 'PM': '下午', '930': '09:30–10:30'}.get(row.get('stopTime'), '')
            return {'status': 'suspended', 'label': (period or '当日') + '停牌记录',
                    'full_day': period == '全天', 'detail': f'上交所列有 {day} {period}停牌记录。{reason}。'}
        if row['type'] == 'LXTP' and end == previous.replace('-', ''):
            return {'status': 'resumed', 'label': '当日复牌', 'needs_trade': True,
                    'detail': f'上交所记录的停牌终止日为 {previous}。'}
    return {'status': 'unknown', 'detail': '上交所查询范围内未匹配到覆盖该日的停复牌记录。'}


def _szse_trading(symbol, day, snapshot, now, deadline):
    params = {'marketId': 1, 'code': symbol[2:]}
    if day == now.date().isoformat():
        quote = _json_request(SZSE_API + 'getTimeData', params, deadline)['data']
        if quote['code'] != symbol[2:]:
            raise ValueError('行情代码不一致')
        stamp = quote.get('marketTime') or ''
        if stamp[:10] == day:
            phase = str(quote.get('tradingPhaseCode1') or '')
            # These codes are the SZSE individual-share page's tradingStatusFilter.
            if phase == '04' or (phase in ('06', '12') and snapshot and stamp <= snapshot):
                label = {'04': '全天停牌', '06': '盘中临时停牌', '12': '波动性中断'}[phase]
                return {'status': 'suspended', 'label': label, 'full_day': phase == '04', 'observed_at': stamp,
                        'detail': f'深交所 {stamp} 行情标记为{label}。'}
            if snapshot and stamp <= snapshot and (_number(quote.get('volume')) or 0) > 0:
                return {'status': 'traded', 'label': '当日有成交', 'detail': f'深交所 {stamp} 行情已有成交。'}
    if snapshot and snapshot[11:19] < '15:00:00':
        return {'status': 'unknown', 'detail': '缺少截至快照时刻的深交所交易阶段记录。'}
    data = _json_request(SZSE_API + 'getHistoryData', {**params, 'cycleType': 32}, deadline)['data']
    if data['code'] != symbol[2:] or not isinstance(data['picupdata'], list):
        raise ValueError('深交所日行情格式异常')
    for bar in data['picupdata']:
        if bar[0] == day and len(bar) >= 9 and (_number(bar[7]) or 0) > 0:
            return {'status': 'traded', 'label': '当日有成交', 'detail': f'深交所 {day} 日行情记录有成交。'}
    return {'status': 'unknown', 'detail': '深交所日行情未提供该日的成交证据，具体停复牌安排待核实。'}


def _notice(row, symbol, org, first, last):
    if row['secCode'] != symbol[2:] or row['orgId'] != org:
        return None
    day = datetime.fromtimestamp(float(row['announcementTime']) / 1000, BEIJING).date().isoformat()
    if not first <= day <= last:
        return None
    title = html.unescape(re.sub('<[^>]+>', '', row['announcementTitle'])).strip()
    topic = next((name for name, pattern in TOPICS if re.search(pattern, title)), None)
    if not topic:
        return None
    if topic == '停复牌' and not re.search(r'A股|股票.{0,3}(?:及|和|暨)', title, re.I):
        if '优先股' in title:
            topic = '优先股停复牌'
        elif re.search('转债|转股|债券', title):
            topic = '债券相关停复牌'
    path = row.get('adjunctUrl') or ''
    if re.fullmatch(r'finalpage/\d{4}-\d{2}-\d{2}/[\w.\-]+\.(?:pdf|html?)', path, re.I):
        url = 'https://static.cninfo.com.cn/' + path
    else:
        url = CNINFO + '/new/disclosure/detail?' + urlencode({
            'stockCode': symbol[2:], 'announcementId': row['announcementId'], 'orgId': org})
    return {'date': day, 'title': title, 'url': url, 'category': topic}


def _announcements(symbol, first, last, deadline):
    matches = _json_request(CNINFO + '/new/information/topSearch/query',
                            {'keyWord': symbol[2:], 'maxNum': 10}, deadline, post=True)
    org = next((r['orgId'] for r in matches if r.get('code') == symbol[2:] and r.get('category') == 'A股'), None)
    if not org:
        raise ValueError('巨潮未匹配到该证券')
    items, seen, complete = {}, set(), False
    for page in range(1, PAGE_LIMIT + 1):
        try:
            reply = _json_request(CNINFO + '/new/hisAnnouncement/query', {
                'pageNum': page, 'pageSize': 30, 'column': 'szse', 'tabName': 'fulltext',
                'plate': '', 'stock': f'{symbol[2:]},{org}', 'searchkey': '', 'secid': '',
                'category': '', 'trade': '', 'seDate': f'{first}~{last}',
                'sortName': '', 'sortType': '', 'isHLtitle': 'false',
            }, deadline, post=True)
            total = int(reply['totalAnnouncement'])
            rows = reply['announcements']
            if rows is None and total == 0:
                rows = []
            if not isinstance(rows, list) or total < 0 or (not rows and total > len(seen)):
                raise ValueError('巨潮返回的公告列表不完整')
            old_count = len(seen)
            for row in rows:
                seen.add(row['announcementId'])
                item = _notice(row, symbol, org, first, last)
                if item:
                    items[item['url']] = item
            if len(seen) >= total:
                complete = True
                break
            if len(seen) == old_count:
                break
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            if page == 1:
                raise
            break
    listed = sorted(items.values(), key=lambda x: (x['date'], x['url']), reverse=True)[:ITEM_LIMIT]
    detail = f'按公告标题筛选，已核对 {len(seen)} 条，匹配 {len(items)} 条。'
    if len(items) > ITEM_LIMIT:
        detail += f'显示最近 {ITEM_LIMIT} 条。'
    if not complete:
        detail += '本次仅取得部分公告。'
    return {'state': 'ok' if complete else 'partial', 'items': listed, 'detail': detail,
            'source_url': CNINFO + '/new/disclosure/stock?' + urlencode({
                'stockCode': symbol[2:], 'orgId': org, 'plate': 'sse' if symbol.startswith('sh') else 'szse'})}


class StockEvents:
    def __init__(self, root, now=None):
        self.cache = Path(root) / '.server' / 'stock-events'
        self.now = now or (lambda: datetime.now(BEIJING))
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='stock-event')
        self.locks = [threading.Lock() for _ in range(127)]

    @staticmethod
    def _fallback(path):
        entry = load_entry(path)
        if entry:
            return {**entry['value'], 'state': 'stale', 'checked_at': entry['checked_at'],
                    'detail': entry['value']['detail'] + ' 来源暂时未能更新，显示上次查询结果。'}
        if path.name.endswith('-notices.json'):
            day = path.name[:10]
            first = (date.fromisoformat(day) - timedelta(days=89)).isoformat()
            for older in sorted(path.parent.glob('*-notices.json'), reverse=True):
                until = older.name[:10]
                if not first <= until < day:
                    continue
                old = load_entry(older)
                if old:
                    items = [item for item in old['value']['items'] if first <= item['date'] <= until]
                    return {**old['value'], 'state': 'stale', 'checked_at': old['checked_at'],
                            'items': items, 'detail': f'来源暂时未能更新。仅显示截至 {until} 已缓存的匹配公告。'}
        return {'state': 'error', 'checked_at': '', 'detail': '官方来源暂时无法提供完整数据。'}

    def _cached(self, path, fetch, deadline, now):
        lock = self.locks[hash(path) % len(self.locks)]
        if not lock.acquire(timeout=max(0, deadline - monotonic())):
            return self._fallback(path)
        try:
            entry = load_entry(path)
            if entry:
                age = now - datetime.fromisoformat(entry['checked_at'])
                ttl = 5 if entry['value'].get('state') == 'partial' else 30
                if timedelta(0) <= age < timedelta(minutes=ttl):
                    return {**entry['value'], 'checked_at': entry['checked_at']}
            try:
                value = {'state': 'ok', **fetch()}
            except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError):
                return self._fallback(path)
            if entry and value.get('status') == 'unknown':
                # A historical zero-volume bar cannot supersede a dated exchange phase observation.
                observed = entry['value'].get('observed_at', '')
                if observed and observed[:10] < now.date().isoformat():
                    return {**entry['value'], 'checked_at': entry['checked_at']}
            stamp = now.isoformat(timespec='seconds')
            try:
                save_entry(path, {'checked_at': stamp, 'value': value})
            except OSError:
                pass
            return {**value, 'checked_at': stamp}
        finally:
            lock.release()

    def get(self, symbol, dataset, row):
        if not re.fullmatch(r'(?:sh|sz)[0-9]{6}', symbol) or row.get('代码') != symbol:
            raise KeyError(symbol)
        day = date.fromisoformat(dataset['date']).isoformat()
        previous = date.fromisoformat(dataset['previous']).isoformat()
        first = (date.fromisoformat(day) - timedelta(days=89)).isoformat()
        stamp = dataset.get('snapshot_file_mtime_beijing', '')
        cutoff = stamp[:19].replace('T', ' ') if stamp.startswith(day) else ''
        now = self.now().astimezone(BEIJING)
        deadline = monotonic() + LOOKUP_SECONDS
        is_sh = symbol.startswith('sh')
        # Intraday trading evidence belongs to a snapshot, even when two versions share a date.
        key = (cutoff[11:19].replace(':', '') if cutoff else 'na') if not is_sh else 'day'
        prefix = self.cache / symbol
        paths = [prefix / f'{day}-trading-{key}.json', prefix / f'{day}-notices.json']
        def trading_lookup():
            if is_sh:
                return _sse_trading(symbol, day, previous, deadline)
            return _szse_trading(symbol, day, cutoff, now, deadline)
        jobs = [self.pool.submit(self._cached, path, fetch, deadline, now) for path, fetch in zip(
            paths, (trading_lookup, lambda: _announcements(symbol, first, day, deadline)))]
        done, pending = wait(jobs, timeout=max(0, deadline - monotonic()))
        for job in pending:
            job.cancel()
        trading, notices = [job.result() if job in done else self._fallback(path) for job, path in zip(jobs, paths)]

        state = trading.get('status', 'unknown')
        label = trading.get('label')
        detail = trading['detail']
        vol = _number(row.get('成交量'))
        if trading.get('full_day') and (vol or 0) > 0:
            state, label = 'unverified', '交易状态待核实'
            detail += ' 本地快照同时记录有成交，两项数据不一致。'
        elif trading.get('needs_trade') and not (vol or 0) > 0:
            state, label = 'unverified', '复牌成交待核实'
            detail += ' 本地快照尚无当日成交证据。'
        elif state == 'resumed':
            detail += f' 本地 {day} 行情已有成交。'
        elif state == 'unknown':
            if (vol or 0) > 0:
                state, label = 'traded', '当日有成交'
                detail = f'本地 {day} 快照记录成交 {vol:,.0f} 股。' + detail
            else:
                state, label = 'unverified', '交易状态待核实'
                detail = ('快照成交量为 0。' if vol == 0 else '快照成交量缺失。') + detail
        return {'id': dataset['id'], 'symbol': symbol, 'date': day, 'snapshot_at': stamp,
                'trading': {'state': state, 'label': label, 'detail': detail, 'date': day,
                            'source_state': trading['state'], 'checked_at': trading['checked_at'],
                            'source': '上交所停复牌信息' if is_sh else '深交所个股行情',
                            'source_url': SSE_PAGE if is_sh else SZSE_PAGE + symbol[2:]},
                'announcements': {'source': '巨潮资讯', 'source_url': CNINFO_SEARCH,
                                  'from': first, 'to': day, 'items': [], **notices}}
