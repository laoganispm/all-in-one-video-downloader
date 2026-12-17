"""公开网页与已解析媒体的传输容错，保留任务原有网络和证书策略。"""
import json
import re
import threading
from urllib.parse import urlsplit

from curl_cffi.const import CurlHttpVersion, CurlOpt
from curl_cffi.requests import Session
from yt_dlp.networking._curlcffi import CurlCFFIRH
from yt_dlp.networking.exceptions import CertificateVerifyError, SSLError
from yt_dlp.utils.networking import select_proxy


def may_retry_http1(request, error):
    from yt_dlp.networking.common import Request
    if not isinstance(request, Request):
        return False
    if not isinstance(error, SSLError) or isinstance(error, CertificateVerifyError):
        return False
    if urlsplit(request.url).scheme != 'https':
        return False
    # 证书失败、服务端403/429、验证码、订阅限制均不触发此处理。
    text = str(error).lower()
    if any(t in text for t in ('certificate', 'http error', 'captcha', 'forbidden', 'unauthorized')):
        return False
    if not any(t in text for t in ('unexpected_eof', 'eof occurred', 'connection closed abruptly', 'ssl_error_syscall',
                                   'connection was reset', 'connection reset by peer', 'connection was aborted')):
        return False
    if request.method in ('GET', 'HEAD'):
        return request.data is None
    return _readonly_query(request)


def _readonly_query(request):
    if request.method != 'POST' or not isinstance(request.data, bytes) or len(request.data) > 65536:
        return False
    try:
        data = json.loads(request.data)
    except (ValueError, UnicodeError):
        return False
    host = urlsplit(request.url).hostname
    # 仅限已确认的公开媒体只读查询，不重放登录、支付或任意 POST。
    if host == 'www.youtube.com':
        parts = urlsplit(request.url)
        return bool(parts.netloc == 'www.youtube.com' and parts.path == '/youtubei/v1/player'
                    and not parts.fragment and isinstance(data, dict)
                    and isinstance(data.get('context'), dict)
                    and isinstance(data.get('videoId'), str)
                    and re.fullmatch('[A-Za-z0-9_-]{11}', data['videoId'])
                    and not any(h.lower() in ('authorization', 'cookie', 'proxy-authorization') for h in request.headers))
    if host == 'graphql.api.dailymotion.com':
        query = data.get('query') if isinstance(data, dict) else None
        return isinstance(query, str) and query.lstrip().startswith(('{', 'query ')) and 'mutation' not in query.lower()
    if host == 'gql.twitch.tv':
        return isinstance(data, list) and bool(data) and all(
            isinstance(x, dict) and x.get('operationName') == 'ShareClipRenderStatus' for x in data)
    return False


class Http1FallbackRH(CurlCFFIRH):
    def __init__(self, **kwargs):
        kwargs.pop('impersonate', None)
        super().__init__(impersonate=None, **kwargs)

    def _get_request_target(self, request):
        return None

    def _create_instance(self, cookiejar=None):
        return Session(cookies=cookiejar, http_version=CurlHttpVersion.V1_1, trust_env=False)

    def _send(self, request):
        jar = self._get_cookiejar(request) if 'cookie' not in request.headers else None
        session = self._get_instance(cookiejar=jar)
        # 包括显式空代理，保持任务选择；不让libcurl另行读取进程代理变量。
        session.curl.setopt(CurlOpt.PROXY, select_proxy(request.url, self._get_proxies(request)) or '')
        return super()._send(request)


def open_http1(ydl, request, ctx):
    from yt_dlp.networking.common import Request
    if not isinstance(request, Request):
        raise TypeError('兼容重试必须使用标准下载请求')
    director = getattr(ydl, '_http1_compat_director', None)
    if director is None:
        director = ydl.build_request_director([Http1FallbackRH])
        ydl._http1_compat_director = director
    retry = request.copy()
    retry.extensions.pop('impersonate', None)
    ctx.check_cancel()
    ctx.diagnostics.append('TLS连接中断，重试一次HTTP/1.1传输：' + (urlsplit(request.url).hostname or ''))
    return director.send(retry)


def retry_public_page(request, page_url, error, ctx, send):
    """只延迟重读本次输入的公开网页，保留原网络设置和证书验证。"""
    if (not may_retry_http1(request, error) or request.method != 'GET'
            or request.url != page_url or request.data is not None
            or any(h.lower() in ('authorization', 'cookie') for h in request.headers)):
        raise error
    ctx.diagnostics.append('首次读取公开页面时 TLS 连续中断，等待 15 秒后按原网络设置重试一次。')
    ctx.progress(0, '安全连接中断，15 秒后重试当前网页，可取消')
    ctx.cancel_event.wait(15)
    ctx.check_cancel()
    return send(request.copy())


