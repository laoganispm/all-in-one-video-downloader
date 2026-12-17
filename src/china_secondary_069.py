"""美拍、风行第一方匿名公开播放协议，0.6.9。

美拍协议线索：CharlesPikachu/videodl 的 meipai.py（2026-10-19）。
风行协议：官网发布的 Next.js 2q1r1ii5w875g.js 和 3jvhngllr6c88.js。
只使用第一方返回的目标作品地址；不读账号、不接第三方解析、不处理 DRM。
"""
import hashlib
import json
import secrets
import time
from urllib.parse import parse_qs, unquote_plus, urlsplit, urlunsplit

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, int_or_none


def meipai_signature(params):
    values = sorted(unquote_plus(str(value)) for key, value in params.items() if 'sig' not in key)
    message = 'medias/show.json' + ''.join(values) + 'bdaefd747c7d594f' + params['sigTime'] + 'Tw5AY783H@EU3#XC'
    digest = hashlib.md5(message.encode('utf-8')).hexdigest()
    return ''.join(digest[index:index + 2][::-1] for index in range(0, len(digest), 2))


def meipai_request_params(video_id):
    timestamp = str(int(time.time() * 1000))
    params = {
        'build': '16597', 'channel': '8888', 'client_id': '1089857299', 'country_code': 'CN',
        'gnum': str(10 ** 16 + secrets.randbelow(9 * 10 ** 16)), 'id': video_id,
        'language': 'zh-Hans', 'local_time': timestamp, 'locale': '1', 'model': 'iPhone17,2',
        'network': 'wifi', 'os': '26.5', 'play_type': '2', 'resolution': '1320*2868',
        'session_id': secrets.token_hex(16).upper(), 'sigTime': timestamp, 'sigVersion': '1.3',
        'teenager_status': '0', 'version': '9.7.900', 'with_follow_chat_media': '1',
        'from': '48', 'from_id': '1208',
    }
    params['sig'] = meipai_signature(params)
    return params


def meipai_public_info(data, video_id):
    if data.get('error_code'):
        message = {20401: '这条美拍不存在或已删除。', 20408: '这条美拍正在审核中，平台暂未开放播放。',
                   40100: '美拍匿名播放协议发生变化，请更新解析器。'}.get(data['error_code'], '美拍暂未提供这条作品的公开播放地址。')
        raise ExtractorError(message, expected=True)
    if str(data.get('id')) != str(video_id):
        raise ExtractorError('美拍返回的作品编号与输入不一致。', expected=True)
    if data.get('locked') not in (False, 0) or data.get('locked') is None:
        raise ExtractorError('这条美拍未确认为公开作品，暂不下载。', expected=True)
    if (data.get('privacy_config') or {}).get('allow_save_medias') not in (1, True):
        raise ExtractorError('作者未开放保存这条美拍。', expected=True)
    url = data.get('video')
    parsed = urlsplit(url or '')
    host = parsed.hostname or ''
    if parsed.scheme not in ('http', 'https') or not host.endswith('.meitudata.com') or not parsed.path.endswith('.mp4'):
        raise ExtractorError('美拍没有返回受支持的官方视频文件。', expected=True)
    # 同一第一方媒体端点支持 TLS；保留官方查询签名、主机和文件路径。
    url = urlunsplit(('https', parsed.netloc, parsed.path, parsed.query, parsed.fragment))
    return {
        'id': str(video_id), 'title': data.get('caption') or data.get('cover_title') or f'美拍 {video_id}',
        'url': url, 'ext': 'mp4', 'duration': int_or_none(data.get('time')),
        '_local_expected_duration': int_or_none(data.get('time')),
        '_local_duration_tolerance_seconds': 2.0,
        '_local_duration_validation': 'strict_bidirectional',
        'thumbnail': data.get('cover_pic'), 'uploader': (data.get('user') or {}).get('screen_name'),
        'timestamp': int_or_none(data.get('created_at')),
    }


