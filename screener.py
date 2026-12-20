"""Industry benchmarks and optional filters for a single ordinary-stock snapshot."""
import math
import unicodedata
from collections import defaultdict
from decimal import Decimal
from statistics import median


MIN_SECTOR_SAMPLE = 5
SEARCH_FIELDS = ('代码', '名称', '交易所', '主营业务', '申万行业', '概念板块')
CUTOFFS = ('09:45', '10:00', '10:30', '11:00', '11:30', '13:30', '14:00', '14:30', '15:00')
LIMITS = {
    'min_amount': ('成交额', '最低成交额（亿元）'),
    'min_price': ('最新价', '最低价格'),
    'max_price': ('最新价', '最高价格'),
    'min_snapshot_price': ('快照价', '快照价下限'),
    'max_snapshot_price': ('快照价', '快照价上限'),
    'min_change': ('涨跌幅', '最低涨跌幅'),
    'max_change': ('涨跌幅', '最高涨跌幅'),
    'min_excess': ('行业超额', '最低行业超额（百分点）'),
    'min_amount_ratio': ('同刻成交额倍数', '最低五日同刻成交额倍数'),
}


def numeric(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _industry(row):
    name = (row.get('申万行业') or '').strip()
    return '' if name in ('--', '-', '暂无') else name


def analyze(rows):
    """Compute benchmarks from the full supplied pool, before any user filter."""
    records = []
    changes_by_industry = defaultdict(list)
    for row in rows:
        name = _industry(row)
        change = numeric(row.get('涨跌幅'))
        volume = numeric(row.get('成交量'))
        # Decimal keeps inclusive percentage-point thresholds exact at quote precision.
        traded_change = Decimal(str(change)) if change is not None and volume and volume > 0 else None
        if name:
            samples = changes_by_industry[name]
            if traded_change is not None:
                samples.append(traded_change)
        records.append((row, name, traded_change))

    sectors = []
    baselines = {}
    for name, samples in changes_by_industry.items():
        n = len(samples)
        mid = median(samples) if n else None
        rising = sum(change > 0 for change in samples)
        baselines[name] = (n, mid)
        sectors.append({'industry': name, 'sample': n, 'rising': rising,
                        'median_change': float(mid) if n else None,
                        'rising_share': 100 * rising / n if n else None})
    sectors.sort(key=lambda sector: (sector['median_change'] is None,
                                      -(sector['median_change'] or 0), sector['industry']))

    enriched = []
    for row, name, change in records:
        n, mid = baselines.get(name, (0, None))
        excess = float(change - mid) if change is not None and n >= MIN_SECTOR_SAMPLE else None
        enriched.append({**row, '行业样本数': n, '行业涨跌幅中位数': float(mid) if n else None, '行业超额': excess})
    return enriched, sectors


def parse_filters(query):
    """Return active constraints in UI units. Other paging/sorting keys are ignored."""
    filters = {}
    for key, (_, label) in LIMITS.items():
        raw = query.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        value = None if isinstance(raw,bool) else numeric(raw)
        if value is None:
            raise ValueError(f'{label}必须是有限数值')
        if (key.endswith('_price') or key in ('min_amount','min_amount_ratio')) and value < 0:
            raise ValueError(f'{label}不能小于零')
        filters[key] = value
    for field, label in (('price', '价格'), ('snapshot_price', '快照价'), ('change', '涨跌幅')):
        low, high = filters.get('min_' + field), filters.get('max_' + field)
        if low is not None and high is not None and low > high:
            raise ValueError(f'{label}下限不能大于上限')
    for key in ('industry', 'q'):
        value = query.get(key) or ''
        if not isinstance(value,str):
            raise ValueError('关键词和行业必须为文本')
        value = value.strip()
        if value:
            filters[key] = value.casefold() if key == 'q' else value
    cutoff = query.get('cutoff') or ('10:30' if 'min_amount_ratio' in filters else '')
    if cutoff:
        if cutoff not in CUTOFFS:
            raise ValueError('筛选时点无效')
        filters['cutoff'] = cutoff
    return filters


def _compact(value):
    # 行情源会在简称内补空格，也会使用全角字母，如“南 京 港”“万 科Ａ”。
    return ''.join(unicodedata.normalize('NFKC', str(value or '')).split()).casefold()


def evaluate(row, filters):
    """A known failure rules out the row. Missing required data leaves the result unknown."""
    if filters.get('cutoff') and row.get('筛选时点') != filters['cutoff']:
        return None
    unknown = bool(filters.get('cutoff')) and numeric(row.get('最新价')) is None
    if 'industry' in filters:
        industry = _industry(row)
        if industry and industry != filters['industry']:
            return False
        unknown |= not industry
    for key, (field, _) in LIMITS.items():
        if key not in filters:
            continue
        source = '最新价' if field == '快照价' and not row.get('筛选时点') else field
        actual = numeric(row.get(source))
        if actual is None or (field == '快照价' and actual <= 0):
            unknown = True
            continue
        if key == 'min_amount':
            actual /= 100_000_000
        if key.startswith('min_') and actual < filters[key]:
            return False
        if key.startswith('max_') and actual > filters[key]:
            return False
    if 'q' in filters:
        text = ' '.join(str(row.get(field) or '') for field in SEARCH_FIELDS)
        if filters['q'] not in text.casefold():
            query = _compact(filters['q'])
            if not query or not any(query in _compact(row.get(field)) for field in ('名称', '代码')):
                return False
    return None if unknown else True


def matches(row, filters):
    return evaluate(row, filters) is True
