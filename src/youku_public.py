"""优酷国内公开单片。验证官网作品、正常播放的媒体和每个分片的编号与片长。"""
import math
import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.common import InfoExtractor

from browser_observation import observe_with_edge
from publisher_editions import _fail, work_id


ERRORS = {
    'missing_edge': '优酷公开播放需要 Microsoft Edge，请安装后再试。',
    'login_required': '优酷当前要求登录后观看这条作品，未取得公开正片。',
    'captcha_required': '优酷当前要求人工验证，未取得公开正片。',
    'protected_media': '优酷播放器报告受保护的媒体，无法按普通公开文件保存。',
    'playback_restricted': '优酷当前限制这条作品的公开播放，请核对作品是否对访客开放。',
    'rate_limited': '优酷当前限制访问频率，请稍后再试。',
    'work_mismatch': '优酷页面、播放器和分片的作品编号或时长不一致，已停止保存。',
    'no_media': '优酷没有提供可核实的完整公开正片。请确认访客能正常播放这条作品。',
    'connection_error': '连接优酷公开播放器失败，请检查网络。',
}


def reject(code):
    if code not in ERRORS:
        code = 'no_media'
    _fail(code, ERRORS[code])


def matches(url, ident, *, segment=False):
    if not isinstance(url, str) or re.search(r'[\s\\\x00-\x1f]', url):
        return False
    try:
        parts = urlsplit(url)
        ids = parse_qs(parts.query, keep_blank_values=True, max_num_fields=128).get('vid', [])
    except ValueError:
        return False
    if parts.fragment or len(ids) != 1 or ids[0].rstrip('=') != ident.rstrip('='):
        return False
    if segment:
        return (parts.scheme in ('http', 'https') and parts.netloc == 'vali-ugc.cp31.ott.cibntv.net'
                and parts.path.endswith('.ts'))
    return parts.scheme == 'https' and parts.netloc == 'pl-ali.youku.com' and parts.path == '/playlist/m3u8'


def checked_playlist(record, ident, expected):
    if not matches(record.get('url'), ident):
        reject('work_mismatch')
    raw = record.get('playlist')
    if not isinstance(raw, str) or len(raw) > 800000:
        reject('no_media')
    lines = [s.strip() for s in raw.splitlines() if s.strip()]
    if not lines or lines[0] != '#EXTM3U' or lines[-1] != '#EXT-X-ENDLIST':
        reject('no_media')
    seconds = 0
    seen = set()
    pending = False
    for i, line in enumerate(lines[1:-1], 1):
        if line.startswith(('#EXT-X-KEY', '#EXT-X-SESSION-KEY')):
            reject('protected_media')
        if line.startswith('#EXTINF:'):
            item = re.fullmatch(r'#EXTINF:(\d+(?:\.\d+)?),', line)
            if pending or not item or not 0 < float(item[1]) <= 120:
                reject('no_media')
            seconds += float(item[1])
            pending = True
        elif line.startswith('#'):
            if not re.fullmatch(r'#EXT-X-(?:VERSION|TARGETDURATION|MEDIA-SEQUENCE):\d+', line):
                reject('no_media')
        else:
            if not pending or not matches(line, ident, segment=True):
                reject('work_mismatch')
            secure = re.sub(r'^http:', 'https:', line)
            if secure in seen:
                reject('work_mismatch')
            seen.add(secure)
            lines[i] = secure
            pending = False
    if not seen or pending or abs(seconds - expected) >= 1:
        reject('work_mismatch')
    return '\n'.join(lines) + '\n'


def public_info(url, record):
    if record.get('error'):
        reject(record['error'])
    ident = work_id(url)
    if not ident or record.get('id') != ident or not isinstance(record.get('title'), str) or not record['title'].strip():
        reject('work_mismatch')
    expected, actual = record.get('expected'), record.get('duration')
    if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in (expected, actual)) or abs(actual-expected) >= 1:
        reject('work_mismatch')
    if not all(type(record.get(k)) is int and record[k] > 0 for k in ('width','height')):
        reject('no_media')
    playlist = checked_playlist(record, ident, expected)
    return {
        'id': ident, 'title': record['title'].strip(), 'duration': expected, 'webpage_url': url,
        '_local_public_route': 'youku_public_player', '_local_source_video_id': ident,
        '_local_duration_validation': 'strict_bidirectional', '_local_expected_duration': expected,
        '_local_duration_tolerance_seconds': 1,
        'formats': [{'url': record['url'], 'ext': 'mp4', 'format_id': 'public',
                     'width': record['width'], 'height': record['height'],
                     'protocol': 'm3u8_native', 'hls_media_playlist_data': playlist}],
        'http_headers': {'Referer': url},
    }


class YoukuPublicIE(InfoExtractor):
    IE_NAME = '优酷国内公开单片'
    _VALID_URL = r'https?://v\.youku\.com/v_show/id_(?P<id>X[A-Za-z0-9_-]{5,48}(?:=|%3[Dd]){0,2})\.html(?:[?#]|$)'

    def __init__(self, ydl, ctx):
        super().__init__(ydl)
        self.ctx = ctx

    def _real_extract(self, url):
        ident = work_id(url)
        if not ident:
            reject('work_mismatch')
        page = f'https://v.youku.com/v_show/id_{ident}.html'
        self.ctx.progress(0, '正在等待优酷公开播放器播放正片，并核对作品编号和片长')
        result = observe_with_edge('youku_public.cjs', page, self.ctx, self.get_param('proxy') == '', timeout=120)
        return public_info(page, result)
