"""中国新闻网当前视频页的主播放器兼容，不使用推荐列表或广告媒体。"""
import re
from html import unescape
from urllib.parse import urlsplit
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, url_or_none


def cns_main_video(page):
    page = re.sub(r'<!--.*?-->', '', page, flags=re.S)
    if not re.search(r'\bid=[\"\x27]dgqlayer[\"\x27]', page) or not re.search(r'\$\([\"\x27]#dgqlayer[\"\x27]\)\.videoPlayer\(options\)', page):
        raise ExtractorError('该页面没有可识别的主视频播放器，未下载推荐或广告内容。', expected=True)
    candidates = []
    for block in re.findall(r'\bvar\s+options\s*=\s*(\{.*?)\n\s*\};', page, re.S):
        # 只读取播放器初始化的顶层字段；回调函数及清晰度列表中的字符串不参与目标选择。
        head = re.split(r'\b(?:currentTime|clarityArr)\s*:', block, maxsplit=1)[0]
        def field(name):
            values = re.findall(r'\b' + name + r'\s*:\s*[\"\x27]([^\"\x27]*)[\"\x27]', head)
            return unescape(values[0]) if len(values) == 1 else None
        address = field('source')
        if field('id') == 'mini_player' and field('playType') == 'video' and url_or_none(address) and urlsplit(address).path.lower().endswith('.mp4'):
            candidates.append(address)
    if len(candidates) != 1:
        raise ExtractorError('未取得唯一的主视频播放地址，未下载页面中的其他媒体。', expected=True)
    return candidates[0]


class LocalChinaNewsIE(InfoExtractor):
    IE_NAME = '本地中新网视频'
    _VALID_URL = r'https?://(?:www\.)?chinanews\.com(?:\.cn)?/[^?#]*?/shipin/cns(?:-d)?/\d{4}/\d{2}-\d{2}/news(?P<id>\d+)\.shtml(?:[?#]|$)'

    def _real_extract(self, url):
        ident = self._match_id(url)
        page = self._download_webpage(url, ident)
        return {'id': ident, 'title': self._og_search_title(page, default=None) or self._html_extract_title(page),
                'url': cns_main_video(page), 'ext': 'mp4', 'webpage_url': url, 'http_headers': {'Referer': url}}


def register_news_compat(ydl):
    ydl.add_info_extractor(LocalChinaNewsIE(ydl))
