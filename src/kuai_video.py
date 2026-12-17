"""360 影视「小视频」跳转到的快资讯公开单片。页面链接原样传输，内层标识只用于核对。"""
import json
import math
import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.networking.exceptions import RequestError
from yt_dlp.utils import ExtractorError


def reject(message):
    raise ExtractorError(message, expected=True)


def work_id(url):
    """拒绝重复参数、外部域名和非作品标识。禁止把 url 参数用作访问目标。"""
    try:
        p = urlsplit(url)
        if p.scheme != 'https' or p.netloc != 'www.360kuai.com' or p.path != '/pc/detail':
            return None
        source = parse_qs(p.query, keep_blank_values=True, max_num_fields=64).get('url', [])
    except ValueError:
        return None
    if len(source) == 1:
        match = re.fullmatch(r'https?://video\.news\.so\.com/([0-9a-f]{32})', source[0])
        if match:
            return match[1]
    return None


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('重复字段')
    return result


def _url_key(url):
    if not isinstance(url, str) or re.search(r'[\s\\\x00-\x1f]', url):
        return None
    try:
        p = urlsplit(url)
        if (p.scheme == 'https' and p.netloc == 'kzx.360kan.com' and not p.fragment
                and p.path.lower().endswith('.mp4') and not p.path.startswith('//')):
            return p.path
    except ValueError:
        pass
    return None


def extract_work(page, mid):
    blocks = list(re.finditer(r'\bwindow\.__INITIAL_DATA__\s*=\s*(?=\{)', page))
    if len(blocks) != 1:
        reject('快资讯没有返回唯一的作品正文。请重新从 360 影视「小视频」复制完整的单条作品链接。')
    try:
        state, _ = json.JSONDecoder(object_pairs_hook=_unique).raw_decode(page, blocks[0].end())
        story = state['result']['Detail']
        if not isinstance(story, dict) or ('detail' in state and state['detail'] != story):
            raise ValueError('详情不一致')
        if (story.get('rawurl') not in ('http://video.news.so.com/'+mid, 'https://video.news.so.com/'+mid)
                or story.get('type') not in ('zmt:video', 'video') or story.get('del') != 0
                or story.get('redirect') != 0):
            reject('快资讯返回的内容不是这条可用的公开视频，未下载其他作品。请从原栏目重新复制完整链接。')
        for obj in (story, state['result']):
            if any(obj.get(k) for k in ('is_paid','paywall','is_private','is_drm','drm','need_login','preview_only')):
                reject('这条快资讯视频存在播放限制，未下载。')
        videos, play = story['video_data'], story['play']
        if not isinstance(videos, list) or len(videos) != 1:
            reject('这条快资讯页面没有唯一的主视频，已停止下载。')
        video = videos[0]
        duration = float(play['duration'])
        other = float(video['duration'])
        if not (math.isfinite(duration) and duration > 0 and math.isfinite(other) and abs(other-duration) < 0.1):
            raise ValueError('时长不一致')
        title = story['title'].strip()
        if not title:
            raise ValueError('标题为空')
        ref = _url_key(video['play_url'])
        if not ref:
            raise ValueError('来源无效')
        formats = {}
        for key, rank, desc in (('high', 2, '高清'), ('default', 1, '标准'), ('min', 0, '流畅')):
            url = (play.get(key) or {}).get('url')
            path = _url_key(url)
            if not path or path in formats:
                continue
            formats[path] = {'url': url, 'format_id': key, 'ext': 'mp4', 'quality': rank, 'format_note': desc}
        if ref not in formats:
            reject('快资讯的正文与播放器指向不同的视频，已停止下载。')
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError) as exc:
        raise ExtractorError('快资讯缺少可核验的主视频信息，未使用页面中其他媒体。', expected=True) from exc
    return {'id': mid, 'title': title, 'formats': list(formats.values()), 'duration': duration,
            'http_headers': {'Referer': 'https://www.360kuai.com/'},
            '_local_expected_duration': duration, '_local_duration_tolerance_seconds': min(1.5, duration * .1),
            '_local_duration_validation': 'strict_bidirectional'}


def _boxes(data):
    """只读取 MP4 盒头，不依赖文件扩展名、文件大小或“高清”标签猜测尺寸。"""
    pos = 0
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos:pos+4], 'big')
        tag = data[pos+4:pos+8]
        header = 8
        if length == 1:
            header = 16
            length = int.from_bytes(data[pos+8:pos+16], 'big')
        if length < header:
            break
        yield tag, data[pos+header:pos+length] if pos+length <= len(data) else None, pos+length
        pos += length


def dimensions(read_chunk):
    """先看开头，若媒体位于索引前则只在声明的边界再读一次。上限 512 KiB。"""
    offset = 0
    for _ in range(2):
        data = read_chunk(offset)
        if not data:
            return None
        next_offset = None
        for tag, body, end in _boxes(data):
            if tag == b'mdat' and body is None and end < 2**34:
                next_offset = offset + end
            if tag != b'moov' or body is None:
                continue
            sizes = []
            for kind, track, _end in _boxes(body):
                if kind != b'trak' or track is None:
                    continue
                fields = {key: value for key, value, _ in _boxes(track) if value}
                header = fields.get(b'tkhd', b'')
                if len(header) < 84 or not any(
                        key == b'hdlr' and value and value[8:12] == b'vide'
                        for key, value, _ in _boxes(fields.get(b'mdia', b''))):
                    continue
                w, h = (int.from_bytes(header[pos:pos+2], 'big') for pos in (-8, -4))
                if 0 < w <= 16384 and 0 < h <= 16384:
                    sizes.append((w, h))
            return sizes[0] if len(sizes) == 1 else None
        if not next_offset:
            return None
        offset = next_offset
    return None


class LocalKuaiVideoIE(InfoExtractor):
    IE_NAME = 'local:360kuai'
    IE_DESC = '360 影视小视频与快资讯公开单片'
    _VALID_URL = r'https://www\.360kuai\.com/pc/detail\?(?=[^#]*video\.news\.so\.com)[^#]+'

    def _chunk(self, url, mid, offset):
        size = 262144
        try:
            handle = self._request_webpage(url, mid, '核对画面尺寸', fatal=False,
                headers={'Range': f'bytes={offset}-{offset+size-1}', 'Referer':'https://www.360kuai.com/'})
            if not handle:
                return None
            with handle:
                if offset and (handle.status != 206 or
                        not handle.headers.get('Content-Range','').startswith(f'bytes {offset}-')):
                    return None
                return handle.read(size)
        except (RequestError, OSError):
            return None

    def _real_extract(self, url):
        mid = work_id(url)
        if not mid:
            reject('请复制完整的快资讯单条视频链接，保留问号后的参数。')
        page, response = self._download_webpage_handle(url, mid)
        if work_id(response.url) != mid:
            reject('快资讯链接失效或已跳转。请在 360 影视「小视频」中重新复制完整的作品链接。')
        info = extract_work(page, mid)
        # 仅在用户要求严格分辨率上限时核对尺寸。绝不把缺少证据的档位当成低分辨率。
        if self.get_param('xj_height_limit'):
            for fmt in info['formats']:
                size = dimensions(lambda offset: self._chunk(fmt['url'], mid, offset))
                if size:
                    fmt['width'], fmt['height'] = size
            if not any('height' in fmt for fmt in info['formats']):
                reject('无法核对 360 视频的画面尺寸，未按猜测选择画质。可改用“最佳可用清晰度”。')
        return info
