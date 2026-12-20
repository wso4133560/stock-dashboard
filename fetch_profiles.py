"""读取同花顺 F10 的主营业务、申万行业和概念板块。"""
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup


def parse_boards(soup):
    label = soup.find(string=lambda x: x and '所属申万行业' in x)
    node = label.parent.parent.select_one('span.tip') if label and label.parent and label.parent.parent else None
    industry = node.get_text(' ', strip=True) if node else ''
    if not industry or industry in ('--', '-', '暂无'):
        raise ValueError('未找到有效的申万行业字段')
    section = soup.select_one('div.newconcept')
    if section is None:
        raise ValueError('未找到概念板块字段')
    concepts = (
        link.get_text(' ', strip=True) for link in section.select('a[onclick]')
        if 'jumpToUrl' in link['onclick'] and 'concept' in link['onclick']
    )
    return industry, list(dict.fromkeys(x for x in concepts if x and x not in ('详情>>', '详情>', '详情')))


def fetch_profile(code, name):
    url = f'https://basic.10jqka.com.cn/new/{code[2:]}/'
    response = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=20)
    response.raise_for_status()
    response.encoding = 'gb18030'
    soup = BeautifulSoup(response.text, 'lxml')
    node = soup.select_one('span.main-bussiness-text')
    business = node.get_text(' ', strip=True) if node else ''
    if not business or business in ('--', '-'):
        raise ValueError('主营业务字段缺失')
    industry, concepts = parse_boards(soup)
    common = {'代码': code, '名称': name, '来源': '同花顺F10', '来源网址': url,
              '获取时间': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')}
    return {**common, '主营业务': business}, {**common, '申万行业': industry, '概念板块': concepts}
