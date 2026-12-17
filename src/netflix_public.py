"""Netflix Tudum 官方公开单视频；不处理登录后片库或受保护媒体。"""
import json,os,re,shutil,subprocess,tempfile,time,sys
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.networking.common import Request
from yt_dlp.utils import ExtractorError,parse_duration
from common import AppError,Cancelled,tool_path
from public_navigation import check_page_connection

HELPER_SHA256 = 'd5e595a6dfe7e26033ca007831a217cc31e537c77186dc2338236f1fac7f17aa'


def _edge():
    for root in (os.environ.get('PROGRAMFILES(X86)'),os.environ.get('PROGRAMFILES'),os.environ.get('LOCALAPPDATA')):
        if root and (p:=Path(root)/'Microsoft/Edge/Application/msedge.exe').is_file():return str(p)
    raise AppError('读取 Netflix 官方公开花絮需要本机已安装 Microsoft Edge；不需要登录账号。')

def player_interrupted(result,url):
    snap=result.get('snapshot') or {}
    if (result.get('main_status')!=200 or not result.get('critical_sdk_closed')
            or not result.get('browser_closed') or not result.get('profile_cleaned')
            or result.get('headers') or result.get('manifest_ids') or result.get('error')
            or any(result.get(k) for k in ('blocked_status','blocked','access_gate','cancelled','certificate_error','video_unavailable'))
            or len(snap.get('players') or [])!=1 or snap.get('url','').split('?')[0]!=url.split('?')[0]):
        return False
    return any(x.get('host')=='assets.nflxext.com' and '/cadmium-playercore-' in x.get('path','')
               and x.get('error')=='net::ERR_CONNECTION_CLOSED' for x in result.get('failed_requests',[]))


