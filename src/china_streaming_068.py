"""国内公开播放器适配；只使用第一方匿名响应，不依赖代解析服务。"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import uuid
from urllib.parse import quote, urlsplit, urljoin

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, int_or_none, url_or_none


def iqiyi_tvid(display_id: str) -> str:
    """官网 patchToID 的 URL 编号映射；避免把 Referer 默认内容当作目标。"""
    if not re.fullmatch('[a-z0-9]{1,14}', display_id):
        raise ExtractorError('爱奇艺视频链接编号无效。', expected=True)
    value = int(display_id, 36) ^ 0x75706971676C
    if value < 900000:
        value = 100 * (value + 900000)
    return str(value)


def iqiyi_public_payload(response: dict, expected_id: str) -> tuple[dict, dict]:
    """解析官方播放器 ev 的字符编码，保留目标身份与付费边界检查。"""
    if str(response.get('tvid') or response.get('tvId')) != str(expected_id):
        raise ExtractorError('爱奇艺返回的视频编号与输入不一致，已停止下载。', expected=True)
    meta = response.get('videoInfo') or {}
    if not isinstance(meta, dict):
        raise ExtractorError('爱奇艺未返回有效的视频信息。', expected=True)
    if meta.get('isLock') or meta.get('payMark') not in (0, '0'):
        raise ExtractorError('该爱奇艺内容需要订阅或授权，当前公开下载路线不适用。', expected=True)
    if meta.get('downloadAllowed') is False:
        raise ExtractorError('爱奇艺未允许该内容通过此公开路线下载。', expected=True)
    if response.get('offline') or meta.get('effective') is False:
        raise ExtractorError('该爱奇艺视频已下架或暂时不可用。', expected=True)
    encoded = response.get('ev')
    if not isinstance(encoded, str) or not encoded:
        raise ExtractorError('爱奇艺公开播放器未返回可用媒体信息。', expected=True)
    try:
        decoded = json.loads(''.join(chr(ord(c) ^ 90) for c in encoded))
        data = decoded['data']
    except (ValueError, KeyError, TypeError) as exc:
        raise ExtractorError('爱奇艺播放器数据格式已变化，请更新解析组件。', expected=True) from exc
    if str(data.get('tvid')) != str(expected_id):
        raise ExtractorError('爱奇艺媒体信息与目标视频不一致，已停止下载。', expected=True)
    return meta, data


def iqiyi_clear_playlist(playlist: str) -> str | None:
    """仅接收完整的普通媒体清单；不生成密钥或修改授权参数。"""
    if not isinstance(playlist, str) or not playlist.startswith('#EXTM3U'):
        return None
    if '#EXT-X-ENDLIST' not in playlist or '#EXT-X-STREAM-INF' in playlist:
        return None
    if any('#EXT-X-KEY' in line and 'METHOD=NONE' not in line for line in playlist.splitlines()):
        return None
    urls = [line.strip() for line in playlist.splitlines() if line.strip() and not line.startswith('#')]
    if not urls or any(not url_or_none(url) or urlsplit(url).scheme not in ('http', 'https') for url in urls):
        return None
    return 'data:application/vnd.apple.mpegurl;base64,' + base64.b64encode(playlist.encode()).decode('ascii')


class LocalIQiyiPublicIE(InfoExtractor):
    IE_NAME = '爱奇艺公开播放器'
    _VALID_URL = r'https?://(?:[\w-]+\.)?iqiyi\.com/v_(?P<id>[\w]+)\.html(?:[?#].*)?$'
    _API = 'https://mesh.if.iqiyi.com/player/lw/lwplay/accelerator.js'

    def _real_extract(self, url):
        display_id = self._match_id(url)
        headers = {'Referer': url}
        tvid = iqiyi_tvid(display_id)
        response = self._download_json(self._API, tvid, query={
            'tvid': tvid, 'ad_cid': '', 'disableDRM': 'false', 'cpt': 0,
            'apiVer': 3, 'format': 'json', 'timestamp': int(time.time() * 1000),
        }, headers=headers)
        meta, data = iqiyi_public_payload(response, tvid)
        formats = []
        durations = []
        for video in (data.get('program') or {}).get('video') or []:
            if not isinstance(video, dict):
                continue
            bid = str(video.get('bid') or len(formats))
            resolution = re.fullmatch(r'(\d+)x(\d+)', str(video.get('scrsz') or ''))
            common = {'format_id': 'public-' + bid,
                      'width': int(resolution[1]) if resolution else None,
                      'height': int(resolution[2]) if resolution else None,
                      'fps': int_or_none(video.get('fr')),
                      'http_headers': headers}
            playlist = iqiyi_clear_playlist(video.get('m3u8'))
            if playlist:
                formats.append({**common, 'url': playlist, 'ext': 'mp4', 'protocol': 'm3u8_native'})
                durations.append(video.get('duration'))
                continue
            # 老公开片花的文件是普通 FLV；drmType=1 在实际响应中同样出现，
            # 不能把字段名当作加密证据。只接收完整、单文件、非付费 f4v 输出。
            parts = video.get('fs') or []
            direct = ((video.get('play') or {}).get('f4v') or {}).get('l')
            if video.get('ff') == 'f4v' and len(parts) == 1 and url_or_none(direct):
                formats.append({**common, 'url': direct, 'ext': 'flv',
                                'filesize': int_or_none(video.get('vsize'))})
                durations.append(video.get('duration'))
        if not formats:
            raise ExtractorError('该爱奇艺视频未提供已支持的完整公开媒体格式；未将试看片段作为完整下载。', expected=True)
        return {'id': tvid, 'display_id': display_id, 'title': meta.get('title') or '爱奇艺视频',
                'thumbnail': url_or_none(meta.get('imageUrl')), 'formats': formats,
                'duration': max((float(d) for d in durations if isinstance(d, (int, float)) and d > 0), default=None),
                'webpage_url': url, 'http_headers': headers}


def register_china_streaming(ydl):
    ydl.add_info_extractor(LocalIQiyiPublicIE(ydl))
    ydl.add_info_extractor(LocalHongguoPublicIE(ydl))
    ydl.add_info_extractor(Local1905PublicIE(ydl))


def hongguo_public_info(page: str, series_id: str, video_id: str | None, source_url: str) -> dict:
    """选取当前单集的公开 SEO 媒体，禁止推荐内容或全集推断替代目标。"""
    marker = re.search(r'(?<![\w.])_ROUTER_DATA\s*=\s*\{', page)
    if not marker:
        raise ExtractorError('红果页面未返回单集信息，请使用官网的单集播放链接。', expected=True)
    try:
        state = json.JSONDecoder().raw_decode(page[marker.end()-1:])[0]
    except ValueError as exc:
        raise ExtractorError('红果页面格式已变化，暂时无法识别。', expected=True) from exc
    candidates = [item for item in (state.get('loaderData') or {}).values()
                  if isinstance(item, dict) and isinstance(item.get('publicVideoSeo'), dict)]
    if len(candidates) != 1:
        raise ExtractorError('红果页面未返回唯一的目标单集，已停止下载。', expected=True)
    item = candidates[0]
    public = item['publicVideoSeo']
    ident = str(public.get('itemId') or '')
    detail = item.get('seriesDetail') or {}
    if (str(public.get('seriesId')) != series_id or str(item.get('series_id')) != series_id
            or str(detail.get('series_id')) != series_id or str(item.get('vid')) != ident
            or (video_id and ident != video_id) or not re.fullmatch(r'\d+', ident)):
        raise ExtractorError('红果返回内容与所选短剧或单集不一致，已停止下载。', expected=True)
    if public.get('available') is not True:
        raise ExtractorError('这一集未在红果官网公开提供下载；当前仅支持官网公开的单集。', expected=True)
    if detail.get('pay_type') not in (0, '0'):
        raise ExtractorError('该红果短剧需要订阅或授权，当前公开下载路线不适用。', expected=True)
    ids = [str(v) for v in detail.get('vid_list') or []]
    accessible = int_or_none(detail.get('accessible_episode_cnt'))
    if ident not in ids or accessible is None or ids.index(ident) >= accessible:
        raise ExtractorError('这一集不在红果官网当前公开的集数范围内。', expected=True)
    episode = ids.index(ident) + 1
    medias = []
    for raw in re.findall(r'<script\b[^>]*type=[\"\x27]application/ld\+json[\"\x27][^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            value = json.loads(raw)
        except ValueError:
            continue
        nodes = value.get('@graph', [value]) if isinstance(value, dict) else value if isinstance(value, list) else []
        for node in nodes:
            if not isinstance(node, dict) or node.get('@type') != 'VideoObject':
                continue
            media = url_or_none(node.get('contentUrl'))
            parsed = urlsplit(media or '')
            if (parsed.scheme == 'https' and parsed.hostname in ('hongguoduanju.com', 'www.hongguoduanju.com')
                    and re.fullmatch(r'/video/public/' + re.escape(ident) + r'/\d+p\.mp4', parsed.path)):
                medias.append((media, node))
    if not medias:
        raise ExtractorError('红果官网未给出该单集的公开媒体地址；不会以推荐视频代替。', expected=True)
    formats = [{'url': url, 'format_id': 'public-' + str(node.get('width') or 'standard'),
                'ext': 'mp4', 'width': int_or_none(node.get('width')), 'height': int_or_none(node.get('height')),
                'format_note': '官网公开单集', 'impersonate': True} for url, node in medias]
    return {'id': ident, 'title': f"{detail.get('series_name') or '红果短剧'} 第{episode}集",
            'series': detail.get('series_name'), 'episode_number': episode,
            'duration': public.get('durationSeconds'), 'formats': formats,
            'thumbnail': url_or_none(public.get('posterUrl')), 'webpage_url': source_url,
            'description': f'官网当前公开 {accessible} 集，共 {len(ids)} 集；本次下载第 {episode} 集。',
            'http_headers': {'Referer': source_url, 'User-Agent': 'Mozilla/5.0'}}


class LocalHongguoPublicIE(InfoExtractor):
    IE_NAME = '红果官网公开单集'
    _VALID_URL = r'https?://(?:www\.)?hongguoduanju\.com/player/(?P<id>\d+)(?:/(?P<vid>\d+))?/?(?:[?#].*)?$'

    def _real_extract(self, url):
        match = self._match_valid_url(url)
        series_id, video_id = match['id'], match['vid']
        # 同一官网在两种 TLS 实现中均观察到偶发握手中断；只重试这一传输错误。
        # HTTP 拒绝、内容权限、格式变化不会以重试掩盖。
        for attempt in range(3):
            try:
                page = self._download_webpage(url, video_id or series_id, impersonate=True)
                break
            except ExtractorError as exc:
                message = str(exc).lower()
                if not any(term in message for term in ('ssl', 'unexpected_eof', 'connection closed abruptly')):
                    raise
                if attempt == 2:
                    raise ExtractorError('红果官网的安全连接连续中断，请稍后重试；尚未开始下载。',
                                         expected=True, cause=exc) from exc
        return hongguo_public_info(page, series_id, video_id, url)


def m1905_public_payload(raw: str, expected_id: str) -> dict:
    """仅接受第一方公开视频接口返回的目标身份与标准清晰度地址。"""
    match = re.fullmatch(r'\s*null\((.*)\)\s*;?\s*', raw, re.S)
    try:
        response = json.loads(match[1] if match else raw)
    except (ValueError, TypeError) as exc:
        raise ExtractorError('1905 公开播放器数据格式已变化。', expected=True) from exc
    if response.get('StatusCode') != 200 or not isinstance(response.get('data'), dict):
        raise ExtractorError('1905 未公开提供该视频的可用媒体。', expected=True)
    data = response['data']
    if str(data.get('videoid')) != str(expected_id):
        raise ExtractorError('1905 返回的视频编号与所选链接不一致，已停止下载。', expected=True)
    host = ((data.get('quality') or {}).get('sd') or {}).get('host') or ''
    sign = ((data.get('sign') or {}).get('sd') or {}).get('sign') or ''
    path = ((data.get('path') or {}).get('sd') or {}).get('path') or ''
    media = host + sign + path
    parsed = urlsplit(media)
    if (parsed.scheme != 'https' or parsed.hostname != 'm3u8.vodfile.m1905.com'
            or not parsed.path.endswith('.m3u8') or not data.get('title')):
        raise ExtractorError('1905 没有返回已支持的第一方公开媒体地址。', expected=True)
    return {'id': str(expected_id), 'title': data['title'], 'url': media}


class Local1905PublicIE(InfoExtractor):
    IE_NAME = '1905公开影视资讯'
    # /vod/ 与 vip 影院属于不同播放/权限边界，不用资讯路线替代。
    _VALID_URL = r'https?://(?:www\.1905\.com/video/play/|m\.1905\.com/video/)(?P<id>\d+)\.shtml(?:[?#].*)?$'

    def _real_extract(self, url):
        ident = self._match_id(url)
        nonce = int(time.time())
        query = {'cid': ident, 'expiretime': nonce + 600, 'nonce': nonce,
                 'page': url, 'playerid': uuid.uuid4().hex[5:20], 'type': 'hls', 'uuid': str(uuid.uuid4())}
        serialized = '&'.join(f'{key}={quote(str(query[key]), safe="")}' for key in sorted(query))
        query['signature'] = hashlib.sha1((serialized + '.dde3d61a0411511d').encode()).hexdigest()
        headers = {'Referer': url}
        raw = self._download_webpage('https://profile.m1905.com/mvod/getVideoinfo.php', ident,
                                     query=query, headers=headers)
        info = m1905_public_payload(raw, ident)
        playlist = self._download_webpage(info['url'], ident, headers=headers)
        # 第一方原样返回的普通 HLS；全部分片完成后才视作下载完成。
        absolute = '\n'.join(urljoin(info['url'], line.strip()) if line.strip() and not line.startswith('#') else line
                             for line in playlist.splitlines())
        inline = iqiyi_clear_playlist(absolute)
        if not inline:
            raise ExtractorError('1905 未提供完整的普通公开媒体清单；当前不支持加密或直播内容。', expected=True)
        duration = sum(float(s) for s in re.findall(r'^#EXTINF:([\d.]+)', playlist, re.M))
        return {'id': ident, 'title': info['title'], 'duration': duration or None,
                'webpage_url': url, 'http_headers': headers,
                'formats': [{'url': inline, 'format_id': 'public-sd', 'ext': 'mp4',
                             'protocol': 'm3u8_native', 'format_note': '官网公开资讯标准清晰度'}]}
