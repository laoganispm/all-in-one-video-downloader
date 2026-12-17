"""仅重建明确请求的Prime官方公开预告，不将预告冒充影视正片。"""
import hashlib,json,os,re,shutil,subprocess,sys,tempfile,time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit,parse_qs,urljoin
import xml.etree.ElementTree as ET
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.networking.common import Request
from yt_dlp.utils import ExtractorError,parse_duration
from common import AppError,Cancelled,tool_path
from public_navigation import check_page_connection

HELPER_SHA256='b30698eab163c959540a059bad3761726595d3eb05f35e92c9364018294a600f'

def validate_url(url):
    p=urlsplit(url)
    if (p.scheme!='https' or p.netloc!='www.primevideo.com' or p.fragment or
            not re.fullmatch(r'/detail/[A-Z0-9]{10,32}/?',p.path) or
            parse_qs(p.query,keep_blank_values=True).get('autoplay')!=['trailer']):
        raise AppError('此路线只接受Prime Video官方“Watch trailer”公开预告链接，不处理影视正片。')
    return p.path.rstrip('/').split('/')[-1]

def detail_page(url):
    """普通详情页只用于寻找页面主动提供的公开预告链接。"""
    try:
        p=urlsplit(url)
        keys=set(parse_qs(p.query,keep_blank_values=True))
        if (p.scheme!='https' or p.netloc!='www.primevideo.com' or p.fragment
                or not re.fullmatch(r'/detail/[A-Z0-9]{10,32}/?',p.path)
                or not keys.issubset({'ref_', 'jic', 'language', 'tag', 'ref', 'linkCode'})):
            return None
        return 'https://www.primevideo.com'+p.path.rstrip('/')
    except ValueError:
        return None

def _trailer_failure(message,code='no_media'):
    error=AppError(message)
    error.code=code
    raise error

