"""花椒已公开的小视频作品页，只接收正文中与网址编号一致的单个原文件。"""
import json
import re
from html import unescape
from urllib.parse import urlsplit

from yt_dlp.extractor.common import InfoExtractor

from kuai_video import dimensions
from publisher_editions import _fail


PAGE = r'https?://(?:www\.)?huajiao\.com/v/(?P<id>[1-9][0-9]{0,14})/?(?:[?#][^ \t\r\n]*)?$'
MEDIA_HOSTS = {'static-s3-huajiao.6.cn', 'static.s3.huajiao.com'}


def media_address(value):
    if isinstance(value, str) and not re.search(r'[\s\\\x00-\x1f]', value):
        try:
            url = urlsplit(value)
            if (url.scheme in ('http', 'https') and url.netloc in MEDIA_HOSTS
                    and not url.query and not url.fragment
                    and re.fullmatch(r'/Object\.access/hj-video/[A-Za-z0-9_+=/-]+', url.path)):
                return 'https://' + url.netloc + url.path
        except ValueError:
            pass
    return None


def extract_post(page, work_id):
    blocks = list(re.finditer(r'(?m)^\s*(?:window\.)?_DATA\.feed\s*=\s*(?=\{)', page))
    if len(blocks) != 1:
        _fail('unconfirmed_video', '这个花椒页面没有提供可核对的短视频正文。')
    try:
        data, _ = json.JSONDecoder().raw_decode(page, blocks[0].end())
        feed = data['feed']
        if str(feed['vid']) != work_id:
            _fail('work_mismatch', '花椒页面返回了其他作品，已停止下载。')
        media = media_address(feed.get('video_url'))
        title = next((unescape(v).strip() for k in ('video_name', 'video_title')
                      if isinstance(v := feed.get(k), str) and v.strip()), '')
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        _fail('unconfirmed_video', '花椒短视频正文不完整，无法确认这条作品。')
    if not media:
        _fail('video_unavailable', '这条花椒作品没有提供当前支持的公开 MP4 原文件。')
    return media, title or f'花椒短视频 {work_id}'


class LocalHuajiaoVideoIE(InfoExtractor):
    IE_NAME = 'local:huajiao-video'
    IE_DESC = '花椒公开短视频'
    _VALID_URL = PAGE

    def _real_extract(self, url):
        work_id = self._match_id(url)
        canonical = f'https://www.huajiao.com/v/{work_id}'
        page, handle = self._download_webpage_handle(canonical, work_id)
        dest = re.fullmatch(PAGE, handle.url)
        if not dest or dest['id'] != work_id:
            _fail('video_unavailable', '这条花椒短视频已跳转到首页或其他页面，未取得原作品。')
        media, title = extract_post(page, work_id)
        headers = {'Referer': canonical}
        size = None
        def chunk(offset):
            nonlocal size
            last = offset + 262143
            response = self._request_webpage(media, work_id, '核对花椒视频文件',
                                              headers={**headers, 'Range': f'bytes={offset}-{last}'})
            with response:
                if media_address(response.url) != media:
                    _fail('work_mismatch', '花椒文件跳转后无法与原作品对应。')
                match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('Content-Range', ''))
                if response.status == 206 and match and int(match[1]) == offset and offset <= int(match[2]) < int(match[3]):
                    total = int(match[3])
                elif response.status == 200 and not offset and response.headers.get('Content-Length', '').isdigit():
                    total = int(response.headers['Content-Length'])
                else:
                    return b''
                if total <= 0 or (size is not None and size != total):
                    _fail('work_mismatch', '花椒视频文件的长度信息不一致。')
                size = total
                return response.read(262144)

        head = chunk(0)
        if head[4:8] != b'ftyp' or not size:
            _fail('video_unavailable', '花椒文件服务没有返回可读取的 MP4 视频。')
        fmt = {'format_id': 'original', 'url': media, 'ext': 'mp4', 'filesize': size}
        display = dimensions(lambda pos: head if pos == 0 else chunk(pos)) if self.get_param('xj_height_limit') else None
        if display:
            fmt['width'], fmt['height'] = display
        elif self.get_param('xj_height_limit'):
            _fail('unconfirmed_video', '无法核对该花椒短视频的画面尺寸。可选用“最佳可用清晰度”。')
        return {'id': work_id, 'title': title, 'formats': [fmt], 'webpage_url': canonical,
                'http_headers': headers, '_huajiao_source_bytes': size}
