"""Latest dated stock disclosures for funds in the local ETF catalog."""
import logging
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from akshare.fund.fund_portfolio_em import _get_fund_archives_data
from bs4 import BeautifulSoup

from dashboard_core import SHANGHAI
from report_cache import load_entry, save_entry
from screener import numeric


def source_url(code):
    return f'https://fundf10.eastmoney.com/ccmx_{code}.html'


def parse_report(content, code, today):
    empty = {'state': 'empty', 'report_date': None, 'items': []}
    if not content.strip():
        return empty
    doc = BeautifulSoup(content, 'lxml')
    headings = doc.select('h4.t')
    if not headings:
        raise ValueError('无法识别股票投资明细')
    reports = []
    for heading in headings:
        stamp = re.search(r'截止至\s*[:：]\s*(\d{4}-\d{2}-\d{2})', heading.get_text(' ', strip=True))
        link = heading.find('a', href=True)
        if not stamp or not link or not link['href'].endswith(f'/{code}.html'):
            raise ValueError('持仓截止日期或基金代码无法核对')
        day = date.fromisoformat(stamp[1])
        if day <= today:
            reports.append((day, heading))
    if not reports:
        return empty
    day, heading = max(reports, key=lambda x: x[0])
    table = heading.parent.find('table')
    if table is None:
        raise ValueError('未找到披露明细表')
    columns = [re.sub(r'\s+', '', th.get_text()) for th in table.select('thead th')]
    indexes = [columns.index(name) for name in ('股票代码', '股票名称', '占净值比例', '持股数（万股）')]
    indexes.append(next(i for i,name in enumerate(columns) if name in ('持仓市值（万元）','持仓市值（万元人民币）')))
    rows = []
    for tr in table.select('tbody tr'):
        cells = tr.find_all('td', recursive=False)
        stock, name, weight, shares, value = [cells[i].get_text(strip=True) for i in indexes]
        if not stock or not name:
            raise ValueError('股票代码或名称缺失')
        row = {'code': stock, 'name': name, 'weight': numeric(weight.rstrip('%')),
               'shares_wan': numeric(shares.replace(',', '')), 'value_wan': numeric(value.replace(',', ''))}
        link = cells[indexes[0]].find('a', href=True)
        if link:
            # Keep the source market for reverse lookup. Overseas tickers may also be six digits.
            quote = re.search(r'/unify/r/(\d+\.[^/?#]+)(?:[/?#]|$)', link['href'])
            row['quote_id'] = quote[1] if quote else None
        rows.append(row)
    rows.sort(key=lambda r: (r['weight'] is None, -(r['weight'] or 0), -(r['value_wan'] or 0)))
    return {'state': 'ready' if rows else 'empty', 'report_date': day.isoformat(), 'items': rows}


def fetch_report(code, today):
    # The public AKShare DataFrame drops the actual date and retains only a quarter label.
    # The same archive response also covers mid-quarter pre-listing disclosures.
    result = _get_fund_archives_data(code, 'jjcc', 'ccmx', {'topline': '100', 'year': '', 'month': ''})
    return parse_report(result['content'], code, today)


class EtfHoldings:
    def __init__(self, root, fetch=fetch_report, now=None):
        self.dir = Path(root) / '.server' / 'etf-holdings'
        self.fetch = fetch
        self.now = now or (lambda: datetime.now(SHANGHAI))
        self.locks = [threading.Lock() for _ in range(64)]

    def get(self, symbol):
        if not re.fullmatch(r'(?:sh|sz)[0-9]{6}', symbol):
            raise KeyError(symbol)
        code = symbol[2:]
        base = {'symbol': symbol, 'source_url': source_url(code), 'stale': False}
        path = self.dir / f'{symbol}.json'
        with self.locks[int(code) % len(self.locks)]:
            now = self.now()
            entry = load_entry(path)
            if entry:
                cached = {**base, **entry['value'], 'checked_at': entry['checked_at']}
                age = now - datetime.fromisoformat(entry['checked_at'])
                if timedelta(0) <= age < timedelta(days=1):
                    return cached
            try:
                report = self.fetch(code, now.date())
                if entry and (entry['value'].get('report_date') or '') > (report['report_date'] or ''):
                    return {**cached, 'stale': True}
            except Exception as exc:
                logging.getLogger(__name__).warning('%s holdings: %s', symbol, exc)
                if entry:
                    return {**cached, 'stale': True}
                return {**base, 'state': 'unavailable', 'report_date': None, 'items': []}
            stamp = now.isoformat(timespec='seconds')
            try:
                save_entry(path, {'checked_at': stamp, 'value': report})
            except OSError as exc:
                logging.getLogger(__name__).warning('%s holdings cache: %s', symbol, exc)
            return {**base, **report, 'checked_at': stamp}
