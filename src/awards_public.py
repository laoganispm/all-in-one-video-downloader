"""Crunchyroll 动画奖官网列出的历届视频。明确选择后再交由视频平台。"""
import json
import re
import sys
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError
from media_choices import choice_result

HOME = 'https://www.crunchyroll.com/animeawards/'
DATA = HOME + 'page-data/animeawards/page-data.json'
APP = re.compile(re.escape(HOME) + r'app-[a-f0-9]{8,40}\.js')
_LINK = re.compile(r'https://(?:youtu\.be/|www\.youtube\.com/watch\?v=)([a-zA-Z0-9_-]{11})')
_FIELDS = {'heroVideoLink':'官网精选', 'livestreamRewatch':'典礼录像', 'rewatch_video':'往届回放'}


def _fail(message):
    raise ExtractorError(message, expected=True)


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = set()
        self.valid = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta' and a.get('property') == 'og:title':
            title = (a.get('content') or '').lower()
            self.valid = self.valid or ('anime awards' in title and 'crunchyroll' in title)
        if tag == 'script' and a.get('src'):
            ref = urljoin(HOME, a['src'])
            if APP.fullmatch(ref):
                self.assets.add(ref)


def script_for(text):
    page = _Page()
    page.feed(text)
    if not page.valid or len(page.assets) != 1:
        _fail('未能核对动画奖官网的节目入口。请尝试单条公开作品链接。')
    return next(iter(page.assets))


def official_clips(app, page_data):
    """只接受具名的官方视频字段。拒绝无关链接、重复字段冲突和非视频地址。"""
    pairs = {}
    for field in ('heroVideoLink', 'livestreamRewatch'):
        values = set(re.findall(r'"' + field + r'"\s*:\s*"([^"]*)"', app))
        if len(values) > 1:
            _fail('同一节目对应多个视频，无法确认作品。请使用官方单条链接。')
        if values:
            pairs[field] = values.pop()
    if page_data:
        try:
            info = json.loads(page_data)
            if (info.get('path') == '/animeawards/' and info.get('componentChunkName') == 'component---src-pages-index-js'):
                pairs['rewatch_video'] = info['result']['pageContext']['intl']['messages'].get('rewatch_video')
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            pass
    result = {}
    for field, value in pairs.items():
        match = _LINK.fullmatch(value) if isinstance(value, str) else None
        if match:
            result.setdefault('https://www.youtube.com/embed/' + match[1], _FIELDS[field])
    if not result:
        _fail('官网没有列出可确认的往届视频。请检查单条作品链接。')
    return result


def _read(url, direct, ctx):
    if url not in (HOME, DATA) and not APP.fullmatch(url):
        _fail('动画奖资料地址不符合官网格式。')
    with requests.Session() as client:
        # 不读取 netrc、登录态或个人浏览器数据。仅沿用任务选定的代理。
        client.trust_env = False
        if not direct:
            client.proxies.update(requests.utils.get_environ_proxies(url))
        try:
            if ctx:
                ctx.check_cancel()
            sys.audit('video_downloader.request', url)
            with client.get(url, timeout=(8, 15), allow_redirects=False, stream=True) as response:
                sys.audit('video_downloader.response', response.url)
                if response.status_code != 200:
                    _fail(f'动画奖官网暂未提供该资料（HTTP {response.status_code}）。请稍后再试。')
                buf = bytearray()
                for part in response.iter_content(65536):
                    if ctx:
                        ctx.check_cancel()
                    buf.extend(part)
                    if len(buf) > 4_000_000:
                        _fail('官网资料超过解析范围。请使用单条作品链接。')
                return buf.decode('utf8', 'replace')
        except requests.RequestException as exc:
            raise ExtractorError('暂时无法读取动画奖公开资料。请检查网络连接。', expected=True, cause=exc) from exc


class LocalAnimeAwardsIE(InfoExtractor):
    IE_NAME = 'Crunchyroll 动画奖往届资料'
    _VALID_URL = r'https?://(?:www\.)?crunchyroll\.com/(?P<id>animeawards)/?(?:[?#]|$)'

    def __init__(self, downloader=None, ctx=None):
        super().__init__(downloader)
        self.ctx = ctx

    def _real_extract(self, url):
        if not self.get_param('xj_select'):
            _fail('动画奖官网列有往届视频。请单独粘贴官网链接，点击“选择节目”后勾选。')
        direct = self.get_param('proxy') == ''
        bundle = script_for(_read(HOME, direct, self.ctx))
        clips = official_clips(_read(bundle, direct, self.ctx), _read(DATA, direct, self.ctx))
        if len(clips) < 2:
            _fail('当前无法核对完整节目列表，请使用单条公开作品链接。')
        self._downloader.params['playlistend'] = len(clips)
        entries = [choice_result(self, u, '动画奖往届资料 · '+caption) for u, caption in clips.items()]
        return self.playlist_result(entries, 'animeawards', 'Crunchyroll 动画奖往届资料')
