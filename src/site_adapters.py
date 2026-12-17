"""本地站点适配；公开分享页与 yt-dlp 共用会话、进度和下载管线。"""
import html
import json
import re
from urllib.parse import urlsplit, urljoin, parse_qs
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.extractor.xiaohongshu import XiaoHongShuIE
from yt_dlp.utils import ExtractorError, traverse_obj, url_or_none

MOBILE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1'

def objects(value):
    pending = [value]
    count = 0
    while pending and count < 100000:
        item = pending.pop(); count += 1
        if isinstance(item, dict):
            yield item
            pending.extend(item.values())
        elif isinstance(item, list): pending.extend(item)

def embedded_state(page, marker):
    match = re.search(marker, page)
    if not match: return {}
    try: return json.JSONDecoder().raw_decode(page[match.end():].lstrip())[0]
    except (ValueError, RecursionError): return {}

def kuaishou_info(page, source_url, expected_id=None):
    state = embedded_state(page, r'window\.(?:INIT_STATE|__APOLLO_STATE__)\s*=\s*')
    candidates = []
    for photo in objects(state):
        if not photo.get('mainMvUrls'): continue
        formats = []
        manifest = photo.get('manifest') or {}
        if isinstance(manifest, str):
            try: manifest = json.loads(manifest)
            except ValueError: manifest = {}
        for stream in objects(manifest):
            u = url_or_none(stream.get('url'))
            if not u or not stream.get('videoCodec'): continue
            if expected_id and not parse_qs(urlsplit(u).query).get('clientCacheKey', [''])[0].startswith(expected_id + '_'): continue
            formats.append({'url': u, 'format_id': str(stream.get('id', len(formats))), 'ext': 'mp4',
                            'width': stream.get('width'), 'height': stream.get('height'),
                            'fps': stream.get('frameRate'), 'tbr': stream.get('avgBitrate'),
                            'vcodec': {'avc': 'h264', 'hevc': 'hevc'}.get(stream.get('videoCodec'), stream.get('videoCodec'))})
        if not formats:
            for item in photo.get('mainMvUrls', []):
                u = url_or_none(item.get('url'))
                if not u: continue
                if expected_id and not parse_qs(urlsplit(u).query).get('clientCacheKey', [''])[0].startswith(expected_id + '_'): continue
                formats.append({'url': u, 'ext': 'mp4', 'format_id': str(len(formats)),
                                'width': photo.get('width'), 'height': photo.get('height')})
        if formats:
            candidates.append({'id': expected_id or str(photo.get('photoId')), 'title': photo.get('caption') or '快手视频',
                               'uploader': photo.get('userName'), 'duration': (photo.get('duration') or 0) / 1000,
                               'formats': formats, 'webpage_url': source_url,
                               'http_headers': {'User-Agent': MOBILE_UA, 'Referer': 'https://m.gifshow.com/'}})
    if len(candidates) != 1:
        raise ExtractorError('公开分享页未返回唯一的目标视频。请检查是否为完整单条视频链接；本次不会将推荐视频当作下载结果。', expected=True)
    return candidates[0]

class LocalKuaishouIE(InfoExtractor):
    IE_NAME = '本地快手分享页'
    _VALID_URL = r'https?://(?:(?:www|v)\.)?kuaishou\.com/(?:short-video/|f/)?(?P<id>[\w-]+)|https?://m\.gifshow\.com/fw/photo/(?P<photo>[\w-]+)'
    def _real_extract(self, url):
        ident = self._match_valid_url(url).groupdict()
        display_id = ident.get('id') or ident.get('photo')
        page, handle = self._download_webpage_handle(url, display_id, headers={'User-Agent': MOBILE_UA})
        expected = re.search(r'/(?:short-video|fw/photo)/([\w-]+)', url)
        expected = expected or re.search(r'/(?:short-video|fw/photo)/([\w-]+)', handle.url)
        try:
            return kuaishou_info(page, url, expected[1] if expected else None)
        except ExtractorError:
            # 电脑版有时只返回 result=2；官方移动页仍按同一作品编号公开播放。
            # 只对已确认的单条编号尝试一次，继续使用严格媒体身份核对。
            if not expected or urlsplit(handle.url).hostname=='m.gifshow.com':raise
            mobile='https://m.gifshow.com/fw/photo/'+expected[1]
            fallback=self._download_webpage(mobile,expected[1],headers={'User-Agent':MOBILE_UA})
            return kuaishou_info(fallback,url,expected[1])

