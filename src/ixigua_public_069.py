"""西瓜匿名公开作品：读取第一方 SSR，解开官网的 URL 文本封装。

协议证据：官网 6512.f2038ad7.js 的 89567/48878/56111 模块。
只解码 URL，不解密媒体；不读取用户浏览器、账号或 Cookie 文件。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.aes import aes_cbc_decrypt_bytes
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError


def _reject(message):
    raise ExtractorError(message, expected=True)


def unwrap_ixigua_url(value):
    """官网 CryptoJS AES.encrypt(url, passphrase).toString() 再字符倒序。"""
    try:
        if not isinstance(value, str) or len(value) > 20000:
            raise ValueError('URL封装长度异常')
        blob = base64.b64decode(value[::-1], validate=True)
        if blob[:8] != b'Salted__' or len(blob) < 32 or (len(blob) - 16) % 16:
            raise ValueError('URL封装格式变化')
        salt = blob[8:16]
        material = previous = b''
        while len(material) < 48:
            previous = hashlib.md5(previous + b'xigua.fe.web_mobile' + salt).digest()
            material += previous
        plain = aes_cbc_decrypt_bytes(blob[16:], material[:32], material[32:48])
        padding = plain[-1]
        if not 1 <= padding <= 16 or plain[-padding:] != bytes([padding]) * padding:
            raise ValueError('URL封装校验失败')
        address = plain[:-padding].decode('utf-8')
        parsed = urlsplit(address)
        if (parsed.scheme != 'https' or not re.fullmatch(r'v\d+-xgwap\.ixigua\.com', parsed.hostname or '')
                or parsed.username or parsed.password or parsed.port not in (None, 443)
                or '/video/tos/' not in parsed.path
                or parse_qs(parsed.query).get('mime_type') != ['video_mp4']):
            raise ValueError('不是当前支持的西瓜官方视频文件')
        return address
    except (ValueError, TypeError, IndexError, UnicodeError):
        _reject('西瓜公开页面的视频地址格式发生变化，未尝试猜测或替换媒体。')


def ixigua_public_metadata(html, target):
    marker = re.search(r'window\._SSR_DATA\s*=\s*', html or '')
    if not marker:
        _reject('西瓜页面尚未返回作品信息，可能仍在加载或验证。')
    try:
        data = json.JSONDecoder().raw_decode(html[marker.end():])[0]
        state = data['data']['storeState']
        detail = state['detail']
        video = detail['videoData']['result']
    except (ValueError, KeyError, TypeError):
        _reject('西瓜页面没有提供完整的目标作品信息。')
    if not isinstance(video, dict):
        _reject('西瓜返回了缺失信息或多个作品，未选择默认条目下载。')
    if str(video.get('gid')) != str(target):
        _reject('西瓜返回的作品编号与输入不一致，未采用推荐视频。')
    if video.get('group_source') not in (2, 15):
        _reject('当前西瓜公开路线仅支持已核验的普通单条作品，暂不支持影视、合集或抖音互通页面。')
    if (any(video.get(key) not in (None, False, 0, '0', '', {})
            for key in ('drm', 'drm_info', 'is_drm', 'is_paid', 'is_vip', 'pay', 'pay_info'))
            or video.get('is_free') is False):
        _reject('该作品出现付费或 DRM 标记，当前公开下载路线不适用。')
    if ((detail.get('isForbiden') or {}).get('result') is not False
            or video.get('hide_type') not in ('', '0')
            or (state.get('guide-model') or {}).get('isBanCity')
            or (state.get('guide-model') or {}).get('isBanTime')):
        _reject('西瓜未将该作品确认为当前可公开访问的内容。')
    duration = video.get('duration')
    if not isinstance(duration, (int, float)) or not 0 < duration < 86400:
        _reject('西瓜没有返回可核对的作品时长。')
    address = unwrap_ixigua_url(video.get('url'))
    return {'id': str(target), 'title': video.get('title') or '西瓜视频', 'url': address,
            'ext': 'mp4', 'duration': duration, 'thumbnail': video.get('cover_image_url'),
            'uploader': (video.get('media_user') or {}).get('screen_name'),
            '_local_expected_duration': duration, '_local_duration_tolerance_seconds': 2.0,
            '_local_duration_validation': 'strict_bidirectional', 'availability': 'public',
            'identity_evidence': '指定作品 SSR gid + 第一方URL文本封装 + 完成文件双向时长检查'}


def ixigua_anonymous_page(target, ctx, timeout=25, use_system_proxy=True):
    """通过全新空配置系统浏览器自然加载匿名页面，不转移任何 Cookie。"""
    import os
    import subprocess
    import sys
    import tempfile
    import time
    from pathlib import Path
    from urllib.request import build_opener, ProxyHandler
    from websockets.sync.client import connect
    from process_scope import ProcessScope

    if not re.fullmatch(r'\d{10,25}', target):
        _reject('西瓜作品编号格式无效。')
    browser = next((Path(root) / rel
                    for rel in ('Google/Chrome/Application/chrome.exe', 'Microsoft/Edge/Application/msedge.exe')
                    for root in (os.environ.get('PROGRAMFILES', ''), os.environ.get('PROGRAMFILES(X86)', ''), os.environ.get('LOCALAPPDATA', ''))
                    if root and (Path(root) / rel).is_file()), None)
    if browser is None:
        _reject('西瓜公开页面需要电脑上已安装的 Microsoft Edge 或 Google Chrome，无需登录。')
    # 桌面入口让官网自然设置匿名 nonce/signature/ttwid 后跳转到移动作品页；
    # 直接裸访部分 /video 链接会返回 500，不将它误诊为用户需要登录。
    url = 'https://www.ixigua.com/' + target
    started = time.monotonic()
    found = None
    observation = {'url': url, 'authorization': '全新空临时浏览器；没有读取用户账号或Cookie', 'hosts': []}
    with tempfile.TemporaryDirectory(prefix='xuanji-ixigua-public-', ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary).resolve()
        if not folder.is_relative_to(Path(tempfile.gettempdir()).resolve()):
            _reject('临时浏览器目录校验失败。')
        profile = folder / 'profile'
        args = [str(browser), '--headless=new', '--mute-audio', '--no-first-run', '--no-default-browser-check',
                '--disable-background-networking', '--disable-sync', '--disable-extensions',
                '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0', '--user-data-dir=' + str(profile), 'about:blank']
        proxy = (os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or os.environ.get('HTTP_PROXY')) if use_system_proxy else None
        if not use_system_proxy:
            args.insert(-1, '--no-proxy-server')
        elif proxy:
            args.insert(-1, '--proxy-server=' + proxy)
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        scope = None
        try:
            scope = ProcessScope(proc)
            active = profile / 'DevToolsActivePort'
            while not active.is_file():
                ctx.check_cancel()
                if proc.poll() is not None or time.monotonic() - started > 10:
                    _reject('独立浏览器启动超时，西瓜页面暂未读取。')
                time.sleep(.1)
            port = active.read_text('utf8').splitlines()[0]
            if not port.isdecimal():
                _reject('独立浏览器端口无效。')
            local = build_opener(ProxyHandler({}))
            with local.open('http://127.0.0.1:' + port + '/json/list', timeout=3) as response:
                tabs = json.load(response)
            wsurl = next((t.get('webSocketDebuggerUrl') for t in tabs if t.get('type') == 'page'), None)
            if not wsurl or urlsplit(wsurl).hostname not in ('localhost', '127.0.0.1'):
                _reject('独立浏览器未返回本地页面连接。')
            with connect(wsurl, proxy=None, open_timeout=3, close_timeout=1, max_size=8 * 1024 * 1024) as ws:
                serial = 0; pending = {}; hosts = set(); next_snapshot = 0
                def send(method, params=None, tag=None):
                    nonlocal serial
                    serial += 1; pending[serial] = tag or method
                    ws.send(json.dumps({'id': serial, 'method': method, 'params': params or {}}))
                send('Network.enable'); send('Page.enable'); send('Runtime.enable')
                send('Page.navigate', {'url': url})
                while time.monotonic() - started < timeout:
                    ctx.check_cancel()
                    if time.monotonic() > next_snapshot:
                        next_snapshot = time.monotonic() + 1
                        send('Runtime.evaluate', {'expression': "({url:location.href,text:document.body?.innerText||'',html:document.documentElement.outerHTML})", 'returnByValue': True}, 'snapshot')
                    try:
                        event = json.loads(ws.recv(timeout=.2))
                    except TimeoutError:
                        continue
                    if event.get('method') == 'Network.requestWillBeSent':
                        host = urlsplit(event['params']['request']['url']).hostname
                        if host: hosts.add(host)
                    elif 'id' in event and pending.pop(event['id'], None) == 'snapshot':
                        value = ((event.get('result') or {}).get('result') or {}).get('value') or {}
                        if not isinstance(value, dict): continue
                        text = value.get('text', '')
                        observation.update(last_url=value.get('url'), last_text=text[:500])
                        if any(word in text for word in ('请完成下方验证', '拖动滑块', '安全验证')):
                            _reject('西瓜要求人工验证，当前匿名流程已停止，请稍后重试。')
                        current = urlsplit(value.get('url', ''))
                        if not ((current.hostname == 'm.ixigua.com' and current.path.rstrip('/') == '/video/' + target)
                                or (current.hostname in ('www.ixigua.com', 'ixigua.com') and current.path.rstrip('/') == '/' + target)): continue
                        html = value.get('html', '')
                        if 'window._SSR_DATA' not in html: continue
                        found = ixigua_public_metadata(html, target)
                        observation.update(final_url=value.get('url'), target=found['id'], title=found['title'], duration=found['duration'], html_sha256=hashlib.sha256(html.encode()).hexdigest())
                        break
                observation['hosts'] = sorted(hosts)
        finally:
            if scope: scope.close()
            if proc.poll() is None: proc.terminate()
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=3)
            time.sleep(.5)
    for host in observation['hosts']:
        sys.audit('video_downloader.request', 'https://' + host + '/')
    evidence = os.environ.get('LOCAL_MEDIA_BROWSER_EVIDENCE')
    if evidence:
        dest = Path(evidence); dest.mkdir(parents=True, exist_ok=True)
        (dest / ('ixigua-' + target + '.json')).write_text(json.dumps(observation, ensure_ascii=False, indent=2), encoding='utf8')
    if found is None:
        _reject('西瓜匿名页面未在时限内提供目标作品，请稍后重试。')
    ctx.diagnostics.append('西瓜：全新匿名浏览器读取目标SSR；未读取用户Cookie；URL按官网公开脚本还原；已关闭本次浏览器。')
    found['webpage_url'] = url
    found['http_headers'] = {'Referer': 'https://m.ixigua.com/', 'User-Agent': 'Mozilla/5.0'}
    return found


class LocalIxiguaPublic069IE(InfoExtractor):
    IE_NAME = '西瓜官方匿名公开作品'
    _VALID_URL = r'https?://(?:(?:www\.)?ixigua\.com/|m\.ixigua\.com/video/)(?P<id>\d{10,25})/?(?:[?#].*)?$'

    def __init__(self, downloader=None, ctx=None):
        super().__init__(downloader)
        self._ctx = ctx

    def _real_extract(self, url):
        if self._ctx is None:
            _reject('西瓜匿名页面需要下载任务上下文，请从链接下载页面重试。')
        self._ctx.progress(3, '正在读取西瓜公开作品，无需登录')
        return ixigua_anonymous_page(self._match_id(url), self._ctx,
                                     use_system_proxy=self.get_param('proxy')!='')


def register_ixigua_public_069(ydl, ctx=None):
    ydl.add_info_extractor(LocalIxiguaPublic069IE(ydl, ctx))
