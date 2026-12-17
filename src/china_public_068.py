"""读取国内站点公开页面或官方接口中的目标作品；不读取用户浏览器会话。"""
import hashlib
import re
from urllib.parse import urlsplit, parse_qs

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, extract_attributes, int_or_none, parse_duration, url_or_none
from news_adapters import LocalBtimeIE

DESKTOP_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36'


def jiemian_main_video(page):
    """只读实际主播放器，排除 HTML 注释中的示例播放器和相关推荐。"""
    page = re.sub(r'<!--.*?-->', '', page, flags=re.S)
    players = [extract_attributes(tag) for tag in re.findall(r'<video\b[^>]*>', page, re.I)]
    players = [item for item in players if item.get('id') == 'video-player']
    if len(players) != 1 or not url_or_none(players[0].get('data-url')):
        raise ExtractorError('此页面未提供唯一的主视频播放地址，请使用界面新闻的单条视频链接。', expected=True)
    address = players[0]['data-url']
    if not urlsplit(address).path.lower().endswith('.mp4'):
        raise ExtractorError('该视频使用了尚未支持的播放格式，未下载页面中的其他媒体。', expected=True)
    return players[0]


def tieba_main_video(data, ident):
    thread = data.get('thread') or {}
    if str(thread.get('id')) != ident:
        raise ExtractorError('贴吧接口未返回与链接一致的帖子，未下载推荐内容。', expected=True)
    video = thread.get('video_info') or {}
    formats = []
    seen = set()
    for item in [video] + (video.get('video_desc') or []):
        address = url_or_none(item.get('video_url'))
        if not address or address in seen or not urlsplit(address).path.lower().endswith('.mp4'):
            continue
        seen.add(address)
        formats.append({'url': address, 'ext': 'mp4', 'format_id': str(len(formats)),
                        'width': int_or_none(item.get('video_width')), 'height': int_or_none(item.get('video_height'))})
    if not formats:
        raise ExtractorError('该帖子未提供可公开读取的主视频，可能是图文帖或视频已失效。', expected=True)
    return {'id': ident, 'title': thread.get('title') or f'贴吧视频 {ident}',
            'formats': formats, 'duration': int_or_none(video.get('video_duration')),
            'thumbnail': url_or_none(video.get('thumbnail_url'))}


def guancha_main_video(response, ident):
    data = response.get('data') or {}
    if str(data.get('id')) != ident:
        raise ExtractorError('观察者网未返回与链接一致的视频，未下载其他作品。', expected=True)
    address = url_or_none(data.get('video_url'))
    if not address or not urlsplit(address).path.lower().endswith('.mp4'):
        raise ExtractorError('该作品未提供公开 MP4 播放地址，可能已下架或使用了不支持的播放方式。', expected=True)
    return {'id': ident, 'title': data.get('title') or f'观察者网视频 {ident}',
            'url': address, 'ext': 'mp4', 'duration': parse_duration(data.get('video_time')),
            'thumbnail': url_or_none(data.get('big_pic'))}


class LocalJiemianIE(InfoExtractor):
    IE_NAME = '本地界面新闻视频'
    _VALID_URL = r'https?://(?:www|m)\.jiemian\.com/video/(?P<id>[A-Za-z0-9_-]+)\.html(?:[?#]|$)'

    def _real_extract(self, url):
        ident = self._match_id(url)
        canonical = f'https://www.jiemian.com/video/{ident}.html'
        page = self._download_webpage(canonical, ident)
        player = jiemian_main_video(page)
        return {'id': ident, 'title': self._og_search_title(page, default=None) or self._html_extract_title(page),
                'url': player['data-url'], 'ext': 'mp4', 'thumbnail': url_or_none(player.get('data-poster')),
                'webpage_url': url, 'http_headers': {'Referer': canonical}}


class LocalGuanchaIE(InfoExtractor):
    IE_NAME = '本地观察者网视频'
    _VALID_URL = r'https?://(?:(?:www\.)?guancha\.cn/video/gczvideo/content\.html\?(?:[^#]*?&)?id=(?P<desktop>\d+)|m\.guancha\.cn/api/video/(?P<mobile>\d+)\.shtml)(?:[&#]|$)'

    def _real_extract(self, url):
        match = self._match_valid_url(url)
        ident = match.group('desktop') or match.group('mobile')
        # 来源：官网 content.js 的匿名 GET 请求，不复用账号凭据或生成播放签名。
        response = self._download_json('https://member.guancha.cn/video/content', ident, query={'id': ident},
                                       headers={'Referer': 'https://www.guancha.cn/'})
        info = guancha_main_video(response, ident)
        return {**info, 'webpage_url': url, 'http_headers': {'Referer': 'https://www.guancha.cn/'}}


