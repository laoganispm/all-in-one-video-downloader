"""0.6.8 海外公开正文播放器；只使用目标文章明确嵌入的媒体。"""
import re
from html.parser import HTMLParser

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, smuggle_url


class _APMainPlayer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.div_depth = 0
        self.player_depth = None
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag != 'div':
            return
        self.div_depth += 1
        values = dict(attrs)
        if values.get('id') == 'video_player':
            self.player_depth = self.div_depth
        if self.player_depth is None:
            return
        url = values.get('data-src', '')
        if (values.get('data-facade-type') == 'iframe'
                and re.fullmatch(r'https://player\.vimeo\.com/video/\d+(?:\?[^\s<>]*)?', url)):
            self.urls.append(url)

    def handle_endtag(self, tag):
        if tag == 'div':
            if self.player_depth == self.div_depth:
                self.player_depth = None
            self.div_depth = max(0, self.div_depth - 1)


def ap_main_embed(webpage):
    parser = _APMainPlayer()
    parser.feed(webpage)
    urls = list(dict.fromkeys(parser.urls))
    if len(urls) != 1:
        raise ExtractorError('未找到唯一的美联社正文视频；不会下载推荐内容代替当前作品。', expected=True)
    return urls[0]


class LocalAPHighlightsIE(InfoExtractor):
    IE_NAME = 'local:ap-highlights'
    IE_DESC = '美联社官网公开新闻精选视频（ap.org）'
    _VALID_URL = r'https?://(?:www\.)?ap\.org/news-highlights/(?:spotlights|elections|best-of-the-week)/(?:[^/?#]+/)*(?P<id>[^/?#]+)/?(?:[?#]|$)'

    def _real_extract(self, url):
        display_id = self._match_id(url)
        webpage = self._download_webpage(url, display_id, impersonate=True)
        embed = ap_main_embed(webpage)
        return {
            '_type': 'url_transparent',
            'url': smuggle_url(embed, {'http_headers': {'Referer': url}}),
            'ie_key': 'Vimeo',
            'display_id': display_id,
            'title': self._og_search_title(webpage, default=None),
            'description': self._og_search_description(webpage, default=None),
            'webpage_url': url,
        }


def register_overseas_public_068(ydl):
    ydl.add_info_extractor(LocalAPHighlightsIE(ydl))