class LocalMeipaiPublic069IE(InfoExtractor):
    IE_NAME = 'local:meipai-public'
    IE_DESC = '美拍公开且允许保存的单条视频'
    _VALID_URL = r'https?://(?:www\.)?meipai\.com/(?:media/|video/(?:\d+/)?)(?P<id>\d+)(?:[/?#]|$)'

    def _real_extract(self, url):
        video_id = self._match_id(url)
        data = self._download_json(
            'https://api.meipai.com/medias/show.json', video_id, query=meipai_request_params(video_id),
            headers={'User-Agent': 'Meipai/9.7.900 (iPhone; iOS 26.5; Scale/3.00)',
                     'Ab-Version': '5.2.0', 'Ab-List': '1116', 'Accept-Language': 'zh-Hans-CN;q=1'},
            expected_status=400)
        return meipai_public_info(data, video_id)


def fun_public_ticket(page, ticket, video_id):
    if (page.get('playType') != 'video' or str(page.get('videoId')) != str(video_id)
            or str(ticket.get('videoId')) != str(video_id) or ticket.get('playType') != 'video'):
        raise ExtractorError('风行返回的作品编号或类型与输入不一致。', expected=True)
    if ticket.get('authState') != 'free' or ticket.get('canPlay') is not True or ticket.get('tryPlay'):
        raise ExtractorError('这条风行内容未提供免费完整播放；登录、会员和试看内容暂不下载。', expected=True)
    if ticket.get('drm'):
        raise ExtractorError('这条风行内容使用 DRM，暂不支持下载。', expected=True)
    formats = []
    for source in ticket.get('sources') or []:
        parsed = urlsplit(source.get('url') or '')
        if (parsed.scheme != 'https' or not (parsed.hostname or '').endswith('.funshion.com')
                or source.get('format') != 'mp4' or not parsed.path.endswith('.mp4')):
            continue
        if source.get('drm') or source.get('isVip') or source.get('vipRequired'):
            continue
        definition = source.get('definition') or 'default'
        formats.append({'format_id': definition, 'format_note': source.get('label'), 'url': source['url'],
                        'ext': 'mp4', 'quality': {'sd': 0, 'hd': 1, 'fhd': 2}.get(definition, -1)})
    if not formats:
        raise ExtractorError('风行没有提供受支持的官方免费视频地址。', expected=True)
    return {'id': str(video_id), 'title': page.get('title') or f'风行视频 {video_id}',
            'description': page.get('description'), 'thumbnail': page.get('coverUrl'), 'formats': formats}


class LocalFunPublic069IE(InfoExtractor):
    IE_NAME = 'local:fun-public'
    IE_DESC = '风行官网免费完整单条视频'
    _VALID_URL = r'https?://(?:www\.|m\.)?fun\.tv/(?:mediapage|vplay/?)[?](?:[^#]*?&)?vid=(?P<id>\d+)(?:&|#|$)'

    def _real_extract(self, url):
        video_id = self._match_id(url)
        if parse_qs(urlsplit(url).query).get('mid'):
            raise ExtractorError('当前风行路线支持单条公开视频，请使用带 vid 的作品链接。', expected=True)
        response = self._download_json('https://www.fun.tv/api/play/page-info', video_id, query={'vid': video_id})
        page = response.get('data') or {}
        if not response.get('ok') or page.get('playType') != 'video' or str(page.get('videoId')) != video_id:
            raise ExtractorError('风行没有返回这条公开视频的正确信息。', expected=True)
        body = {key: page[key] for key in ('mid', 'eid', 'playType') if key in page}
        body['vid'] = video_id
        body.update({key: value for key, value in (page.get('playContext') or {}).items()
                     if key in ('malliance', 'cp', 'alliance')})
        response = self._download_json('https://www.fun.tv/api/play/ticket', video_id,
                                      data=json.dumps(body).encode('utf-8'),
                                      headers={'Content-Type': 'application/json', 'Origin': 'https://www.fun.tv',
                                               'Referer': 'https://www.fun.tv/mediapage?vid=' + video_id})
        if not response.get('ok'):
            raise ExtractorError('风行暂未提供这条作品的公开播放权限。', expected=True)
        return fun_public_ticket(page, response.get('data') or {}, video_id)


def register_china_secondary_069(ydl):
    ydl.add_info_extractor(LocalMeipaiPublic069IE(ydl))
    ydl.add_info_extractor(LocalFunPublic069IE(ydl))
