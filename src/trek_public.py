"""Star Trek 官网页面的单条公开视频。仅解析正文指定的播放器。"""
import json
import re
from html.parser import HTMLParser

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, parse_duration


def _reject():
    raise ExtractorError('无法确认这条公开短片的播放来源，请复制官网单条视频页的链接。', expected=True)


def _records(text):
    """只解码字符串和 JSON 记录，不执行页面脚本。数据可能跨多个脚本块。"""
    parts = []
    for match in re.finditer(r'<script(?:\s[^>]*)?>\s*self\.__next_f\.push\((\[.*?\])\)\s*;?\s*</script>', text, re.S):
        try:
            chunk = json.loads(match[1])
        except (ValueError, RecursionError):
            continue
        if isinstance(chunk, list) and len(chunk) == 2 and chunk[0] == 1 and isinstance(chunk[1], str):
            parts.append(chunk[1])
    for line in ''.join(parts).split('\n'):
        key, _, body = line.partition(':')
        if not re.fullmatch('[0-9a-fA-F]+', key) or 'youtube_video_id' not in body:
            continue
        try:
            stack = [json.loads(body)]
        except (ValueError, RecursionError):
            continue
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                if isinstance(node.get('video'), dict):
                    yield node['video']
                stack.extend(node.values())


class _Identity(HTMLParser):
    def __init__(self):
        super().__init__()
        self.addresses, self.sources, self.titles = set(), set(), set()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'link' and a.get('rel') == 'canonical':
            self.addresses.add(a.get('href'))
        elif tag == 'meta' and a.get('property') == 'og:url':
            self.addresses.add(a.get('content'))
        elif tag == 'meta' and a.get('property') == 'og:title':
            self.titles.add(a.get('content'))
        elif tag == 'video' and a.get('src'):
            self.sources.add(a['src'])


def _asset(url, ext):
    if not isinstance(url, str) or '..' in url or re.search('%(?:2e|2f|5c|25)', url, re.I):
        return False
    return bool(re.fullmatch(r'https://media\.startrek\.com/[\w./%+-]+\.' + ext, url, re.ASCII))


def _schemas(text):
    for raw in re.findall(r'''<script[^>]+type=["']application/ld\+json["'][^>]*>(.*?)</script>''', text, re.I | re.S):
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict) and obj.get('@type') == 'VideoObject':
            yield obj


class LocalStarTrekIE(InfoExtractor):
    IE_NAME = 'startrek:public'
    _VALID_URL = r'https?://(?:www\.)?startrek\.com/(?:en-(?:ca|un|us)/)?videos/(?P<id>[a-z0-9_-]{1,180})/?(?:[?#]|$)'

    def _real_extract(self, url):
        slug = self._match_id(url)
        text, response = self._download_webpage_handle(url, slug, note='正在核对节目和公开播放器')
        if not response.url.startswith('https://') or not self.suitable(response.url) or self._match_id(response.url) != slug:
            _reject()
        if not text or len(text) > 8_000_000:
            _reject()
        head = _Identity()
        head.feed(text)
        if not head.addresses or any(not u or not self.suitable(u) or self._match_id(u) != slug for u in head.addresses):
            _reject()
        if len(head.titles) != 1 or not next(iter(head.titles)):
            _reject()
        title = next(iter(head.titles))
        choices = []
        for video in _records(text):
            if video.get('uid') != slug:
                continue
            data = video.get('data')
            if video.get('type') != 'video' or video.get('url') != '/videos/' + slug or not isinstance(data, dict):
                _reject()
            if any(data.get(k) for k in ('drm', 'is_drm', 'requires_login', 'is_premium')):
                _reject()
            if data not in choices:
                choices.append(data)
            if len(choices) > 1:
                _reject()
        if not choices:
            _reject()
        data = choices[0]
        blocks = data.get('title')
        if not isinstance(blocks, list) or len(blocks) != 1 or not isinstance(blocks[0], dict) or blocks[0].get('text') != title:
            _reject()
        source, embed = data.get('legacy_video_url'), data.get('youtube_video_id')
        if bool(source) == bool(embed):
            _reject()
        schemas = list(_schemas(text))
        if embed:
            if not isinstance(embed, str) or not re.fullmatch(r'[\w-]{11}', embed, re.ASCII) or head.sources or schemas:
                _reject()
            return self.url_result('https://www.youtube.com/watch?v=' + embed, ie='Youtube', video_id=embed)
        if not _asset(source, 'mp4') or head.sources != {source} or len(schemas) != 1:
            _reject()
        meta = schemas[0]
        if meta.get('name') != title or meta.get('contentUrl') != source or meta.get('embedUrl', source) != source:
            _reject()
        duration = parse_duration(meta.get('duration'))
        if not duration or duration != parse_duration(data.get('duration')):
            _reject()
        subs = {}
        vtt = data.get('legacy_subtitle_file')
        if _asset(vtt, 'vtt'):
            subs['en'] = [{'url': vtt, 'ext': 'vtt'}]
        return {'id': slug, 'title': title, 'url': source, 'duration': duration,
                'ext': 'mp4', 'subtitles': subs}
