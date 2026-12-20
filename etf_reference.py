"""Resolve exchange-disclosed ETF benchmarks against index-provider directories."""
import json
import re
from collections import defaultdict

import requests


SSE_LIST = 'https://www.sse.com.cn/assortment/fund/list/'
SZSE_INDEX_LIST = 'https://fund.szse.cn/marketdata/etf/index.html'
CSI_LIST = 'https://www.csindex.com.cn/#/indices/family/list'
CNINDEX_LIST = 'https://www.cnindex.com.cn/zh_indices/sese/index_list/index.html'
FUND_TYPES = 'https://fund.eastmoney.com/js/fundcode_search.js'

# Published dual trading codes, not a general 399xxx -> 000xxx transformation.
# CSI 300 and CSI scale index methodologies, sections on index publication.
CSI_ALIASES = {'399300': '000300', '399905': '000905', '399903': '000903',
               '000903/399903': '000903'}
CSI_SCALE = {'000300': '沪深300指数', '000905': '中证小盘500指数', '000903': '中证A100指数'}
CODE_ALIASES = {**CSI_ALIASES, 'GDAXI': 'DAX', 'HSSCAM.HI': 'HSSCAM', 'HSISC.HK': 'HSISC',
                '746059.MI': '746059', '750108.MI': '750108'}
# The exchange code distinguishes S&P price/net-return and CSI RMB/HKD variants.
EXACT_REFERENCES = {
    'SPXNTR': ('标普500净总回报指数', 'https://www.spglobal.com/spdji/en/indices/equity/sp-500/'),
    '931455': ('中证港股通消费主题指数（人民币）',
               'https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/931454_Index_Methodology_cn.pdf'),
    'DAX': ('德国DAX指数', 'https://stoxx.com/index/dax/'),
}
# Both rosters report these identical codes. SSE also discloses their full names.
CROSS_LISTED_CODES = {'930915', '930975', '746059', '750108', 'SPAHLVCP', 'GPCCH003'}
NAME_ALIASES = {
    '中证500指数': '中证小盘500指数', '中证100指数': '中证A100指数',
    '中证100': '中证A100指数', '中证500': '中证小盘500指数', '沪深300': '沪深300指数',
    '标准普尔500指数': '标普500指数', '上证科创50成份指数': '上证科创板50成份指数',
}
# Explicit underlying codes from the exchange (spot gold and commodity futures).
SZ_COMMODITIES = {
    'AU9999': ('上海黄金交易所黄金现货实盘合约 Au99.99', '黄金'),
    'SHAU': ('上海金集中定价合约', '黄金'),
    'IMCI': ('上海期货交易所有色金属期货价格指数', '有色金属'),
    'DCESMFI': ('大连商品交易所豆粕期货价格指数', '豆粕'),
    '000201': ('易盛郑商所能源化工指数A', '能源化工'),
}
FOREIGN_MARKETS = {
    'NDX': '美国', 'NDXTMC': '美国', 'NBI': '美国', 'SPX': '美国', 'SPXNTR': '美国',
    'DJIA': '美国', 'SPSIOP': '美国', 'SPSIBI': '美国', 'SP5CSSUP': '美国',
    '750108.MI': '美国', '750108': '美国', 'N225': '日本', 'TPX': '日本',
    'FCHI': '法国', 'GDAXI': '德国', 'DAX': '德国', 'IBOVESPA': '巴西',
}


def load_csi_indices():
    url = 'https://www.csindex.com.cn/csindex-home/index-list/query-index-item'
    payload = {'sorter': {'sortField': 'null', 'sortOrder': None},
               'pager': {'pageNum': 1, 'pageSize': 9000}, 'indexFilter': {}}
    reply = requests.post(url, json=payload, timeout=(5, 15))
    reply.raise_for_status()
    body = reply.json()
    if not body.get('success'):
        return {}
    return {row['indexCode']: row for row in body['data'] if row.get('indexName')}


def load_cnindices():
    reply = requests.get('https://www.cnindex.com.cn/index/indexList',
                         params={'channelCode': -1, 'pageNum': 1, 'rows': 5000}, timeout=(5, 15))
    reply.raise_for_status()
    return {row['indexcode']: row for row in reply.json()['data']['rows'] if row.get('indexfullcname')}


def load_fund_types():
    reply = requests.get(FUND_TYPES, timeout=(5, 15))
    reply.raise_for_status()
    data = json.loads(reply.content.decode('utf-8-sig').split('=', 1)[1].strip().rstrip(';'))
    return {code: kind for code, _, _, kind, *_ in data}


def _clean(name):
    text = re.sub(r'\s+', '', name or '')
    return NAME_ALIASES.get(text, text)