class LocalTiebaIE(InfoExtractor):
    IE_NAME = '本地百度贴吧视频'
    _VALID_URL = r'https?://tieba\.baidu\.com/p/(?P<id>\d+)(?:[/?#]|$)'

    def _real_extract(self, url):
        ident = self._match_id(url)
        headers = {'User-Agent': DESKTOP_UA, 'Referer': 'https://tieba.baidu.com/'}
        # 当前官方 HTTPS 接口拒绝普通 requests 握手；沿用现有 curl_cffi 浏览器 TLS。
        # 保留用户现有代理设置，不降级为 HTTP，也不切换全局网络。
        token = self._download_json('https://tieba.baidu.com/dc/common/tbs', ident,
                                    headers=headers, impersonate=True).get('tbs')
        if not token:
            raise ExtractorError('贴吧未返回匿名访问所需的临时参数，请稍后重试。', expected=True)
        # 协议字段来源见 analysis/升级-0.6.8/公开路线/tieba-source.txt；
        # 该参数仅用于公开帖子请求，不登录账号，不伪造用户授权。
        query = {'kz': ident, 'pn': '1', 'lz': '0', 'r': '2', 'mark_type': '0', 'back': '0', 'fr': '',
                 'session_request_times': '1', 'tbs': str(token), 'subapp_type': 'pc', '_client_type': '20'}
        body = ''.join(key + '=' + query[key] for key in sorted(query)) + '36770b1f34c9bbf2e7d1a99d2b82fa9e'
        query['sign'] = hashlib.md5(body.encode()).hexdigest()
        response = self._download_json('https://tieba.baidu.com/c/f/pb/page_pc', ident,
                                       query=query, data=b'', headers=headers, impersonate=True)
        info = tieba_main_video(response, ident)
        return {**info, 'webpage_url': url, 'http_headers': headers}


def btime_main_video(response, ident):
    data = response.get('data') or {}
    if str(data.get('gid')) != ident:
        raise ExtractorError('北京时间播放接口返回的作品编号不一致，已停止下载。', expected=True)
    formats = []
    for item in data.get('video_stream') or []:
        address = url_or_none(item.get('stream_url'))
        if address and urlsplit(address).path.lower().endswith('.mp4'):
            formats.append({'url': address, 'ext': 'mp4', 'format_id': str(len(formats)),
                            'format_note': item.get('stream_vbt'), 'tbr': int_or_none(item.get('stream_rate'))})
    if not formats:
        raise ExtractorError('北京时间未返回可读取的主视频文件，请检查作品是否仍可播放。', expected=True)
    return {'id': ident, 'formats': formats, 'duration': parse_duration(data.get('duration'))}


def _btime_desktop_sections(detail, layout):
    design = detail.get('content')
    if not isinstance(design, dict) or not isinstance(layout, dict):
        return []
    ids = design.get('moduleIds')
    if not isinstance(ids, dict) or not ids or layout.get('moduleIds') != ids:
        return []
    sections = []
    for row in layout.get('modules') or []:
        if not isinstance(row, dict) or row.get('type') != 'row':
            continue
        for column in row.get('modules') or []:
            if not isinstance(column, list):
                continue
            for block in column:
                if not isinstance(block, dict) or block.get('type') != 'mod' or block.get('template') not in ('headnews','focus_1','tpbt','lprt'):
                    continue
                data = block.get('data')
                if (isinstance(data, dict) and data.get('pcShow') is True and data.get('moduleId')
                        and data['moduleId'] == ids.get(block.get('id'))):
                    sections.append(data)
    return sections


def btime_topic_clips(detail, ident, layout=None):
    """从专题编辑的栏目提取点播条目，排除直播、图文、广告与推荐。"""
    from media_choices import safe_choice
    parent = 'https://item.btime.com/' + ident
    if detail.get('type') not in ('topic', 'pctopic') or detail.get('gid') != ident or detail.get('item_url') != parent:
        raise ExtractorError('专题网址与页面作品编号不一致。', expected=True)
    rows = {}
    sections = _btime_desktop_sections(detail, layout) if detail['type'] == 'pctopic' else detail.get('lanmuList')
    for section in sections if isinstance(sections, list) else ():
        if not isinstance(section, dict) or not isinstance(section.get('news'), list):
            continue
        for entry in section['news']:
            if not isinstance(entry, dict) or str(entry.get('type')) != '3' or entry.get('is_ad') not in (False, 0, '0'):
                continue
            target, gid = entry.get('url'), entry.get('gid')
            if not safe_choice(parent, target) or target.rsplit('/',1)[-1] != gid:
                continue
            data = entry.get('data')
            title = data.get('title') if isinstance(data, dict) else None
            if not isinstance(title, str) or not title.strip():
                continue
            title = ' '.join(title.split())
            # 同一编号会在头条与栏目中使用不同的编辑标题。以落地页编号去重。
            rows.setdefault(target, title)
    if not rows:
        raise ExtractorError('这个专题没有列出可选的点播节目。', expected=True)
    if len(rows) > 100:
        raise ExtractorError('专题中的视频超过 100 条，请粘贴单条节目链接。', expected=True)
    return rows


