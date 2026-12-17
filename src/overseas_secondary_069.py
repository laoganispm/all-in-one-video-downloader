"""Tumblr 公开原生视频和 Reddit 官方媒体直链；不推测帖子到媒体的映射。"""
import json
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, determine_ext, float_or_none, int_or_none, parse_duration


class _InitialState(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.active = False
        self.parts = []
        self.found = 0

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'script' and values.get('id') == '___INITIAL_STATE___' and values.get('type') == 'application/json':
            self.active = True
            self.found += 1

    def handle_endtag(self, tag):
        if tag == 'script':
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)


def tumblr_public_post(webpage, blog, post_id):
    """只读取 permalink 主时间线中 ID 和博客名均一致的作品；不扫描推荐。"""
    parser = _InitialState()
    parser.feed(webpage)
    if parser.found != 1:
        raise ExtractorError('Tumblr 公开页面没有可核实的作品数据，请确认链接当前可公开访问。', expected=True)
    try:
        state = json.loads(''.join(parser.parts))
        objects = state['PeeprRoute']['initialTimeline']['objects']
    except (KeyError, TypeError, ValueError) as exc:
        raise ExtractorError('Tumblr 公开页面的数据结构已变化，未取得当前作品。', expected=True) from exc
    if not isinstance(objects, list):
        raise ExtractorError('Tumblr 公开页面缺少作品列表。', expected=True)
    matches = [post for post in objects if isinstance(post, dict)
               and str(post.get('idString') or post.get('id')) == post_id
               and str(post.get('blogName', '')).casefold() == blog.casefold()]
    if len(matches) != 1:
        raise ExtractorError('Tumblr 页面未包含唯一匹配的目标作品；不会用推荐视频代替。', expected=True)
    return matches[0]


def tumblr_native_videos(post):
    """只接收目标帖文直接声明的 Tumblr CDN 视频，不使用推测地址或第三方嵌入。"""
    content = post.get('content') or []
    if not isinstance(content, list):
        return []
    videos = []
    for block in content:
        if not isinstance(block, dict) or block.get('type') != 'video' or block.get('provider') != 'tumblr':
            continue
        media = block.get('media') or {}
        if not isinstance(media, dict):
            continue
        url = media.get('url') or block.get('url')
        if not isinstance(url, str):
            continue
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or ''
            port = parsed.port
        except ValueError:
            continue
        if (parsed.scheme != 'https' or parsed.username or parsed.password or port not in (None, 443)
                or not host.endswith('.media.tumblr.com')
                or determine_ext(url) not in ('mp4', 'mov', 'webm')
                or not str(media.get('type', '')).startswith('video/')):
            continue
        # 旧视频帖转换为 blocks 后 duration 仍为毫秒；原生 blocks 为秒。
        # 只在明确的布尔格式标记下解释单位，未知时不猜测作品时长。
        duration = None
        if post.get('isBlocksPostFormat') is True:
            duration = float_or_none(block.get('duration'))
        elif post.get('isBlocksPostFormat') is False:
            duration = float_or_none(block.get('duration'), scale=1000)
        poster = next((p.get('url') for p in block.get('poster', []) if isinstance(p, dict) and isinstance(p.get('url'), str)), None)
        videos.append({'url': url, 'ext': determine_ext(url), 'width': int_or_none(media.get('width')),
                       'height': int_or_none(media.get('height')), 'duration': duration,
                       'thumbnail': poster})
    return videos


class LocalTumblrPublicIE(InfoExtractor):
    IE_NAME = 'local:tumblr-public'
    IE_DESC = 'Tumblr 官方公开页面原生视频'
    _VALID_URL = r'https?://(?:(?P<sub>[a-zA-Z\d-]+)\.tumblr\.com/(?:post|video)|(?:www\.)?tumblr\.com/(?P<blog>[a-zA-Z\d-]+))/(?P<id>\d+)(?:[/?#]|$)'

    def _real_extract(self, url):
        matched = self._match_valid_url(url)
        blog, post_id = matched.group('blog') or matched.group('sub'), matched.group('id')
        canonical = f'https://www.tumblr.com/{blog}/{post_id}'
        webpage, response = self._download_webpage_handle(canonical, post_id, impersonate=True)
        if '/login_required/' in response.url or '/safe-mode' in response.url:
            raise ExtractorError('此 Tumblr 作品未公开展示给匿名访问者；本次未取得视频。', expected=True)
        post = tumblr_public_post(webpage, blog, post_id)
        content = post.get('content') or []
        videos = [block for block in content if isinstance(block, dict) and block.get('type') == 'video'] if isinstance(content, list) else []
        if len(videos) > 1:
            # noplaylist 不能阻止 yt-dlp 按 playlistend 截断；混合外部嵌入也不能只取预告。
            raise ExtractorError('此 Tumblr 帖子包含多个视频。当前仅支持单视频帖子，未下载部分内容。', expected=True)
        native = tumblr_native_videos(post)
        if not native:
            # 保留既有解析器对外部嵌入与音频的能力，不把这些计为原生视频路线。
            return self.url_result(url, ie='Tumblr', video_id=post_id)
        entries = []
        for index, item in enumerate(native, 1):
            entries.append({'id': post_id if len(native) == 1 else f'{post_id}-{index}',
                            'title': post.get('summary') or f'Tumblr 视频 {post_id}',
                            'uploader_id': blog, 'webpage_url': canonical,
                            'timestamp': int_or_none(post.get('timestamp')),
                            'http_headers': {'Referer': canonical}, **item})
        return entries[0]