def _asset(category, kind, index_asset, commodity):
    if commodity or any(word in category for word in ('黄金', '商品期货')):
        return 'commodity'
    for label, key in [('债券', 'bond'), ('货币', 'money'), ('股票', 'equity')]:
        if label in category:
            return key
    if index_asset in ('股票', '固定收益', '多资产', '基金'):
        return {'股票': 'equity', '固定收益': 'bond', '多资产': 'other', '基金': 'other'}[index_asset]
    if '股票' in kind:
        return 'equity'
    return 'other' if category in {'其他基金', '其它基金'} else 'unknown'


def _market(code, name, category, fund_kind, region, asset):
    if code in FOREIGN_MARKETS:
        return FOREIGN_MARKETS[code]
    if region:
        return {'香港': '香港', '境内': '中国内地', '沪深港': '中国内地及香港'}.get(region, region)
    if '沪深港' in name or '沪港深' in name or '沪深港' in category:
        return '中国内地及香港'
    if any(s in name for s in ('香港', '港股通', '恒生')) and 'A股' not in name:
        return '香港'
    if any(s in name for s in ('全球', '海外', '中韩', '亚洲')):
        return '跨境多市场'
    if '海外股票' in fund_kind or '跨境' in category:
        return '境外市场'
    if (asset in ('commodity', 'money') or '（沪' in category or '科创板' in category
            or any(s in name for s in ('创业板', '沪深300', '上证', '深证成指', '中国A股', '中债-'))):
        return '中国内地'
    return None


def enrich_members(members, sh_disclosures, sz_disclosures, csi, cnindex, fund_types):
    disclosures = {**sh_disclosures, **sz_disclosures}
    observed = defaultdict(set)
    venue_names = defaultdict(set)
    for symbol, (code, name) in disclosures.items():
        if name:
            effective = CODE_ALIASES.get(code, code)
            observed[effective].add(_clean(name))
            venue_names[(symbol[:2], effective)].add(_clean(name))

    for symbol, row in members.items():
        local_code, named = disclosures.get(symbol, ('', ''))
        code = CODE_ALIASES.get(local_code, local_code)
        ci, cn = csi.get(code, {}), cnindex.get(code, {})
        source = SSE_LIST if symbol.startswith('sh') else SZSE_INDEX_LIST
        category = row['category']
        commodity = SZ_COMMODITIES.get(code) if symbol.startswith('sz') and category in {'其它基金','其他基金'} else None
        names = observed[code]
        name = named or None
        provider = None
        key = None
        if code and re.fullmatch(r'[A-Z0-9._/-]+', code):
            # Split a reused code when its disclosed names disagree. Official short names
            # can differ from SSE full names and are corroborated by the publisher.
            official = {_clean(v) for v in (ci.get('indexName'), cn.get('indexname'),
                        cn.get('indexfullcname'), cn.get('indexename'), CSI_SCALE.get(code)) if v}
            other_names = names - official
            conflict = (len(other_names) > 1 or len(venue_names['sh', code]) > 1
                        or len(venue_names['sz', code]) > 1
                        or (ci and cn and _clean(ci['indexName']) != _clean(cn['indexname'])))
            if commodity:
                name, key = commodity[0], 'sz-commodity:' + code
            elif conflict:
                key = f'disclosed:{code}:{_clean(named)}' if named else None
                ci, cn = {}, {}
            elif ci or code in CSI_SCALE:
                key, provider = 'csi:' + code, CSI_LIST
                name = CSI_SCALE.get(code) or named or next(iter(sorted(other_names)), None) or ci['indexName']
            elif cn:
                key, provider, name = 'cnindex:' + code, CNINDEX_LIST, cn['indexfullcname']
            elif code in EXACT_REFERENCES:
                name, provider = EXACT_REFERENCES[code]
                key = 'index:' + code
            elif (code in FOREIGN_MARKETS or code in CROSS_LISTED_CODES or code.startswith('HS')) and len(names) <= 1:
                key, name = 'index:' + code, named or next(iter(names), None)
            else:
                # Undocumented publisher/currency: keep exchange codes scoped locally.
                key = f'{symbol[:2]}-index:{code}'
        elif code and named:
            # Examples include multiple currency variants in one SSE disclosure.
            name = named
        fund_kind = fund_types.get(symbol[2:], '')
        asset = _asset(category, fund_kind, ci.get('assetsClassify'), commodity)
        market = _market(code, name or '', category, fund_kind, ci.get('region'), asset)
        cross = bool(market and market != '中国内地') or '跨境' in category or '海外股票' in fund_kind
        theme = ci.get('hotSpot') or ci.get('indexClassify') or (commodity[1] if commodity else None)
        if not theme and '黄金' in category:
            theme = '黄金'
        row.update(asset_type=asset, investment_market=market, theme=theme, index_code=local_code or None,
                   index_name=name, index_key=key, index_source_url=source if local_code else None,
                   index_provider_url=provider,
                   valuation_note='境外市场交易时段、节假日及汇率可能与场内报价不同步，IOPV可能滞后。' if cross else None)
