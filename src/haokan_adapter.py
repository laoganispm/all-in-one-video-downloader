"""好看公开页主视频信息读取；独立候选，未直接修改产品源码。"""
import base64
import binascii
import json
import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, int_or_none, float_or_none, url_or_none


class HaokanMissingMediaError(ExtractorError):
    """明确区分成功取得页面、但页面没有返回主视频的情形。"""


def haokan_info(page, source_url):
    parsed = urlsplit(source_url)
    values = parse_qs(parsed.query).get('vid', [])
    if parsed.hostname != 'haokan.baidu.com' or parsed.path != '/v' or len(values) != 1 or not re.fullmatch(r'\d+', values[0]):
        raise ExtractorError('请使用包含唯一视频编号的好看视频作品链接。', expected=True)
    ident = values[0]
    marker = re.search(r'window\.__PRELOADED_STATE__\s*=\s*', page)
    if not marker:
        raise ExtractorError('公开页面未返回主视频数据，可能是链接失效或站点访问受限。', expected=True)
    try:
        state = json.JSONDecoder().raw_decode(page[marker.end():].lstrip())[0]
        if not isinstance(state, dict):
            raise ValueError('主视频状态不是对象')
        meta = state.get('curVideoMeta')
        if state.get('encrypt') == 1:
            encoded = state.get('encrptedVideoMeta')
            if not isinstance(encoded, str) or len(encoded) > 2_000_000:
                raise ValueError('公开元数据长度或类型异常')
            # 来源：官方 videoland-v2.772e25.chunk.js，webpack module 47。
            # 只还原公开页元数据；不执行网站脚本，不解密媒体或生成访问凭据。
            text = base64.b64decode(encoded, validate=True).decode('utf-8')
            key = 'guanghui456'
            # 与 JavaScript charCodeAt/fromCharCode 的 UTF-16 代码单元语义一致。
            units = text.encode('utf-16-le', errors='surrogatepass')
            decoded = bytearray()
            for offset in range(0, len(units), 2):
                unit = int.from_bytes(units[offset:offset + 2], 'little') ^ ord(key[(offset // 2) % len(key)])
                decoded.extend(unit.to_bytes(2, 'little'))
            meta = json.loads(decoded.decode('utf-16-le', errors='surrogatepass'))
    except (ValueError, TypeError, UnicodeError, binascii.Error, RecursionError) as exc:
        raise ExtractorError('好看视频公开元数据格式已变化，本次未能读取播放地址。', expected=True) from exc
    if not isinstance(meta, dict):
        raise HaokanMissingMediaError('来源页面本次未返回这条视频的信息。可能是内容失效或临时响应异常，未取得可下载视频。', expected=True)
    if str(meta.get('id')) != ident:
        raise ExtractorError('页面主视频编号与输入链接不一致，未下载推荐视频。', expected=True)
    if meta.get('is_pay_column') not in (None, False, 0, '0'):
        raise ExtractorError('该页面标记为付费专栏，当前公开下载路线不处理付费内容。', expected=True)
    formats, seen = [], set()
    candidates = list(meta.get('clarityUrl') or [])
    if meta.get('playurl'):
        candidates.append({'url': meta['playurl'], 'key': 'default'})
    for item in candidates:
        if not isinstance(item, dict):
            continue
        address = url_or_none(item.get('url'))
        if not address or address in seen:
            continue
        target = urlsplit(address)
        media_vid = parse_qs(target.query).get('vid')
        if media_vid and media_vid != [ident]:
            continue
        if not target.path.lower().endswith('.mp4'):
            continue
        # 页面字段名称是 H/W，实测竖屏 1024$$576、横屏 1080$$1920。
        dimensions = re.fullmatch(r'(\d+)\$\$(\d+)', str(item.get('vodVideoHW') or ''))
        formats.append({
            'url': address, 'ext': 'mp4', 'format_id': str(item.get('key') or len(formats)),
            'format_note': item.get('title'), 'quality': int_or_none(item.get('rank')),
            'height': int(dimensions[1]) if dimensions else None,
            'width': int(dimensions[2]) if dimensions else None,
            'tbr': float_or_none(item.get('videoBps')),
        })
        seen.add(address)
    if not formats:
        raise ExtractorError('此公开页面没有提供与目标视频一致的 MP4 播放地址。', expected=True)
    return {
        'id': ident, 'title': str(meta.get('title') or f'好看视频 {ident}'),
        'duration': float_or_none(meta.get('duration')), 'thumbnail': url_or_none(meta.get('poster')),
        'formats': formats, 'webpage_url': source_url,
        'http_headers': {'Referer': source_url},
    }


class LocalHaokanIE(InfoExtractor):
    IE_NAME = '本地好看视频公开页'
    _VALID_URL = r'https?://haokan\.baidu\.com/v\?(?:[^#]*&)?vid=(?P<id>\d+)(?:[&#]|$)'

    def _real_extract(self, url):
        ident = self._match_id(url)
        page = self._download_webpage(url, ident)
        try:
            return haokan_info(page, url)
        except HaokanMissingMediaError:
            # 只补读一次相同编号的官方作品页，不改账号、网络设置或媒体访问权限。
            canonical = 'https://haokan.baidu.com/v?vid=' + ident
            page = self._download_webpage(canonical, ident, note='页面未返回视频，正在重新读取')
            return haokan_info(page, url)
