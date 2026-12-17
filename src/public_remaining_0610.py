"""QQ 空间匿名分享页：只接受指定作品的公开、完整视频元数据。"""
from __future__ import annotations

import json
import re
import sys
from urllib.parse import parse_qs, urljoin, urlsplit

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError

MOBILE_UA = ('Mozilla/5.0 (Linux; Android 14; Mobile) AppleWebKit/537.36 '
             'Chrome/131.0 Mobile Safari/537.36')


def _reject(message):
    raise ExtractorError(message, expected=True)


def qzone_identity(url):
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError:
        _reject('QQ 空间分享链接地址或端口格式不正确。')
    q = parse_qs(p.query, keep_blank_values=True)
    if p.username or p.password or port not in (None, 80, 443):
        _reject('QQ 空间分享链接格式不正确。')
    if p.hostname == 'mobile.qzone.qq.com' and p.path == '/l':
        # 官方短分享会先跳转到同一路径的 res_uin/cellid 形式。
        if any(k in q for k in ('u', 'i')) and any(k in q for k in ('res_uin', 'cellid')):
            _reject('QQ 空间分享链接包含相互冲突的作品参数。')
        names = ('u', 'i') if 'u' in q or 'i' in q else ('res_uin', 'cellid')
    elif p.hostname == 'h5.qzone.qq.com' and p.path.rstrip('/') == '/ugc/share':
        names = ('res_uin', 'cellid')
    else:
        _reject('目前支持 QQ 空间单条视频的公开分享链接，请从作品分享菜单复制链接。')
    if p.scheme not in ('https', 'http') or any(len(q.get(k, [])) != 1 for k in names):
        _reject('QQ 空间分享链接缺少唯一的发布者或作品编号。')
    uin, cell = (q[k][0] for k in names)
    if not re.fullmatch(r'[1-9][0-9]{4,14}', uin) or not re.fullmatch(r'[0-9a-fA-F]{16,64}', cell):
        _reject('QQ 空间分享链接的发布者或作品编号无效。')
    return uin, cell


def qzone_metadata(page, identity):
    """读取页面已经提供的 JSON，不执行 JavaScript，也不修改访问权限。"""
    marker = re.search(r'\bFrontPage\s*=\s*\{.*?\bdata\s*:\s*', page, re.S)
    if not marker:
        _reject('QQ 空间未提供该作品的匿名内容，可能已删除、设为私密或要求登录。')
    try:
        envelope = json.JSONDecoder().raw_decode(page[marker.end():])[0]
    except (ValueError, TypeError):
        _reject('QQ 空间作品信息格式已变化，请等待解析器适配。')
    if not isinstance(envelope, dict):
        _reject('QQ 空间未返回有效的作品信息。')
    if envelope.get('ret') != 0 or envelope.get('code') != 0:
        message = str(envelope.get('message') or '')
        if '删除' in message or '不存在' in message or '失效' in message:
            _reject('该 QQ 空间内容已删除或失效，请更换有效的视频分享链接。')
        _reject('QQ 空间未开放该作品的匿名访问，当前公开下载路线不适用。')
    data = envelope.get('data')
    if not isinstance(data, dict):
        _reject('QQ 空间未提供该作品的内容。')
    uin, cell = identity
    comm = data.get('cell_comm') or {}
    user = (data.get('cell_userinfo') or {}).get('user') or {}
    if ((data.get('cell_id') or {}).get('cellid') != cell
            or str(user.get('uin')) != uin
            or comm.get('ugckey') != f'{uin}_311_{cell}_'
            or comm.get('appid') != 311):
        _reject('QQ 空间返回的发布者或作品编号与输入不一致，已停止下载。')
    rights = comm.get('right_info') or {}
    if rights.get('ugc_right') != 1 or rights.get('allow_uins') or comm.get('space_right') != 1:
        _reject('QQ 空间未将该作品标为公开内容，当前匿名下载路线不适用。')
    video = data.get('cell_video')
    if not isinstance(video, dict) or not video.get('videoid'):
        _reject('该 QQ 空间分享内容没有可下载的视频。')
    if video.get('is_share') is not False:
        _reject('当前 QQ 空间路线仅支持作品自身的视频，暂不处理转发中的嵌套视频。')
    if video.get('video_max_playtime') != 0:
        _reject('QQ 空间返回了播放时长限制，不将试看片段作为完整视频。')
    duration = video.get('videotime')
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration <= 0:
        _reject('QQ 空间未返回可核对的完整视频时长。')
    address, video_id = video.get('videourl'), str(video['videoid'])
    if not isinstance(address, str):
        _reject('QQ 空间尚未提供该作品的匿名视频地址。')
    try:
        media = urlsplit(address)
        media_port = media.port
    except ValueError:
        _reject('QQ 空间媒体地址格式异常，已停止下载。')
    query = parse_qs(media.query, keep_blank_values=True)
    if (media.scheme != 'https' or not (media.hostname or '').endswith('.tc.qq.com')
            or media.username or media.password or media_port not in (None, 443)
            or not re.fullmatch(re.escape(video_id) + r'\.f[0-9]+\.mp4', media.path.rsplit('/', 1)[-1])
            or query.get('owner') != [uin] or query.get('vuin') != ['0']):
        _reject('QQ 空间媒体地址未通过作品与匿名身份核对，已停止下载。')
    summary = str((data.get('cell_summary') or {}).get('summary') or '')
    title = summary.splitlines()[0].strip().strip('#')[:120] or 'QQ 空间视频'
    return {'id': cell, 'title': title, 'duration': duration / 1000,
            '_local_duration_validation': 'strict_bidirectional',
            '_local_expected_duration': duration / 1000,
            '_local_duration_tolerance_seconds': 2,
            'uploader': str(user.get('nickname') or ''), 'uploader_id': uin,
            'url': address, 'ext': 'mp4', 'format_id': 'official-default',
            'timestamp': comm.get('time'), 'qzone_video_id': video_id,
            'http_headers': {'User-Agent': MOBILE_UA, 'Referer': 'https://h5.qzone.qq.com/'}}