class LocalDouyinIE(InfoExtractor):
    IE_NAME = '本地抖音分享页'
    _VALID_URL = r'https?://(?:(?:(?:www|v|m)\.)?douyin\.com|(?:www\.)?iesdouyin\.com)/(?P<id>[^#]+)'
    def _real_extract(self, url):
        from douyin_links import work_id, redirected_id
        ident = work_id(url)
        if not ident and urlsplit(url).hostname=='v.douyin.com':
            _, handle = self._download_webpage_handle(url, 'share', headers={'User-Agent': MOBILE_UA})
            ident = redirected_id(url,handle.url)
        if ident:
            page = self._download_webpage('https://www.iesdouyin.com/share/video/' + ident + '/', ident,
                                          headers={'User-Agent': MOBILE_UA}, fatal=False) or ''
            state = embedded_state(page, r'window\._ROUTER_DATA\s*=\s*')
            for item in objects(state):
                if str(item.get('aweme_id')) != ident or not isinstance(item.get('video'), dict): continue
                video = item['video']; formats = []
                for address in objects(video):
                    for u in address.get('url_list', []):
                        if url_or_none(u) and ('/play' in u or '.mp4' in u):
                            formats.append({'url': u, 'ext': 'mp4', 'format_id': str(len(formats))})
                if formats:
                    return {'id': ident, 'title': item.get('desc') or '抖音视频', 'formats': formats,
                            'http_headers': {'User-Agent': MOBILE_UA}, 'webpage_url': url}
            # 专用分享页未取得结果时，保留原有解析器及用户会话机会。
            return self.url_result('https://www.douyin.com/video/' + ident, ie='Douyin')
        raise ExtractorError('未识别到抖音视频编号，请复制单条作品的完整分享链接。', expected=True)

def xhs_note_id(final_url, expected=None):
    """识别站方实际送达的页面，避免把登录页、错误页或推荐笔记当作原作品。"""
    parsed = urlsplit(final_url)
    if parsed.scheme not in ('http', 'https') or parsed.hostname != 'www.xiaohongshu.com' or parsed.netloc != parsed.hostname:
        raise ExtractorError('小红书分享未送达官方作品页，请复制单条笔记的完整分享链接。', expected=True)
    path = parsed.path.rstrip('/')
    if path == '/login' or path.startswith('/login/'):
        raise ExtractorError('小红书将这条链接转到了登录页。当前会话无法读取这篇笔记。', expected=True)
    if path == '/404' or path.startswith('/404/'):
        raise ExtractorError('小红书显示“你访问的页面不见了”。请在原笔记中重新复制分享链接。', expected=True)
    match = re.fullmatch(r'/(?:explore|discovery/item)/([0-9a-f]+)', path)
    if not match:
        raise ExtractorError('该地址没有打开单条小红书笔记。请在具体视频的分享菜单中复制链接。', expected=True)
    note_id = match.group(1)
    if expected is not None and note_id != expected:
        raise ExtractorError('小红书跳转到了另一篇笔记，已停止下载。', expected=True)
    return note_id