class LocalBtimePublic068IE(LocalBtimeIE):
    IE_NAME = '本地北京时间公开播放'

    def _real_extract(self, url):
        ident = self._match_id(url)
        canonical = 'https://item.btime.com/' + ident
        page = self._download_webpage(canonical, ident)
        detail = self._search_json(r'\bpage_data\s*:', page, '新闻正文数据', ident)
        if detail.get('gid') != ident:
            raise ExtractorError('页面文章编号与输入链接不一致，未下载推荐内容。', expected=True)
        if detail.get('type') in ('topic', 'pctopic'):
            from media_choices import choice_result
            if not self.get_param('xj_select'):
                raise ExtractorError('这是北京时间的节目专题。请单独粘贴专题链接，点击“解析信息”，再勾选要保存的节目。', expected=True)
            layout = self._search_json(r'\btopic_data\s*:', page, '专题栏目', ident, default={}) if detail['type'] == 'pctopic' else None
            clips = btime_topic_clips(detail, ident, layout)
            self._downloader.params['playlistend'] = len(clips)
            return self.playlist_result([choice_result(self, address, title) for address, title in clips.items()],
                                        ident, detail.get('title') or '北京时间节目专题')
        if detail.get('type') != 'video':
            return super()._real_extract(url)
        query = parse_qs(urlsplit(detail.get('app_url') or '').query)
        if query.get('video_id') != [ident] or query.get('video_type') != ['3']:
            raise ExtractorError('此北京时间作品未提供受支持的公开点播参数。', expected=True)
        # 官网 global_libs_bundle.js 的 VideoPlay.onPlay：获取本次播放的有效地址。
        response = self._download_json('https://app.api.btime.com/video/play', ident,
                                       query={'from': 'pc', 'id': ident, 'type_id': '3'},
                                       headers={'Referer': canonical})
        info = btime_main_video(response, ident)
        return {**info, 'title': detail.get('title') or ident, 'webpage_url': url,
                'http_headers': {'Referer': canonical}}


def baijiahao_main_video(state, ident):
    video = state.get('curVideoMeta') or {}
    if str(video.get('id')) != ident:
        raise ExtractorError('百度分享页返回的主作品编号不一致，未下载推荐视频。', expected=True)
    if state.get('is_forbidden_share') not in (None, 0, '0', False):
        raise ExtractorError('该作品当前不允许公开分享，无法通过公开链接下载。', expected=True)
    formats = []
    for item in video.get('clarityUrl') or []:
        address = url_or_none(item.get('url'))
        if not address or not urlsplit(address).path.lower().endswith('.mp4'):
            continue
        dimensions = str(item.get('vodVideoHW') or '').split('$$')
        formats.append({'url': address, 'ext': 'mp4', 'format_id': str(item.get('key') or len(formats)),
                        'tbr': int_or_none(item.get('videoBps')),
                        'height': int_or_none(dimensions[0]) if len(dimensions) == 2 else None,
                        'width': int_or_none(dimensions[1]) if len(dimensions) == 2 else None})
    if not formats:
        address = url_or_none(video.get('playurl'))
        if address and urlsplit(address).path.lower().endswith('.mp4'):
            formats = [{'url': address, 'ext': 'mp4'}]
    if not formats:
        raise ExtractorError('这个百度分享页没有提供完整视频播放地址，未使用预览片段。', expected=True)
    return {'id': ident, 'title': video.get('title') or ident, 'formats': formats,
            'duration': int_or_none(video.get('duration')), 'uploader': (state.get('author') or {}).get('name')}


class LocalBaijiahaoVideoIE(InfoExtractor):
    IE_NAME = '本地百家号视频分享'
    _VALID_URL = r'https?://mbd\.baidu\.com/newspage/data/video(?:share|landing)\?(?:[^#]*?&)?nid=sv_(?P<id>\d+)(?:[&#]|$)'

    def _real_extract(self, url):
        ident = self._match_id(url)
        page = self._download_webpage(url, ident, headers={'User-Agent': DESKTOP_UA})
        state = self._search_json(r'window\.jsonData\s*=', page, '百度分享页主视频数据', ident)
        info = baijiahao_main_video(state, ident)
        return {**info, 'webpage_url': url, 'http_headers': {'Referer': url, 'User-Agent': DESKTOP_UA}}


def register_china_public_068(ydl):
    for extractor in (LocalJiemianIE, LocalGuanchaIE, LocalTiebaIE, LocalBtimePublic068IE, LocalBaijiahaoVideoIE):
        ydl.add_info_extractor(extractor(ydl))