def youtube_media_url(url):
    """仅标记实际视频和音频轨道。播放器、列表和登录接口均不在此列。"""
    try:
        parts = urlsplit(url)
        return (parts.scheme == 'https' and (parts.hostname or '').endswith('.googlevideo.com')
                and parts.port in (None, 443) and not parts.username and not parts.password
                and parts.path == '/videoplayback')
    except (TypeError, ValueError):
        return False


def public_read_interrupted(request, error):
    """仅允许重新读取未返回响应的 HTTPS 资源。禁止改写请求或重放任意 POST。"""
    from yt_dlp.networking.common import Request
    from yt_dlp.networking.exceptions import HTTPError, TransportError
    if not isinstance(request, Request) or isinstance(error, (HTTPError, CertificateVerifyError)):
        return False
    if not isinstance(error, (TimeoutError, ConnectionError, TransportError)):
        return False
    parts = urlsplit(request.url)
    if (parts.scheme != 'https' or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443)
            or any(h.lower() in ('cookie', 'authorization', 'proxy-authorization') for h in request.headers)):
        return False
    if request.method not in ('GET', 'HEAD') or request.data is not None:
        # 只读的已知查询沿用兼容层白名单，排除登录、发帖、订阅等操作。
        if not _readonly_query(request):
            return False
    detail = str(error).lower()
    if any(t in detail for t in ('certificate', 'http error', 'captcha', 'forbidden', 'status code',
                                  'unauthorized', 'authentication', 'sign in', 'too many requests', 'proxy error')):
        return False
    return isinstance(error, (TimeoutError, ConnectionResetError, ConnectionAbortedError)) or any(
        t in detail for t in ('unexpected_eof', 'eof occurred', 'connection closed abruptly', 'ssl_error_syscall',
                             'connection was aborted', 'connection was reset', 'connection reset by peer',
                             'remote end closed connection', 'timed out', 'timeout was reached',
                             'connection aborted', 'connection reset', 'empty reply from server'))


class PublicReadRecovery:
    """同一作品的清单、页面和并行分片共用三次等待，避免逐分片无限重试。"""
    delays = (5, 15, 35)

    def __init__(self, ctx):
        self.ctx = ctx
        self.lock = threading.Lock()
        self.used = 0
        self.restored = 0

    def resume(self, request, error, send, *, media=False):
        host = urlsplit(request.url).hostname
        while public_read_interrupted(request, error):
            self.ctx.check_cancel()
            with self.lock:
                if self.used == len(self.delays):
                    break
                delay = self.delays[self.used]
                self.used += 1
                step = self.used
            label = '媒体传输' if media else '读取播放信息'
            self.ctx.diagnostics.append(f'原连接中断，{delay} 秒后重新读取 {host}（{step}/{len(self.delays)}）。')
            self.ctx.progress(0, f'{label}中断，{delay} 秒后自动恢复（{step}/{len(self.delays)}），可取消')
            self.ctx.cancel_event.wait(delay)
            self.ctx.check_cancel()
            retry = request.copy()
            try:
                response = send(retry)
            except Exception as exc:
                if not public_read_interrupted(request, exc):
                    raise
                error = exc
                continue
            with self.lock:
                self.restored += 1
            self.ctx.diagnostics.append('已按原网络设置恢复读取：' + host)
            return response
        raise error


def public_host(url, media=False):
    """只匹配原站作品页、直接发行的普通媒体和预告，不碰账号、支付或任意第三方地址。"""
    try:
        p = urlsplit(url)
        if p.scheme != 'https' or p.netloc != p.hostname or p.fragment:
            return False
        h = p.hostname
        if h == 'media.startrek.com' and media:
            from trek_public import _asset
            return _asset(url, 'mp4')
        if not media and h in ('startrek.com','www.startrek.com'):
            from trek_public import LocalStarTrekIE
            return LocalStarTrekIE.suitable(url)
        if media:
            return (youtube_media_url(url) or h.endswith(('.fbcdn.net', '.tiktokcdn.com',
                    '.tiktokcdn-us.com', '.nflxvideo.net', '.pv-cdn.net'))
                    or (h.startswith('v') and h.endswith('.tiktok.com') and 'webapp' in h)
                    or bool(re.fullmatch(r'a[0-9]{1,4}avoddashs3ww-a\.akamaihd\.net',h)))
        return h in ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be',
                     'www.facebook.com', 'm.facebook.com', 'www.tiktok.com',
                     'press.disneyplus.com', 'press.wbd.com', 'www.paramountanz.com.au')
    except (TypeError, ValueError, AttributeError):
        return False