class LocalXHSNoteIE(XiaoHongShuIE):
    IE_NAME = '小红书视频笔记'

    def _download_webpage(self, url_or_request, video_id, *args, **kwargs):
        # 上游在解析单条笔记时通过此入口取 HTML。使用同一个响应核对跳转并保留上游的全部格式。
        if not isinstance(url_or_request, str) or not self.suitable(url_or_request):
            return super()._download_webpage(url_or_request, video_id, *args, **kwargs)
        page, response = self._download_webpage_handle(url_or_request, video_id, *args, **kwargs)
        xhs_note_id(response.url, expected=video_id)
        return page

    def _real_extract(self, url):
        info = super()._real_extract(url)
        if not info.get('formats'):
            raise ExtractorError('小红书公开页没有提供这篇笔记的视频。请确认分享的是可播放的视频笔记。', expected=True)
        if not (info.get('title') or '').strip():
            description = (info.get('description') or '').strip()
            first_line = description.splitlines()[0] if description else ''
            title = re.split(r'#', first_line, maxsplit=1)[0].strip()
            info['title'] = title[:120] or '小红书视频 ' + info['id']
        durations = [f['duration'] for f in info['formats'] if isinstance(f.get('duration'), (int, float)) and f['duration'] > 0]
        if durations and max(durations) - min(durations) <= 2:
            info.update(duration=max(durations), _local_duration_validation='strict_bidirectional',
                        _local_expected_duration=max(durations), _local_duration_tolerance_seconds=2)
        return info


class LocalXHSShortLinkIE(InfoExtractor):
    IE_NAME='本地小红书分享链接'
    _VALID_URL=r'https?://(?:www\.)?xhslink\.com/(?P<id>[^?#]+)'
    def _real_extract(self,url):
        display_id=self._match_id(url)
        _,handle=self._download_webpage_handle(url,display_id)
        final=handle.url
        xhs_note_id(final)
        # 保留来源页面给出的全部查询参数，包括公开分享凭据 xsec_token。
        return self.url_result(final,ie=LocalXHSNoteIE.ie_key())

from media_choices import LocalHuluPressIE

class LocalYizhiboNetIE(InfoExtractor):
    """读取 yizhibo.net 文章指定的播放器，单独标明来源域名。"""
    IE_NAME='yizhibo.net 文章嵌入视频'
    _VALID_URL=r'https?://(?:www\.)?yizhibo\.net/video/(?P<id>[^?#]+)(?:[?#].*)?'
    _EMBED_HOSTS=('yizhibo.net','v.qq.com','ixigua.com','vzan.com')
    def _real_extract(self,url):
        ident=self._match_id(url)
        page=self._download_webpage(url,ident)
        title_match=re.search(r'<h1\b[^>]*>(.*?)</h1>',page,re.I|re.S)
        title=re.sub(r'<[^>]+>',' ',html.unescape(title_match.group(1))).strip() if title_match else 'yizhibo.net 文章视频'
        # Limit extraction to the designated player container; do not scan related-video cards.
        player=re.search(r'<div\b[^>]*class=["\'][^"\']*\bembed-responsive\b[^"\']*["\'][\s\S]{0,6000}?</div>',page,re.I)
        if not player:
            raise ExtractorError('yizhibo.net 文章没有提供主播放器。',expected=True)
        frame=re.search(r'<iframe\b[^>]*\bsrc=["\']([^"\']+)',player.group(0),re.I)
        source=html.unescape(frame.group(1)).strip() if frame else ''
        if not source:
            raise ExtractorError('yizhibo.net 文章的主播放器没有公开媒体地址。',expected=True)
        target=urljoin(url,source);parsed=urlsplit(target)
        host=(parsed.hostname or '').lower()
        if parsed.scheme not in ('http','https') or parsed.username or parsed.password or parsed.port:
            raise ExtractorError('yizhibo.net 文章返回了无效播放器地址。',expected=True)
        if not any(host==domain or host.endswith('.'+domain) for domain in self._EMBED_HOSTS):
            raise ExtractorError('暂不支持这篇 yizhibo.net 文章内嵌的播放器。',expected=True)
        if host=='v.qq.com' and parsed.path=='/txp/iframe/player.html':
            video_id=parse_qs(parsed.query).get('vid',[''])[0]
            if not re.fullmatch(r'[A-Za-z0-9_-]{6,32}',video_id):
                raise ExtractorError('yizhibo.net 文章内嵌的腾讯视频缺少有效作品编号。',expected=True)
            target='https://v.qq.com/x/page/'+video_id+'.html'
        return self.url_result(target,video_title=title,url_transparent=True)

