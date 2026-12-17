"""国内官方公开播放器：匿名页面观察，严格核对目标、免费范围和完整时长。"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, parse_duration


def _reject(message):
    raise ExtractorError(message, expected=True)


def migu_metadata(envelope, target):
    if not isinstance(envelope, dict):
        _reject('咪咕未返回有效的作品信息。')
    data = envelope.get('body') if isinstance(envelope, dict) else None
    if str(envelope.get('code')) != '200' or not isinstance(data, dict) or str(data.get('pID')) != target:
        _reject('咪咕返回的作品编号与输入不一致，已停止下载。')
    if data.get('programTypeV2') != 'VERTICAL':
        _reject('当前咪咕公开路线仅支持短视频单条页面，暂不支持赛事直播或影视正片。')
    charge = ((data.get('strategyTipMap') or {}).get('CHARGE') or {}).get('code')
    if charge != 'FREE':
        _reject('咪咕未明确将该作品标为免费，当前匿名下载路线不适用。')
    duration = parse_duration(data.get('duration'))
    if not duration or not re.fullmatch(r'\d+', str(data.get('assetID') or '')):
        _reject('咪咕未提供可核对的完整时长或媒体编号。')
    return {'id': target, 'title': data.get('name') or '咪咕视频',
            'duration': duration, 'asset_id': str(data['assetID']),
            'thumbnail': (data.get('pics') or {}).get('highResolutionH')}


def migu_media_matches(address, target, asset):
    if not isinstance(address, str):
        return False
    parts = urlsplit(address)
    query = parse_qs(parts.query, keep_blank_values=True)
    host = parts.hostname or ''
    return (parts.scheme == 'https' and host.endswith('.miguvideo.com')
            and 'vod' in host and parts.path.endswith('.m3u8')
            and '/'+asset+'/' in parts.path
            and query.get('ProgramID') == [target] and query.get('mvid') == [asset]
            and query.get('conFee') == ['0'] and query.get('userid') == [''])


def migu_select_media(result, target, asset):
    snapshot = result.get('snapshot') or {}
    current = urlsplit(snapshot.get('url') or '')
    if current.hostname != 'www.miguvideo.com' or current.path.rstrip('/') != '/p/vertical/'+target:
        _reject('咪咕页面已跳转到其他内容，未将推荐视频作为下载目标。')
    candidates = []
    for entry in result.get('media') or []:
        address = entry.get('url') or ''
        if migu_media_matches(address, target, asset) and address not in candidates:
            candidates.append(address)
    if not candidates:
        _reject('咪咕匿名播放器尚未返回该作品的免费媒体地址，请稍后重试。')
    # 优先播放器已经实际请求的 CDN 清单；调度器返回的文本地址会再次核对身份。
    candidates.sort(key=lambda u: urlsplit(u).hostname.startswith('gslb'))
    return candidates[0]


def clear_full_playlist(text, duration):
    if not isinstance(text, str) or not text.lstrip().startswith('#EXTM3U'):
        _reject('官方播放器未返回有效的视频清单。')
    if '#EXT-X-ENDLIST' not in text or '#EXT-X-STREAM-INF' in text:
        _reject('官方播放器尚未提供完整点播清单，不将直播或未完成片段计为全片。')
    if any('#EXT-X-KEY' in line and 'METHOD=NONE' not in line for line in text.splitlines()):
        _reject('该媒体需要密钥或受保护的播放流程，当前公开下载路线不适用。')
    values = re.findall(r'#EXTINF:([0-9.]+)', text)
    actual = sum(float(v) for v in values)
    if not values or duration <= 0 or abs(actual-duration) > max(2, min(5, duration*.002)):
        _reject('播放器返回的时长与作品完整时长不一致，未将试看或其他片段作为全片。')
    return actual


class LocalMiguPublicIE(InfoExtractor):
    IE_NAME = '咪咕官方匿名播放器'
    _VALID_URL = r'https?://www\.miguvideo\.com/p/vertical/(?P<id>\d+)/?(?:[?#].*)?$'

    def __init__(self, downloader=None, ctx=None):
        super().__init__(downloader)
        self._ctx = ctx

    def _real_extract(self, url):
        from anonymous_browser import discover
        target = self._match_id(url)
        if self._ctx is None:
            _reject('咪咕匿名播放器需要下载任务上下文，请从应用的链接下载页面重试。')
        self._downloader.cookiejar.clear()
        meta = migu_metadata(self._download_json(
            'https://v3-sc.miguvideo.com/program/v4/staticcache/datavo/'+target+'/1/1.0', target), target)
        self._ctx.progress(3, '正在读取咪咕公开播放器，无需登录')
        result = discover(url, self._ctx, use_system_proxy=self.get_param('proxy')!='')
        address = migu_select_media(result, target, meta['asset_id'])
        headers = {'Referer': url, 'User-Agent': result.get('user_agent') or 'Mozilla/5.0'}
        playlist = self._download_webpage(address, target, headers=headers)
        if playlist.strip().startswith('https://'):
            redirected = playlist.strip()
            if not migu_media_matches(redirected, target, meta['asset_id']):
                _reject('咪咕调度器返回的媒体与指定作品不一致。')
            address = redirected
            playlist = self._download_webpage(address, target, headers=headers)
        duration = clear_full_playlist(playlist, meta['duration'])
        formats, _ = self._parse_m3u8_formats_and_subtitles(playlist, address, ext='mp4', entry_protocol='m3u8_native', headers=headers)
        if not formats:
            _reject('咪咕公开播放器未返回可下载的普通媒体格式。')
        for item in formats:item['format_note']='官网匿名播放器当前提供的画质'
        self._ctx.diagnostics.append('咪咕：官方免费短视频，ProgramID、assetID、完整清单时长均已核对；仅使用本次匿名页面。')
        return {**meta, 'duration': duration, 'formats': formats, 'webpage_url': url,
                'http_headers': headers, 'availability': 'public',
                'identity_evidence': '官方pID/assetID + 媒体ProgramID/mvid + 全片时长'}


def register_china_playback(ydl, ctx=None):
    ydl.add_info_extractor(LocalMiguPublicIE(ydl, ctx))
    ydl.add_info_extractor(LocalPPPublicIE(ydl, ctx))


def pp_metadata(page, display_id):
    marker = re.search(r'window\.__INITIAL_STATE__\s*=\s*', page)
    try:
        state = json.JSONDecoder().raw_decode(page[marker.end():])[0] if marker else {}
    except (ValueError, TypeError):
        state = {}
    video = state.get('videoDetail') or {}
    target = str(state.get('cid') or '')
    if (not target.isdecimal() or str(video.get('vid')) != target
            or state.get('encodeChannelId') != display_id):
        _reject('PP 视频未返回与链接一致的单条作品信息。')
    try:duration = float(video.get('durationSecond') or 0)
    except (TypeError, ValueError):duration = 0
    if duration <= 0 or video.get('virtual') not in (0, '0'):
        _reject('这是 PP 合集或未确认的内容，请粘贴具体单集的播放链接。')
    if video.get('pay') not in (0, '0') or video.get('vip') not in (0, '0'):
        _reject('该 PP 视频需要会员或付费，当前匿名下载路线不适用。')
    if video.get('denyDownload') not in (0, '0'):
        _reject('PP 视频未允许该内容通过此公开路线下载。')
    return {'id': target, 'title': video.get('title') or 'PP 视频', 'duration': duration}


def pp_program_media(program, target, duration):
    if not isinstance(program, dict) or str(program.get('id')) != target:
        _reject('PP 播放器返回的是其他视频，未将默认或推荐作品作为下载目标。')
    if program.get('hasDrm') not in (0, '0') or (program.get('pay') or {}).get('pt') not in (0, '0'):
        _reject('PP 播放器返回了付费或受保护内容，当前匿名下载路线不适用。')
    media = program.get('media') or {}
    resource = media.get('resource') or {}
    if str(media.get('id')) != target or str(resource.get('videoId')) != target:
        _reject('PP 媒体编号与指定单集不一致。')
    actual = float(media.get('duration') or 0)
    if actual <= 0 or abs(actual-duration) > max(2, min(5, duration*.002)):
        _reject('PP 当前只返回试看片段或时长异常，未作为完整单集下载。')
    candidates = []
    for item in (resource.get('vod2') or {}).get('item') or []:
        rid = item.get('rid') or ''
        if not re.fullmatch(r'[A-Za-z0-9_-]+\.mp4', rid):
            continue
        hosts = {v for k,v in (item.get('dt') or {}).items() if k in ('sh','bh') and isinstance(v,str)}
        hosts = {h for h in hosts if h.endswith('.pptv.com') or h.endswith('.pplive.cn')}
        candidates.append({'rid': rid, 'hosts': hosts, 'bitrate': item.get('bitrate')})
    if not candidates:
        _reject('PP 官方播放器未提供可核对的普通媒体资源。')
    return candidates


def pp_select_media(result, target, duration):
    programs = result.get('programs') or []
    matching = [p for p in programs if str(p.get('id')) == target]
    if len(matching) != 1:
        _reject('PP 匿名播放器尚未返回唯一的目标单集，请稍后重试。')
    resources = pp_program_media(matching[0], target, duration)
    for entry in result.get('media') or []:
        address = entry.get('url') or '';parts=urlsplit(address)
        for item in resources:
            if (parts.scheme=='https' and parts.hostname in item['hosts']
                    and parts.path.rsplit('/',1)[-1] == item['rid'][:-4]+'.m3u8'):
                return address
    _reject('PP 播放器尚未请求目标单集的媒体清单，请稍后重试。')


def _system_browser():
    import os
    from pathlib import Path
    roots = [os.environ.get('PROGRAMFILES',''),os.environ.get('PROGRAMFILES(X86)',''),os.environ.get('LOCALAPPDATA','')]
    for relative in ('Google/Chrome/Application/chrome.exe','Microsoft/Edge/Application/msedge.exe'):
        for root in roots:
            if root and (path:=Path(root)/relative).is_file():
                return str(path)
    _reject('该站点需要电脑上已安装的 Microsoft Edge 或 Google Chrome 来读取公开播放页面；不会要求登录。')


def _cleanup_pp_profile(folder, ctx, timeout=3):
    """缓存句柄延迟释放不能覆盖解析结果或原始异常；仅清理本次临时目录。"""
    import shutil
    import tempfile
    import time
    from pathlib import Path
    from common import AppError
    folder = Path(folder)
    if (folder.is_symlink() or folder.resolve().parent != Path(tempfile.gettempdir()).resolve()
            or not folder.name.startswith('xuanji-pp-public-')):
        raise AppError('临时浏览器清理路径校验失败。')
    deadline = time.monotonic() + timeout
    while True:
        try:
            shutil.rmtree(folder)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            if time.monotonic() >= deadline:
                ctx.diagnostics.append('PP：本次临时浏览器已关闭，系统仍占用部分缓存；缓存清理未完成。'
                                       + str(folder) + '；技术详情：' + str(exc))
                return False
            time.sleep(.1)


@contextmanager
def _pp_temporary_directory(ctx):
    import tempfile
    folder = tempfile.mkdtemp(prefix='xuanji-pp-public-')
    try:
        yield folder
    finally:
        _cleanup_pp_profile(folder, ctx)


def pp_anonymous_discover(url, target, duration, ctx, timeout=40, use_system_proxy=True):
    """仅启动自己的空配置浏览器；CDP 只绑定本机，退出时销毁本次进程树。"""
    import base64
    import os
    import subprocess
    import time
    from pathlib import Path
    from urllib.request import build_opener, ProxyHandler
    from websockets.sync.client import connect
    from process_scope import ProcessScope
    from common import AppError
    if urlsplit(url).hostname != 'v.pptv.com':
        _reject('独立 PP 播放器只接受 PP 视频官方链接。')
    ctx.check_cancel();browser=_system_browser();started=time.monotonic()
    result={'url':url,'programs':[],'media':[],'hosts':[], 'authorization':'空临时浏览器，无用户账号或导入 Cookie'}
    with _pp_temporary_directory(ctx) as temporary:
        folder=Path(temporary);profile=folder/'profile'
        args=[browser,'--headless=new','--mute-audio','--no-first-run','--no-default-browser-check',
              '--disable-background-networking','--disable-sync','--disable-extensions',
              '--autoplay-policy=no-user-gesture-required','--remote-debugging-address=127.0.0.1',
              '--remote-debugging-port=0','--user-data-dir='+str(profile),'about:blank']
        proxy=(os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or os.environ.get('HTTP_PROXY')) if use_system_proxy else None
        if not use_system_proxy:args.insert(-1,'--no-proxy-server')
        elif proxy:args.insert(-1,'--proxy-server='+proxy)
        proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        scope=None
        try:
            scope=ProcessScope(proc)
            active=profile/'DevToolsActivePort'
            while not active.is_file():
                ctx.check_cancel()
                if proc.poll() is not None or time.monotonic()-started>min(timeout,12):
                    raise AppError('独立浏览器未能启动，暂时无法读取 PP 公开播放器。')
                time.sleep(.1)
            port=active.read_text('utf8').splitlines()[0]
            if not port.isdecimal():raise AppError('独立浏览器返回了无效的本地端口。')
            local=build_opener(ProxyHandler({}))
            with local.open('http://127.0.0.1:'+port+'/json/list',timeout=3) as reply:
                tabs=json.load(reply)
            ws_url=next((t.get('webSocketDebuggerUrl') for t in tabs if t.get('type')=='page'),None)
            if not ws_url or urlsplit(ws_url).hostname not in ('127.0.0.1','localhost'):
                raise AppError('独立浏览器未返回本地页面会话。')
            with connect(ws_url,proxy=None,open_timeout=3,close_timeout=1,max_size=8*1024*1024) as ws:
                serial=0;pending={};play_requests=set();hosts=set();ready_at=None
                def send(method,params=None,tag=None):
                    nonlocal serial
                    serial+=1;pending[serial]=(tag or method)
                    ws.send(json.dumps({'id':serial,'method':method,'params':params or {}}))
                send('Network.enable',{'maxTotalBufferSize':8*1024*1024,'maxResourceBufferSize':3*1024*1024})
                send('Runtime.enable');send('Page.enable')
                send('Browser.getVersion',tag='version')
                send('Page.navigate',{'url':url})
                while time.monotonic()-started<timeout:
                    ctx.check_cancel()
                    try:event=json.loads(ws.recv(timeout=.2))
                    except TimeoutError:continue
                    method=event.get('method');params=event.get('params') or {}
                    if method=='Network.requestWillBeSent':
                        address=(params.get('request') or {}).get('url') or '';parsed=urlsplit(address)
                        if parsed.hostname:hosts.add(parsed.hostname)
                        if parsed.path.endswith('.m3u8') and len(result['media'])<80:
                            if {'url':address} not in result['media']:result['media'].append({'url':address})
                    elif method=='Network.responseReceived':
                        response=params.get('response') or {};parsed=urlsplit(response.get('url') or '')
                        if parsed.hostname=='oneplay.api.pptv.com' and parsed.path=='/ups-service/play' and response.get('status')==200:
                            play_requests.add(params['requestId'])
                    elif method=='Network.loadingFinished' and params.get('requestId') in play_requests:
                        send('Network.getResponseBody',{'requestId':params['requestId']},'playbody')
                    elif 'id' in event:
                        tag=pending.pop(event['id'],None);data=event.get('result') or {}
                        if tag=='version':result['user_agent']=data.get('userAgent')
                        elif tag=='playbody' and 'body' in data:
                            text=data['body']
                            if data.get('base64Encoded'):text=base64.b64decode(text).decode('utf8')
                            try:
                                if not text.lstrip().startswith('{'):text=text[text.index('(')+1:text.rfind(')')]
                                envelope=json.loads(text);program=(envelope.get('data') or {}).get('program')
                                if envelope.get('code')==0 and isinstance(program,dict) and program not in result['programs']:
                                    result['programs'].append(program)
                            except (ValueError,TypeError):pass
                        elif tag=='final-url':
                            result['final_url']=(data.get('result') or {}).get('value');break
                    if ready_at is None:
                        try:pp_select_media(result,target,duration)
                        except ExtractorError:pass
                        else:
                            ready_at=time.monotonic();send('Runtime.evaluate',{'expression':'location.href','returnByValue':True},'final-url')
                result['hosts']=sorted(hosts)
                # 先请求浏览器正常退出以释放缓存；Job 仍负责最后兜底结束本次进程树。
                try:send('Browser.close')
                except Exception:pass
            ctx.check_cancel()
            if result.get('final_url')!=url:
                _reject('PP 匿名页面未在时限内确认指定作品，或页面发生跳转。')
            pp_select_media(result,target,duration)
        finally:
            try:proc.wait(timeout=2)
            except subprocess.TimeoutExpired:pass
            if scope:scope.close()
            if proc.poll() is None:
                proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=3)
    ctx.diagnostics.append('PP：已关闭本次独立空配置浏览器；未读取用户会话。')
    import sys
    for host in result['hosts']:sys.audit('video_downloader.request','https://'+host+'/')
    evidence=os.environ.get('LOCAL_MEDIA_BROWSER_EVIDENCE')
    if evidence:
        import hashlib
        destination=Path(evidence);destination.mkdir(parents=True,exist_ok=True)
        (destination/('pp-'+hashlib.sha256(url.encode()).hexdigest()[:16]+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
    return result


class LocalPPPublicIE(InfoExtractor):
    IE_NAME = 'PP官方匿名播放器'
    _VALID_URL = r'https?://v\.pptv\.com/show/(?P<id>[A-Za-z0-9]+)\.html(?:[?#].*)?$'

    def __init__(self, downloader=None, ctx=None):
        super().__init__(downloader)
        self._ctx = ctx

    def _real_extract(self,url):
        if self._ctx is None:_reject('PP 匿名播放器需要下载任务上下文，请从链接下载页面重试。')
        self._downloader.cookiejar.clear()
        display_id=self._match_id(url)
        meta=pp_metadata(self._download_webpage(url,display_id),display_id)
        self._ctx.progress(3,'正在读取 PP 公开播放器，无需登录')
        result=pp_anonymous_discover(url,meta['id'],meta['duration'],self._ctx,
                                     use_system_proxy=self.get_param('proxy')!='')
        address=pp_select_media(result,meta['id'],meta['duration'])
        headers={'Referer':url,'User-Agent':result.get('user_agent') or 'Mozilla/5.0'}
        playlist=self._download_webpage(address,meta['id'],headers=headers)
        duration=clear_full_playlist(playlist,meta['duration'])
        formats,_=self._parse_m3u8_formats_and_subtitles(playlist,address,ext='mp4',entry_protocol='m3u8_native',headers=headers)
        if not formats:_reject('PP 公开播放器未返回可下载的普通媒体格式。')
        for item in formats:item['format_note']='官网匿名播放器当前提供的画质'
        return {**meta,'duration':duration,'formats':formats,'webpage_url':url,'http_headers':headers,
                'availability':'public','identity_evidence':'官方单集cid + oneplay program/media/resource编号 + rid + 全片时长'}
