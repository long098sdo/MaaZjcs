"""Read labeled codes from public TapTap announcements and community summaries."""
import json
import re
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.parse import quote
from html.parser import HTMLParser
from urllib.request import Request, urlopen

BASE = 'https://www.taptap.cn'
INDEX = BASE + '/app/717836/topic?type=official'
CHINA = timezone(timedelta(hours=8))
AUTHOR = BASE + '/user/365160265'
FORUM = BASE + '/forum/g819278?type=official'
TAG = BASE + '/hashtag/' + quote('杖剑传说兑换码') + '?type=newest'
WINDOW = timedelta(days=30)
MARKER = re.compile(r'(?:兑换码|礼包码)[ \t]*(?:[：:！!]|[—–-]{1,2})[ \t]*')
CODE = r'[A-Za-z0-9\u3400-\u9fff]{2,32}'
QUOTED = re.compile(rf'^[ \t]*(?:<({CODE})>|＜({CODE})＞|【({CODE})】|〖({CODE})〗|「({CODE})」|“({CODE})”)')


class AnnouncementBody(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.lines = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'div':
            if self.depth:
                self.depth += 1
            elif ('data-rich-content-index' in attributes and
                  'tap-rich-content__row-paragraph' in (attributes.get('class') or '').split()):
                self.lines.append('\n')
                self.depth = 1
        elif self.depth and tag == 'br':
            self.lines.append('\n')

    def handle_endtag(self, tag):
        if tag == 'div' and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.depth:
            self.lines.append(data)


def extract_codes(body):
    """Only accept complete tokens after an explicit marker, never surrounding prose."""
    lines = body.splitlines()
    for i, line in enumerate(lines):
        markers = list(MARKER.finditer(line))
        for n, marker in enumerate(markers):
            end = markers[n+1].start() if n+1 < len(markers) else len(line)
            tail = line[marker.end():end].strip()
            if not tail and i+1 < len(lines):
                tail = lines[i+1].strip()
            if QUOTED.match(tail):
                # Ignore prose after the last bracketed code.
                while (quoted := QUOTED.match(tail)):
                    yield next(code for code in quoted.groups() if code)
                    tail = tail[quoted.end():].lstrip(' \t，,、;；')
            else:
                value = tail.rstrip('。！!，,;；')
                if re.fullmatch(CODE, value) and not re.search(
                        r'^(?:请看|请查|请前往|请在|见下|见图|暂无|没有|待定|领取方式|点击|关注|如下|详见)'
                        r'|图片|评论区|二维码|公众号|有效期|已过期|兑换码|礼包码|复制粘贴', value):
                    yield value


def read_page(url):
    request = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'text/html'})
    with urlopen(request, timeout=5) as response:
        if response.url != url:
            raise ValueError('页面地址发生跳转')
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError('页面超过大小限制')
    return data.decode('utf-8')


def posts(html):
    """Read indexed Nuxt data without evaluating scripts or consuming comments."""
    script = re.search(r'<script\b[^>]*\bid=["\x27]__NUXT_DATA__["\x27][^>]*>(.*?)</script>', html, re.S)
    if not script:
        return
    table = json.loads(script[1])
    if not isinstance(table, list):
        raise ValueError('TapTap 数据格式变更')

    def get(obj, key):
        idx = obj.get(key) if isinstance(obj, dict) else None
        if type(idx) is int and 0 <= idx < len(table):
            return table[idx]

    for row in table:
        if not isinstance(row, dict) or not {'id_str','publish_time','topic','author'} <= row.keys():
            continue
        if get(get(row, 'group'), 'id') != 819278 or get(get(row, 'app'), 'id') != 717836:
            continue
        pid, stamp = get(row, 'id_str'), get(row, 'publish_time')
        author = get(row, 'author')
        uid = get(get(author, 'user'), 'id')
        if not (isinstance(pid, str) and re.fullmatch(r'[0-9]{1,24}', pid)
                and type(stamp) is int and 0 < stamp < 4102444800 and type(uid) is int):
            continue
        official = get(row, 'is_official') is True and get(get(author, 'app'), 'id') == 717836
        summary = get(get(row, 'topic'), 'summary')
        if isinstance(summary, str):
            yield BASE+'/moment/'+pid, datetime.fromtimestamp(stamp, CHINA).date(), official, summary


def codes_from(text, url, published):
    return {code: {'source': url, 'published': published.isoformat()}
            for code in extract_codes(text)}


def read_post(html, post_url, today):
    published = None
    for url, date, official, _ in posts(html):
        if url == post_url:
            if not official:
                return {}
            published = date
            break
    if published is None:
        # Compatibility with older NewsArticle pages.
        for block in re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
            metadata = json.loads(block)
            if not isinstance(metadata, dict) or metadata.get('@type') != 'NewsArticle':
                continue
            if metadata.get('mainEntityOfPage', {}).get('@id') != post_url:
                raise ValueError('公告地址与页面不符')
            if metadata.get('author', {}).get('url') != AUTHOR or '杖剑传说' not in metadata.get('headline', ''):
                return {}
            published = datetime.fromisoformat(metadata['datePublished']).astimezone(CHINA).date()
            break
    if published is None:
        raise ValueError('未找到公告作者及发布日期')
    if not today - WINDOW <= published <= today:
        return {}
    body = AnnouncementBody()
    body.feed(html)
    body.close()
    if not body.lines:
        raise ValueError('未找到官方公告正文')
    return codes_from(''.join(body.lines), post_url, published)


def retry(fetch, url, parse):
    for attempt in range(2):
        try:
            return parse(fetch(url))
        except (OSError, ValueError, KeyError, TypeError, HTTPException) as exc:
            print(f'[兑换码] {url} 读取失败（{exc}）' + ('，重试一次' if not attempt else ''), flush=True)
    return None


def listing(html, official):
    rows = [row for row in posts(html) if row[2] == official]
    if not rows:
        raise ValueError('没有可核实的杖剑传说帖子')
    return rows


def check_announcements(today, fetch=read_page):
    for index in (INDEX, FORUM):
        rows = retry(fetch, index, lambda html: listing(html, True))
        if rows:
            break
    if not rows:
        return {}, False
    codes = {}
    complete = True
    for url, published, _, summary in rows:
        if not today - WINDOW <= published <= today:
            continue
        # A truncated last line may contain only part of a code.
        text = summary if len(summary) < 200 else summary.rpartition('\n')[0]
        found = codes_from(text, url, published)
        if len(summary) >= 200:
            full = retry(fetch, url, lambda html: read_post(html, url, today))
            if full is None:
                complete = False
            else:
                found.update(full)
        for code, item in found.items():
            if code not in codes or item['published'] > codes[code]['published']:
                codes[code] = item
    print(f'[兑换码] 官方列表 {index} 共 {len(rows)} 篇，识别 {len(codes)} 个码', flush=True)
    return codes, complete


def check_community(today, fetch=read_page):
    codes = {}
    complete = True
    for index in (TAG, BASE+'/forum/g819278'):
        rows = retry(fetch, index, lambda html: listing(html, False))
        if rows is None:
            complete = False
            continue
        for url, published, _, summary in rows:
            if not today - WINDOW <= published <= today:
                continue
            text = summary if len(summary) < 200 else summary.rpartition('\n')[0]
            for code, item in codes_from(text, url, published).items():
                codes.setdefault(code, item)
    print(f'[兑换码] 社区补充识别 {len(codes)} 个码', flush=True)
    return codes, complete