def register_adapters(ydl,ctx=None):
    from huajiao_video import LocalHuajiaoVideoIE
    ydl.add_info_extractor(LocalHuajiaoVideoIE(ydl))
    from tencent_news_public import TencentNewsPublicIE, TencentNewsChannelIE
    ydl.add_info_extractor(TencentNewsPublicIE(ydl,ctx))
    ydl.add_info_extractor(TencentNewsChannelIE(ydl,ctx))
    from youku_trailer import YoukuInternationalTrailerIE
    ydl.add_info_extractor(YoukuInternationalTrailerIE(ydl,ctx))
    from vk_live_clip import LocalVKLiveClipIE
    ydl.add_info_extractor(LocalVKLiveClipIE(ydl))
    from awards_public import LocalAnimeAwardsIE
    ydl.add_info_extractor(LocalAnimeAwardsIE(ydl,ctx))
    from trek_public import LocalStarTrekIE
    ydl.add_info_extractor(LocalStarTrekIE(ydl))
    from kuai_video import LocalKuaiVideoIE
    ydl.add_info_extractor(LocalKuaiVideoIE(ydl))
    from disney_video import DisneyVideoTrailerIE
    ydl.add_info_extractor(DisneyVideoTrailerIE(ydl))
    from disney_press import DisneyPressTrailerIE
    ydl.add_info_extractor(DisneyPressTrailerIE(ydl,ctx))
    from prime_public import PrimePublicTrailerIE
    ydl.add_info_extractor(PrimePublicTrailerIE(ydl,ctx))
    from netflix_public import NetflixTudumPublicIE
    ydl.add_info_extractor(NetflixTudumPublicIE(ydl,ctx))
    from public_remaining_0610 import register_public_remaining
    register_public_remaining(ydl,ctx)
    from ixigua_public_069 import register_ixigua_public_069
    register_ixigua_public_069(ydl,ctx)
    from china_playback_069 import register_china_playback
    register_china_playback(ydl,ctx)
    from china_secondary_069 import register_china_secondary_069
    register_china_secondary_069(ydl)
    from rumble_shorts_069 import register_rumble_shorts_069
    register_rumble_shorts_069(ydl)
    from overseas_secondary_069 import register_overseas_secondary_069
    register_overseas_secondary_069(ydl)
    from international_068 import register_international
    register_international(ydl)
    from china_public_068 import register_china_public_068
    register_china_public_068(ydl)
    from news_compat_068 import register_news_compat
    register_news_compat(ydl)
    from china_streaming_068 import register_china_streaming
    register_china_streaming(ydl)
    from overseas_public_068 import register_overseas_public_068
    register_overseas_public_068(ydl)
    from haokan_adapter import LocalHaokanIE
    ydl.add_info_extractor(LocalKuaishouIE(ydl))
    ydl.add_info_extractor(LocalDouyinIE(ydl))
    ydl.add_info_extractor(LocalXHSShortLinkIE(ydl))
    ydl.add_info_extractor(LocalXHSNoteIE(ydl))
    ydl.add_info_extractor(LocalHuluPressIE(ydl))
    ydl.add_info_extractor(LocalYizhiboNetIE(ydl))
    ydl.add_info_extractor(LocalHaokanIE(ydl))
    from news_adapters import register_news
    register_news(ydl)
    ydl.add_default_info_extractors()
