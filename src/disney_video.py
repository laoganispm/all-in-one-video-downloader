"""从 Disney Video 单片页读取主预告所列的普通 MP4。"""
import json
import re
from urllib.parse import urlsplit

from yt_dlp.extractor.common import InfoExtractor

from common import AppError


def _main_trailer(page, expected_id, expected_path):
    # 单片页同时列出大量推荐作品，只有主预告模块能够确定用户请求的作品。
    markers = list(re.finditer(r"""window\[['"]__matterhorn-fitt__['"]\]\s*=\s*(?=\{)""", page))
    if len(markers) != 1:
        raise AppError('没有找到唯一的 Disney 作品页信息，请检查单片链接。')
    try:
        state, _ = json.JSONDecoder().raw_decode(page, markers[0].end())
        home = state['page']['content']['home']
        trailers = [m['module_data']['data'] for m in home['stack'] if m.get('type') == 'trailer']
        if home['status'] != 'ok' or home['pageId'] != expected_id:
            raise AppError('Disney 作品页编号与输入链接不符。')
        if len(trailers) != 1 or not isinstance(trailers[0], list) or len(trailers[0]) != 1:
            raise AppError('页面没有唯一的主预告，请打开具体预告后复制链接。')
        video = trailers[0][0]
        if (video['type'] != 'Video' or video['id'] != expected_id
                or video['content_path'].rstrip('/') != expected_path
                or video['content_url'].rstrip('/') != 'https://video.disney.com' + expected_path
                or not isinstance(video['title'], str) or not video['title'].strip()):
            raise AppError('主预告与分享链接的作品信息不符。')
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as error:
        raise AppError('无法读取完整的 Disney 预告信息，请稍后重试。') from error
    if (video.get('page_status') != 'Live' or video.get('expired') or video.get('restrictions')
            or video.get('allowedCountries') or video.get('drm') or video.get('encrypted')):
        raise AppError('这条预告未确认可以公开播放，请检查发布状态和地区限制。')
    return video


def _plain_mp4_formats(video):
    formats = []
    for entry in video.get('flavors') or []:
        if not isinstance(entry, dict) or entry.get('format') != 'mp4':
            continue
        if entry.get('drm') or entry.get('encrypted') or entry.get('has_drm'):
            continue
        profiles = entry.get('security_profile')
        if not isinstance(profiles, list) or 'progressive' not in profiles:
            continue
        url = entry.get('url')
        if not isinstance(url, str):
            continue
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.netloc != 'mh-kaltura.akamaized.net'
                or not parsed.path.lower().endswith('.mp4')):
            continue
        width, height, rate = (entry.get(k) for k in ('width', 'height', 'bitrate'))
        if not all(type(v) is int and v > 0 for v in (width, height, rate)):
            continue
        formats.append({'url': url, 'ext': 'mp4', 'format_id': f'mp4-{rate}',
                        'width': width, 'height': height, 'tbr': rate})
    if not formats:
        raise AppError('官方页面没有提供可确认的普通 MP4 预告。')
    return formats


class DisneyVideoTrailerIE(InfoExtractor):
    IE_NAME = 'Disney Video 官方预告'
    _VALID_URL = r'https://video\.disney\.com/watch/[a-z0-9-]*trailer[a-z0-9-]*-(?P<id>[a-f0-9]{24})/?(?:[?#].*)?$'

    def _real_extract(self, url):
        ident = self._match_id(url)
        path = urlsplit(url).path.rstrip('/')
        with self._request_webpage(url, ident, note=False) as response:
            target = urlsplit(response.url)
            if target.scheme != 'https' or target.netloc != 'video.disney.com' or target.path.rstrip('/') != path:
                raise AppError('Disney 页面发生跳转，无法确认所请求的作品。')
            if response.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'text/html':
                raise AppError('Disney 预告页面返回了无法识别的内容。')
            limit = 4 * 1024 * 1024
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise AppError('Disney 预告页面超过大小上限。')
        video = _main_trailer(raw.decode('utf-8-sig', errors='replace'), ident, path)
        duration = video.get('duration')
        if type(duration) is not int or duration <= 0:
            raise AppError('官方预告缺少有效时长，无法核对文件完整性。')
        return {'id': ident, 'title': video['title'], 'duration': duration / 1000,
                'formats': _plain_mp4_formats(video), 'webpage_url': url}