def observe_public_video(url,ctx,use_system_proxy=True,timeout=100):
    if urlsplit(url).hostname!='www.netflix.com' or not urlsplit(url).path.startswith('/tudum/videos/'):
        raise AppError('此公开读取路线只接受 Netflix Tudum 单视频页面。')
    helper=Path(__file__).resolve().parent/'tools/netflix_public_probe.cjs'
    import hashlib
    if not helper.is_file() or hashlib.sha256(helper.read_bytes()).hexdigest()!=HELPER_SHA256:
        raise AppError('网页辅助组件版本不匹配，请使用同一版本的完整便携包。')
    ctx.check_cancel();browser=_edge()
    folder=Path(tempfile.mkdtemp(prefix='xuanji-netflix-public-'));proc=None
    request=folder/'input.json';response=folder/'output.json';result={}
    try:
        request.write_text(json.dumps({'url':url,'browser':browser,'use_system_proxy':use_system_proxy,'profileInfoFile':str(folder/'profile.json'),'cancelFile':str(folder/'cancel')}),'utf8')
        proc=subprocess.Popen([tool_path('node'),str(helper),str(request),str(response)],
                              stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        started=time.monotonic()
        while proc.poll() is None:
            ctx.check_cancel()
            if time.monotonic()-started>timeout:raise AppError('Netflix 官方公开播放器读取超时，未取得本条视频。')
            time.sleep(.1)
        if not response.is_file():raise AppError('官方公开播放器未返回结果，请确认完整便携包和 Microsoft Edge 可用。')
        result=json.loads(response.read_text('utf8'))
        for host in result.get('hosts',[]):sys.audit('video_downloader.request','https://'+host+'/')
        evidence=os.environ.get('LOCAL_MEDIA_BROWSER_EVIDENCE')
        if evidence:
            import hashlib
            destination=Path(evidence);destination.mkdir(parents=True,exist_ok=True)
            (destination/('netflix-'+hashlib.sha256(url.encode()).hexdigest()[:12]+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
        snapshot=result.get('snapshot') or {};players=snapshot.get('players') or []
        if result.get('blocked_status'):
            status=result['blocked_status'];error=AppError('来源站点限制了请求频率，请稍后再试。' if status==429 else '来源站点拒绝访问，未取得公开媒体。',f'HTTP {status}')
            error.code='rate_limited' if status==429 else 'access_denied';raise error
        if result.get('certificate_error'):
            error=AppError('无法验证官方页面的安全证书，未继续读取。',str(result.get('error')));error.code='certificate_error';raise error
        if result.get('access_gate'):
            error=AppError('官方公开页面要求完成访问验证，本次未取得视频。');error.code='browser_challenge';raise error
        check_page_connection(result,url)
        if result.get('browser_closed') and len(players)==1 and players[0]['id'] in result.get('manifest_ids',[]) and result.get('headers'):
            return result
        if player_interrupted(result,url):
            error=AppError('Netflix 公开花絮页已打开，但播放器脚本连接中断，未取得媒体。请稍后重试。','net::ERR_CONNECTION_CLOSED')
            error.code='connection_error'
            raise error
        if result.get('error') and 'net::ERR_' in result['error']:
            error=AppError('连接官方公开页面时中断，未取得视频。请稍后重试。',result['error']);error.code='connection_error';raise error
        raise AppError('Netflix 官方公开页面未提供可确认属于当前作品的普通媒体；不处理登录片库或 DRM 内容。',json.dumps({k:result.get(k) for k in ('error','page_errors','failed_requests')},ensure_ascii=False))
    finally:
        if proc and proc.poll() is None:
            # 浏览器先按协议信号退出；仅在无响应时结束本次Node父进程树。
            (folder/'cancel').write_text('cancel','ascii')
            try:proc.wait(5)
            except subprocess.TimeoutExpired:
                if os.name=='nt':subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
                else:proc.terminate()
                try:proc.wait(4)
                except subprocess.TimeoutExpired:ctx.diagnostics.append('Netflix：本次辅助进程结束状态尚未确认。')
        info_file=folder/'profile.json'
        if info_file.is_file():
            try:
                owned=Path(json.loads(info_file.read_text('utf8'))['profile'])
                if owned.resolve().parent==Path(tempfile.gettempdir()).resolve() and owned.name.startswith('xuanji-netflix-playwright-'):
                    try:shutil.rmtree(owned)
                    except FileNotFoundError:pass
                    except OSError:ctx.diagnostics.append('Netflix：本次浏览器部分缓存仍被系统占用。')
            except (OSError,ValueError,KeyError):ctx.diagnostics.append('Netflix：本次临时配置清理记录不完整。')
        assert folder.resolve().parent==Path(tempfile.gettempdir()).resolve() and folder.name.startswith('xuanji-netflix-public-')
        deadline=time.monotonic()+3
        while folder.exists():
            try:shutil.rmtree(folder)
            except OSError as error:
                if time.monotonic()>deadline:
                    ctx.diagnostics.append('Netflix：本次临时浏览器缓存清理未完成。'+str(error));break
                time.sleep(.1)


def clear_header(data,expected_duration,ctx,folder,index):
    if not 32<=len(data)<=65536 or not data[4:8]==b'ftyp':return None
    if any(marker in data for marker in (b'encv',b'enca',b'pssh',b'tenc',b'senc')):return None
    # 官方初始化范围可能在第一个moof中途结束。只向探针提供完整初始化盒，
    # 时长仍来自实际sidx，避免不完整片段使可用轨道被误判为空。
    import struct
    position=0
    while position+8<=len(data):
        size,kind=struct.unpack_from('>I4s',data,position);header=8
        if size==1:
            if position+16>len(data):return None
            size=struct.unpack_from('>Q',data,position+8)[0];header=16
        if kind in (b'moof',b'mdat'):
            data=data[:position];break
        if size<header or position+size>len(data):return None
        position+=size
    path=folder/f'header-{index}.mp4';path.write_bytes(data)
    try:
        raw=ctx.run([tool_path('ffprobe'),'-v','error','-protocol_whitelist','file,pipe,data','-show_streams','-show_format','-of','json',str(path)],timeout=15,stdout_only=True)
        info=json.loads(raw);streams=info.get('streams') or []
        if len(streams)!=1:return None
        stream=streams[0];duration=float(info.get('format',{}).get('duration') or stream.get('duration') or 0)
        if not expected_duration or abs(duration-expected_duration)>max(2,expected_duration*.01):return None
        if stream.get('codec_tag_string') not in ('avc1','avc3','hvc1','hev1','mp4a'):return None
        return stream
    except Cancelled:raise
    except (AppError,ValueError,TypeError):return None


class NetflixTudumPublicIE(InfoExtractor):
    IE_NAME='Netflix 官方公开花絮'
    _VALID_URL=r'https?://www\.netflix\.com/tudum/videos/(?P<id>[^/?#]+)(?:[?#].*)?'
    def __init__(self,ydl,ctx):super().__init__(ydl);self.ctx=ctx
    def _real_extract(self,url):
        self.ctx.progress(0,'正在读取官方公开花絮（将短暂打开 Edge，完成后自动关闭）')
        observer=getattr(self._downloader,'connection_window',None)
        args=(url,self.ctx,self._downloader.params.get('proxy')!='')
        result=observer.open_page(observe_public_video,*args) if observer else observe_public_video(*args)
        snapshot=result['snapshot'];player=snapshot['players'][0]
        if snapshot['url'].split('?',1)[0].rstrip('/')!=url.split('?',1)[0].rstrip('/'):raise ExtractorError('公开播放器跳转到了其他内容，未取得本条作品。',expected=True)
        objects=[x for x in snapshot['jsonld'] if isinstance(x,dict) and x.get('@type')=='VideoObject']
        if len(objects)!=1:raise ExtractorError('无法核实当前公开花絮的声明时长。',expected=True)
        duration=parse_duration(objects[0].get('duration'));formats=[];headers={'Referer':url,'User-Agent':snapshot['ua']}
        with tempfile.TemporaryDirectory(prefix='xuanji-netflix-headers-') as temporary:
            for index,address in enumerate(result['headers']):
                self.ctx.check_cancel()
                with self._downloader.urlopen(Request(address,headers=headers)) as response:data=response.read(65537)
                stream=clear_header(data,duration,self.ctx,Path(temporary),index)
                if not stream:continue
                parts=urlsplit(address);full_path=re.sub(r'/range/0-\d+$','',parts.path)
                full=urlunsplit((parts.scheme,parts.netloc,full_path,parts.query,''))
                video=stream['codec_type']=='video'
                formats.append({'url':full,'format_id':('video-' if video else 'audio-')+str(index),'ext':'mp4' if video else 'm4a',
                                'width':stream.get('width'),'height':stream.get('height'),'tbr':float(stream.get('bit_rate') or 0)/1000,
                                'vcodec':stream['codec_name'] if video else 'none','acodec':'none' if video else stream['codec_name'],
                                'http_headers':headers})
        if not any(f['vcodec']!='none' for f in formats) or not any(f['acodec']!='none' for f in formats):raise ExtractorError('当前公开播放器没有同时提供完整、未加密的视频轨和音轨。',expected=True)
        self.ctx.diagnostics.append('Netflix：已核对官方公开花絮编号、声明时长及普通轨道；不包含订阅片库。')
        return {'id':player['id'],'title':player['title'],'duration':duration,'webpage_url':url,'formats':formats,'http_headers':headers}