_REDDIT_VISUAL = r'DASH_(?:[0-9]{2,4}\.mp4|[0-9]+(?:_[0-9]+)?_[KM])'
_REDDIT_PATH = re.compile(r'/(?P<id>[a-zA-Z0-9]+)(?:/(?P<part>DASHPlaylist\.mpd|HLSPlaylist\.m3u8|' + _REDDIT_VISUAL + r')?)?')


def reddit_media(url):
    """只接受官方媒体网址或明确包含该网址的 Reddit 分享页，不推导帖子与媒体的映射。"""
    try:
        p = urlsplit(url)
        wrapper = p.netloc in ('www.reddit.com', 'reddit.com') and p.path in ('/media', '/media/')
        if wrapper:
            targets = parse_qs(p.query, keep_blank_values=True, max_num_fields=24).get('url', [])
            if len(targets) != 1 or p.scheme != 'https':
                return None
            p = urlsplit(targets[0])
        if p.scheme not in ('https','http') or p.netloc != 'v.redd.it':
            return None
        m = _REDDIT_PATH.fullmatch(p.path)
        if not m:
            return None
        if m['part'] and p.query and p.query != 'source=fallback':
            return None  # 不重新解释带额外访问条件的文件链接
        return m['id'], m['part']
    except ValueError:
        return None


class LocalRedditMediaIE(InfoExtractor):
    IE_NAME = 'local:reddit-media'
    IE_DESC = 'Reddit 官方 v.redd.it 媒体直链（不代表帖子链接已恢复）'
    _VALID_URL = r'https?://v\.redd\.it/(?P<id>[a-zA-Z0-9]+)(?:/|[?#]|$)'

    @classmethod
    def suitable(cls, url):
        return reddit_media(url) is not None

    def _real_extract(self, url):
        media_id, part = reddit_media(url)
        base = f'https://v.redd.it/{media_id}/'
        mpd_url = base + 'DASHPlaylist.mpd'
        document = self._download_xml(mpd_url, media_id, fatal=False, impersonate=True)
        formats, subtitles, duration = [], {}, None
        if document is not None:
            if document.get('type') == 'dynamic':
                raise ExtractorError('此 Reddit 媒体为直播，本地版暂不支持直播录制。', expected=True)
            if any(n.tag.split('}')[-1] == 'ContentProtection' for n in document.iter()):
                raise ExtractorError('这条 Reddit 媒体包含受保护轨道，已停止处理。', expected=True)
            formats, subtitles = self._parse_mpd_formats_and_subtitles(
                document, mpd_id='dash', mpd_base_url=base, mpd_url=mpd_url)
            duration = parse_duration(document.get('mediaPresentationDuration'))
        if part and part.startswith('DASH_'):
            # 只有清单确实列出这个视频文件时才能关联同作品音频。拒绝混入跨站或跨作品轨道。
            tracks = []
            for f in formats:
                p = urlsplit(f.get('url') or '')
                if (p.scheme == 'https' and p.netloc == 'v.redd.it'
                        and re.fullmatch('/'+media_id+r'/[A-Za-z0-9_.-]+',p.path)
                        and not f.get('has_drm') and not f.get('fragments')):
                    tracks.append(f)
            if not any(f.get('vcodec') != 'none' and urlsplit(f['url']).path == '/'+media_id+'/'+part
                       for f in tracks):
                raise ExtractorError('Reddit 的公开清单未列出这条画面轨道，无法核对配音。若只需原视频文件，请用“文件直链”。', expected=True)
            formats = tracks
        if not formats:
            formats, subtitles = self._extract_m3u8_formats_and_subtitles(
                base + 'HLSPlaylist.m3u8', media_id, 'mp4', m3u8_id='hls', fatal=False)
        if not formats:
            raise ExtractorError('此 Reddit 媒体直链未返回可读取的公开视频。', expected=True)
        return {'id': media_id, 'title': f'Reddit 视频 {media_id}', 'duration': duration,
                'formats': formats, 'subtitles': subtitles, 'webpage_url': url}


def register_overseas_secondary_069(ydl):
    ydl.add_info_extractor(LocalTumblrPublicIE(ydl))
    ydl.add_info_extractor(LocalRedditMediaIE(ydl))