class ConnectionWindow:
    """仅在短重试耗尽后等候原连接。多链接及并发分片共用一次任务额度。"""
    delays = (20, 40, 60, 80, 100)

    def __init__(self, ctx, enabled):
        self.ctx, self.enabled = ctx, enabled
        self.used = 0
        self.lock = threading.Lock()

    def take(self, label, host):
        if not self.enabled:
            return False
        with self.lock:
            if self.used >= len(self.delays):
                return False
            seconds = self.delays[self.used]
            self.used += 1
            step = self.used
        self.ctx.diagnostics.append(f'等待网络恢复，{seconds} 秒后重新连接 {host}（{step}/{len(self.delays)}）。')
        while seconds:
            self.ctx.check_cancel()
            self.ctx.progress(0, f'{label}中断，{seconds} 秒后重连（{step}/{len(self.delays)}），可取消')
            part = min(5, seconds)
            self.ctx.cancel_event.wait(part)
            seconds -= part
        self.ctx.check_cancel()
        return True

    def send(self, request, error, send, *, media, page_url):
        from yt_dlp.networking.common import Request
        if (not self.enabled or not isinstance(request, Request) or request.method != 'GET'
                or not public_host(request.url, media) or (not media and request.url != page_url)):
            raise error
        host = urlsplit(request.url).hostname
        while public_read_interrupted(request, error):
            if not self.take('媒体传输' if media else '作品页面连接', host):
                break
            try:
                response = send(request.copy())
            except Exception as exc:
                if not public_read_interrupted(request, exc):
                    raise
                error = exc
                continue
            self.ctx.diagnostics.append('等待后已恢复连接：' + host)
            return response
        raise error

    def open_page(self, observer, url, ctx, use_system_proxy):
        """只对主文档或已确认的公开播放器脚本连接中断重新打开一次。"""
        from common import AppError
        from public_navigation import NETWORK
        try:
            return observer(url, ctx, use_system_proxy)
        except AppError as exc:
            p = urlsplit(url)
            if (getattr(exc, 'code', None) not in ('connection_error', 'timeout') or exc.detail not in NETWORK
                    or p.scheme != 'https' or p.netloc not in ('www.netflix.com', 'www.primevideo.com')
                    or not self.take('公开作品页连接', p.netloc)):
                raise
        result = observer(url, ctx, use_system_proxy)
        ctx.diagnostics.append('等待后已重新打开公开作品页：' + p.netloc)
        return result


class PublicTrackRetry:
    """仅对 HttpFD 已决定重试的普通 GET 做有限退避，绝不增加请求次数。"""

    def __init__(self, ctx):
        self.ctx = ctx
        self.active = False
        self.media_host = ''
        self.waited = 0
        self.last_url = None
        self.next_timeout = None

    def prepare(self, request):
        self.active = bool(
            request.method == 'GET' and request.data is None and youtube_media_url(request.url)
            and not any(key.lower() in ('authorization', 'cookie') for key in request.headers))
        if self.active and self.next_timeout and self.last_url == request.url:
            # 只延长当前轨道下一次读取的等待上限。Range、原始 URL 和代理完整保留。
            request.extensions.setdefault('timeout', self.next_timeout)
        self.next_timeout = None
        self.last_url = request.url if self.active else None

    def pause(self, error, count, retries):
        from yt_dlp.networking.exceptions import HTTPError, TransportError
        if (not self.active or self.waited >= 2 or count > retries or count < 1
                or isinstance(error, (HTTPError, CertificateVerifyError))
                or not isinstance(error, (TransportError, TimeoutError, ConnectionError))):
            return
        detail = str(error).lower()
        if any(t in detail for t in ('certificate', 'forbidden', '429 too many requests', 'http error', 'captcha')):
            return
        if not isinstance(error, (TimeoutError, ConnectionError)) and not any(text in detail for text in (
            'timed out', 'timeout', 'connection reset', 'connection closed abruptly',
            'connection was aborted', 'unexpected_eof', 'eof occurred', 'ssl_error_syscall',
            'remote end closed connection', 'connection aborted', 'connection timed out',
        )):
            return
        delay = (5, 20)[self.waited]
        self.ctx.check_cancel()
        self.ctx.diagnostics.append(f'媒体传输已中断，保留原轨道和任务网络设置，{delay} 秒后重试。')
        self.ctx.progress(0, f'已取得媒体地址，传输中断。{delay} 秒后重试，可取消')
        self.ctx.cancel_event.wait(delay)
        self.ctx.check_cancel()
        self.waited += 1
        self.next_timeout = 30