def qzone_fetch(url, ctx=None, use_system_proxy=True):
    """独立匿名 HTTP 会话；不读取或导入用户浏览器 Cookie。"""
    from curl_cffi import requests
    target = qzone_identity(url)
    current = url.replace('http://', 'https://', 1)
    with requests.Session(impersonate='chrome', headers={'User-Agent': MOBILE_UA},
                          trust_env=use_system_proxy) as session:
        for _ in range(5):
            if ctx:
                ctx.check_cancel()
            sys.audit('video_downloader.request', current)
            response = session.get(current, timeout=20, allow_redirects=False)
            sys.audit('video_downloader.response', response.url)
            if response.status_code in (301, 302, 303, 307, 308):
                following = urljoin(current, response.headers.get('location', ''))
                # 仅跟随分享服务自己的普通跳转，不进入登录页或第三方地址。
                if qzone_identity(following) != target:
                    _reject('QQ 空间分享页跳转到了其他作品，已停止下载。')
                current = following
                continue
            if ctx:
                ctx.check_cancel()
            if response.status_code != 200 or len(response.content) > 4 * 1024 * 1024:
                _reject('QQ 空间暂时未返回有效的公开分享页，请稍后重试。')
            response.encoding = 'utf8'
            return response.text, current
    _reject('QQ 空间分享链接跳转次数过多，请重新复制单条视频的分享链接。')


class LocalQzonePublicIE(InfoExtractor):
    IE_NAME = 'QQ空间官方匿名分享页'
    _VALID_URL = r'https?://(?:mobile\.qzone\.qq\.com/l\?|h5\.qzone\.qq\.com/ugc/share/?\?)'

    def __init__(self, downloader=None, ctx=None):
        super().__init__(downloader)
        self.ctx = ctx

    def _real_extract(self, url):
        target = qzone_identity(url)
        page, final_url = qzone_fetch(url, self.ctx, use_system_proxy=self.get_param('proxy')!='')
        if qzone_identity(final_url) != target:
            _reject('QQ 空间分享页跳转到了其他作品，已停止下载。')
        return {**qzone_metadata(page, target), 'webpage_url': url}


def register_public_remaining(ydl, ctx=None):
    ydl.add_info_extractor(LocalQzonePublicIE(ydl, ctx))