class _TrailerButton(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical=[]
        self.buttons=[]
        self.owner=False
        self.labels=0
        self.inert=0

    def handle_starttag(self,tag,attrs):
        if tag in ('template','noscript','svg'):
            self.inert+=1
        if self.inert:return
        a=dict(attrs)
        if len(a)!=len(attrs):
            if tag in ('label','a','link') and (self.owner or a.get('data-testid')=='trailer-button'):
                self.buttons.append(None)
            return
        if tag=='link' and a.get('rel')=='canonical':
            self.canonical.append(detail_page(a.get('href') or ''))
        if tag=='label':
            self.owner=a.get('data-testid')=='trailer-button' and a.get('data-automation-id')=='trailer-button'
            if self.owner:self.labels+=1
        elif tag=='a' and self.owner:
            target=a.get('href') or ''
            # 限定官方按钮的相对路径，不执行页面脚本，不复用跟踪或会话参数。
            if (not re.fullmatch(r'/detail/[A-Z0-9]{10,32}/?\?[^#\s]+',target)
                    or set(parse_qs(urlsplit(target).query,keep_blank_values=True))-{'autoplay','ref_'}):
                self.buttons.append(None);return
            try:ident=validate_url('https://www.primevideo.com'+target)
            except (AppError,ValueError):ident=None
            self.buttons.append(ident)

    def handle_endtag(self,tag):
        if tag in ('template','noscript','svg') and self.inert:self.inert-=1
        if not self.inert and tag=='label':self.owner=False

def match_detail_trailer(requested,actual,document):
    original,landed=detail_page(requested),detail_page(actual)
    if not original or not landed:
        if urlsplit(actual).netloc=='www.primevideo.com' and urlsplit(actual).path.endswith(('/servicerestricted','/servicerestricted/')):
            _trailer_failure('Prime Video 提示当前地区无法使用该服务。','region_restricted')
        _trailer_failure('Prime Video 详情页已跳转，未确认作品归属。','parser_response_changed')
    # 首页的 10 位 ASIN 会由官网转到作品的 26 位规范地址。普通作品编号必须保持一致。
    if original!=landed and not (re.fullmatch('B[A-Z0-9]{9}',original.split('/')[-1]) and len(landed.split('/')[-1])==26):
        _trailer_failure('详情页跳转到了其他作品，已停止读取。','parser_response_changed')
    if re.search(r'<title[^>]*>\s*(?:Amazon Sign In|Robot Check|Access Denied|Captcha|Just a moment)',document,re.I):
        _trailer_failure('Prime Video 要求访问验证，未取得公开预告。','browser_challenge')
    doc=_TrailerButton()
    doc.feed(document);doc.close()
    if doc.canonical!=[landed]:
        _trailer_failure('无法确认 Prime Video 详情页属于当前作品，已停止读取。','parser_response_changed')
    if not doc.labels:
        _trailer_failure('本页未找到官方公开预告按钮。仅支持免费预告，不下载正片。')
    if doc.labels!=1 or len(doc.buttons)!=1 or not doc.buttons[0] or doc.owner:
        _trailer_failure('无法确定唯一的公开预告。请粘贴官网“观看预告片”按钮的链接。','parser_response_changed')
    return 'https://www.primevideo.com/detail/'+doc.buttons[0]+'?autoplay=trailer'

def resolve_detail(ydl,url,ctx):
    page=detail_page(url)
    if not page:return url
    ctx.check_cancel()
    ctx.progress(0,'正在核对 Prime Video 详情页的公开预告按钮')
    with ydl.urlopen(Request(page,headers={'Accept':'text/html'})) as response:
        if response.headers.get('Content-Type','').partition(';')[0].strip().lower()!='text/html':
            _trailer_failure('Prime Video 未返回可识别的作品详情页。','parser_response_changed')
        raw=response.read(6*1024*1024+1)
        if len(raw)>6*1024*1024:
            _trailer_failure('作品详情页过大，已停止读取。','page_load_incomplete')
        ctx.check_cancel()
        address=match_detail_trailer(page,response.url,raw.decode('utf-8-sig',errors='replace'))
    ctx.diagnostics.append('已核对官方预告按钮，预告编号为 '+validate_url(address))
    return address

def bound_manifest(result,url):
    wanted=validate_url(url);snapshot=result.get('snapshot') or {}
    actual=urlsplit(snapshot.get('url') or '')
    if actual.scheme=='https' and actual.netloc=='www.primevideo.com':
        if re.fullmatch(r'/(?:region/[a-z]{2}/)?servicerestricted/?',actual.path):
            error=AppError('Prime Video 提示当前地区无法使用该服务，未取得公开预告。')
            error.code='region_restricted';raise error
        if result.get('main_status')==503:
            error=AppError('Prime Video 服务暂时不可用（HTTP 503），请稍后重试。')
            error.code='source_http_error';raise error
        if (actual.path.rstrip('/').split('/')[-1]==wanted and not snapshot.get('videos')
                and 'This video is currently unavailable' in (snapshot.get('text') or '').splitlines()):
            error=AppError('Prime Video 已标明这部作品当前不可用，未取得公开预告。')
            error.code='no_media';raise error
    if actual.scheme!='https' or actual.netloc!='www.primevideo.com' or actual.path.rstrip('/').split('/')[-1]!=wanted:
        raise AppError('官方页面跳转到了其他内容，未取得本条公开预告。')
    gtis=snapshot.get('gtis') or [];videos=snapshot.get('videos') or []
    # 同一预告旁可能保留尚未加载的空元素。任何有时长、已开始播放、状态不明或加密的
    # 元素都不能据此忽略。独立核对作品、清单和时长仍然必需。
    if len(videos)==2:
        videos=[v for v in videos if not (v.get('readyState')==0 and 'duration' in v
                and v['duration'] is None and v.get('currentTime')==0 and v.get('media_keys') is False)]
    if len(gtis)!=1 or len(videos)!=1 or videos[0].get('media_keys') is not False:
        raise AppError('无法确认唯一的普通公开预告播放器，不处理受保护媒体。')
    duration=videos[0].get('duration')
    if not isinstance(duration,(int,float)) or not 0<duration<=1800 or videos[0].get('readyState',0)<2:
        raise AppError('公开预告播放器尚未就绪，未确认真实时长。')
    playback=[p for p in result.get('playback',[]) if p.get('title_id')==gtis[0] and p.get('status')==200]
    candidates=[]
    for address in result.get('manifest_responses',[]):
        p=urlsplit(address)
        if (p.scheme!='https' or not p.hostname or p.netloc!=p.hostname or p.fragment
                or not p.path.endswith('.mpd') or not (p.hostname.endswith('.pv-cdn.net')
                or re.fullmatch(r'a[0-9]{1,4}avoddashs3ww-a\.akamaihd\.net',p.hostname))):continue
        # 仅用播放器确实收到的清单。按播放响应中的域名和路径逐条匹配，保留播放器的签发参数。
        if any(q.scheme==p.scheme and q.netloc.lower()==p.netloc and q.path==p.path
               for row in playback for m in row.get('manifests',[]) for q in (urlsplit(m.get('url','')),)):
            if address not in candidates:candidates.append(address)
    if len(candidates)!=1 or not result.get('browser_closed'):
        raise AppError('未取得唯一对应本条作品的公开播放清单，或临时浏览器尚未关闭。')
    return candidates[0],float(duration),snapshot.get('title') or wanted

def clear_manifest(data,address,expected_duration):
    try:root=ET.fromstring(data)
    except ET.ParseError as e:raise AppError('官方公开预告清单格式异常。',str(e)) from None
    if root.tag!='{urn:mpeg:dash:schema:mpd:2011}MPD' or root.get('type','static')!='static':
        raise AppError('当前清单不是可校验的固定时长公开预告。')
    if root.findall('.//{*}ContentProtection'):
        raise AppError('此播放清单包含加密保护，本功能不处理。')
    duration=parse_duration(root.get('mediaPresentationDuration'))
    if not duration or abs(duration-expected_duration)>max(1,expected_duration*.01):
        raise AppError('公开预告声明时长与实际播放器不一致，已停止下载。')
    for element in root.iter():
        if any('xlink' in k.lower() for k in element.attrib):raise AppError('公开清单包含未核实的外部引用。')
        if element.tag.endswith('}BaseURL') and element.text:
            p=urlsplit(urljoin(address,element.text.strip()))
            if p.scheme!='https' or p.netloc.lower()!=urlsplit(address).netloc.lower():
                raise AppError('公开预告轨道跳转到了未核实的媒体来源。')
    return root,float(duration)

def observe_public_trailer(url,ctx,use_system_proxy=True,timeout=100):
    validate_url(url)
    from netflix_public import _edge
    try:browser=_edge()
    except AppError:raise AppError('读取Prime官方公开预告需要本机已安装Microsoft Edge；不需要登录账号。') from None
    helper=Path(__file__).resolve().parent/'tools/prime_public_probe.cjs'
    if not helper.is_file() or hashlib.sha256(helper.read_bytes()).hexdigest()!=HELPER_SHA256:
        raise AppError('网页辅助组件版本不匹配，请使用同一版本的完整便携包。')
    ctx.check_cancel();folder=Path(tempfile.mkdtemp(prefix='xuanji-prime-control-'));proc=None
    try:
        request=folder/'input.json';response=folder/'output.json'
        request.write_text(json.dumps({'url':url,'browser':browser,'use_system_proxy':use_system_proxy,'cancelFile':str(folder/'cancel'),'profileInfoFile':str(folder/'profile.json')}),'utf8')
        proc=subprocess.Popen([tool_path('node'),str(helper),str(request),str(response)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        started=time.monotonic()
        while proc.poll() is None:
            ctx.check_cancel()
            if time.monotonic()-started>timeout:raise AppError('Prime官方公开预告读取超时，未取得本条视频。')
            time.sleep(.1)
        if not response.is_file():raise AppError('Prime公开播放器未返回结果，请确认完整便携包和Microsoft Edge可用。')
        result=json.loads(response.read_text('utf8'))
        for host in result.get('hosts',[]):sys.audit('video_downloader.request','https://'+host+'/')
        evidence=os.environ.get('LOCAL_MEDIA_BROWSER_EVIDENCE')
        if evidence:
            directory=Path(evidence);directory.mkdir(parents=True,exist_ok=True)
            (directory/('prime-'+hashlib.sha256(url.encode()).hexdigest()[:12]+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
        if result.get('certificate_error'):
            error=AppError('无法验证官方页面的安全证书，未继续读取。');error.code='certificate_error';raise error
        if result.get('blocked'):
            result['main_status']=result.get('blocked_status') or result.get('main_status')
            error=AppError('来源站点限制了请求频率，请稍后再试。' if result.get('main_status')==429 else '来源站点拒绝访问，未取得公开预告。')
            error.code='rate_limited' if result.get('main_status')==429 else 'access_denied';raise error
        if result.get('video_unavailable'):
            error=AppError('当前官方公开预告不可播放；未替换为正片或推荐视频。');error.code='no_media';raise error
        if result.get('access_gate'):
            error=AppError('官方页面未提供可播放的公开预告，或要求完成访问验证。');error.code='access_denied';raise error
        check_page_connection(result,url)
        if result.get('error') and 'net::ERR_' in result['error']:
            error=AppError('连接官方公开页面时中断，未取得预告。',result['error']);error.code='connection_error';raise error
        bound_manifest(result,url)
        return result
    finally:
        if proc and proc.poll() is None:
            (folder/'cancel').write_text('cancel','ascii')
            try:proc.wait(5)
            except subprocess.TimeoutExpired:
                if os.name=='nt':subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
                else:proc.terminate()
                try:proc.wait(4)
                except subprocess.TimeoutExpired:ctx.diagnostics.append('Prime：本次辅助进程结束状态尚未确认。')
        info=folder/'profile.json'
        if info.is_file():
            try:
                owned=Path(json.loads(info.read_text('utf8'))['profile'])
                if owned.resolve().parent==Path(tempfile.gettempdir()).resolve() and owned.name.startswith('xuanji-prime-public-'):
                    deadline=time.monotonic()+3
                    while owned.exists():
                        try:shutil.rmtree(owned)
                        except FileNotFoundError:break
                        except OSError:
                            if time.monotonic()>=deadline:
                                ctx.diagnostics.append('Prime：本次临时浏览器缓存清理未完成。');break
                            time.sleep(.1)
            except (OSError,ValueError,KeyError):ctx.diagnostics.append('Prime：临时配置清理记录不完整。')
        assert folder.resolve().parent==Path(tempfile.gettempdir()).resolve() and folder.name.startswith('xuanji-prime-control-')
        try:shutil.rmtree(folder)
        except OSError:ctx.diagnostics.append('Prime：本次临时控制目录清理未完成。')

class PrimePublicTrailerIE(InfoExtractor):
    IE_NAME='Prime官方公开预告'
    _VALID_URL=r'https://www\.primevideo\.com/detail/(?P<id>[A-Z0-9]{10,32})'
    @classmethod
    def suitable(cls,url):
        if detail_page(url):return True
        try:validate_url(url);return True
        except (AppError,ValueError):return False
    def __init__(self,ydl,ctx):super().__init__(ydl);self.ctx=ctx
    def _real_extract(self,url):
        url=resolve_detail(self._downloader,url,self.ctx)
        identifier=validate_url(url)
        self.ctx.progress(0,'正在读取官方公开预告（将短暂打开Edge，完成后自动关闭）')
        observer=getattr(self._downloader,'connection_window',None)
        args=(url,self.ctx,self._downloader.params.get('proxy')!='')
        result=observer.open_page(observe_public_trailer,*args) if observer else observe_public_trailer(*args)
        address,duration,title=bound_manifest(result,url)
        with self._downloader.urlopen(Request(address,headers={'Referer':url})) as response:
            if urlsplit(response.url)[:3]!=urlsplit(address)[:3]:
                raise AppError('公开预告清单跳转到另一份资源，已停止下载。')
            data=response.read(2*1024*1024+1)
        if len(data)>2*1024*1024:raise ExtractorError('公开预告清单大小异常，已停止处理。',expected=True)
        root,duration=clear_manifest(data,address,duration)
        formats,subtitles=self._parse_mpd_formats_and_subtitles(root,mpd_id='public-trailer',mpd_base_url=urljoin(address,'.'),mpd_url=address)
        if any(f.get('has_drm') for f in formats) or not any(f.get('height') for f in formats) or not any(f.get('vcodec')=='none' for f in formats):
            raise ExtractorError('公开预告没有同时提供可确认的普通音视频轨道。',expected=True)
        for item in formats:
            for raw in [item.get('url'),*(f.get('url') for f in item.get('fragments',[]))]:
                if raw and urlsplit(urljoin(address,raw)).netloc.lower()!=urlsplit(address).netloc.lower():
                    raise ExtractorError('媒体轨道不属于已核实的官方清单来源。',expected=True)
        return {'id':identifier,'title':title+' · 官方公开预告','duration':duration,'formats':formats,'subtitles':subtitles,'webpage_url':url}
