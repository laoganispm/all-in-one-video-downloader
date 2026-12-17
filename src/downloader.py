"""直接访问所选来源站点，使用 yt-dlp 解析并保存媒体。"""
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, unquote, quote
import urllib.request, urllib.error, json, time, uuid, os, hashlib, re, types, subprocess, socket, sys
from common import AppError, Cancelled, TaskContext, tool_path, output_path, APP_VERSION

DIRECT_EXT={'.mp4','.mkv','.webm','.mov','.m4v','.ts','.mpg','.mpeg','.m2v','.mts','.m2ts','.flv','.mp3','.m4a','.wav','.flac','.ogg','.opus','.jpg','.jpeg','.png','.webp','.gif','.srt','.vtt','.pdf'}

def source_issue(url):
    """视频号现由专用解析器处理；其他站点是否支持由实际解析结果判断。"""
    return None

def require_supported_source(url):
    from download_plan import require_maintained
    require_maintained(url)
    from wechat import is_wechat_url
    from publisher_editions import is_topic_page
    if is_topic_page(url):
        message = '这是优酷的多节目专题，页首可能只播放推荐片段。请打开想保存的单部作品，再复制该作品的网址。'
        error = AppError(message)
        error.code = 'ambiguous_media'
        raise error
    if is_wechat_url(url):raise AppError('该地址跳转到了视频号分享页。请直接粘贴视频号分享链接，使用专用授权下载。')
    host = (urlsplit(url).hostname or '').rstrip('.').lower()
    if host in ('vod.kankan.com', 'pubnet.sandai.net'):
        import ipaddress
        try:
            answers = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            ips = {ipaddress.ip_address(row[4][0].split('%')[0]) for row in answers}
        except (OSError, ValueError):
            return
        if ips and all(ip.is_loopback or ip.is_link_local for ip in ips):
            message = '迅雷看看旧地址当前解析到本机或本地网络，无法从该地址取得公网视频。可粘贴发行方提供的新作品链接。'
            error = AppError(message, host + ' → ' + ', '.join(sorted(map(str, ips))))
            error.code = 'legacy_media_unavailable'
            raise error

def download_failure(exc,url):
    """保留原始错误，并将明确的失败原因转换为可操作的中文。"""
    chain=[];pending=[exc]
    while pending and len(chain)<12:
        error=pending.pop(0)
        if not isinstance(error,BaseException) or any(error is prior for prior in chain):continue
        chain.append(error)
        pending.extend([getattr(error,'__cause__',None),getattr(error,'cause',None),getattr(error,'reason',None)])
        info=getattr(error,'exc_info',None)
        if isinstance(info,tuple) and len(info)>1:pending.append(info[1])
    raw='\n'.join(str(error) for error in chain);lower=raw.lower()
    app_error=next((error for error in chain if isinstance(error,AppError)),None)
    source_explanation=next((str(error) for error in chain if type(error).__name__=='ExtractorError' and getattr(error,'expected',False) and re.search(r'[\u4e00-\u9fff]',str(error))),None)
    status=next((getattr(error,'status',None) or getattr(error,'code',None) for error in chain if isinstance(getattr(error,'status',None) or getattr(error,'code',None),int)),None)
    if status is None:
        match=re.search(r'http error\s+(\d{3})',lower)
        if match:status=int(match[1])
    os_error=next((e for e in chain if isinstance(e,OSError) and (getattr(e,'errno',None) in (13,28,36) or getattr(e,'winerror',None) in (5,39,112,206))),None)
    if os_error:
        from common import filesystem_error
        converted=filesystem_error(os_error);code,message=getattr(converted,'code','file_error'),converted.message
    elif app_error:code,message=getattr(app_error,'code','processing_error'),app_error.message
    elif (urlsplit(url).hostname in ('www.bilibili.tv','bilibili.tv') and
          ('the area is inaccessible' in lower or '10003003' in lower or any(type(error).__name__=='GeoRestrictedError' for error in chain))):
        code,message='region_restricted','哔哩哔哩国际版提示该作品在当前出口所在地区不可用。请检查代理是否将国际版网页、播放接口和媒体文件分配到同一出口。'
    elif status==412:
        code,message='precondition_failed','来源站点未接受当前请求（HTTP 412）。请检查原链接是否可播放，以及网页和播放接口的网络分流是否一致。'
    elif status==405:
        code,message='method_not_allowed','来源站点不接受当前请求方式（HTTP 405）。请尝试该作品的公开播放页。'
    elif status==451:
        code,message='http_451','来源站点因法律原因未提供这条内容（HTTP 451）。更改画质或重新登录无法解决，请选择其他公开作品。'
    elif 'requested format is not available' in lower:
        code,message='no_downloadable_format','当前画质下没有可下载的格式。若已设置清晰度上限，可改选“最佳可用”后重试。'
    elif 'incompleteread' in lower or 'bytes read,' in lower and 'more expected' in lower:
        code,message='incomplete_response','站点响应中途断开，未取得完整内容。请稍后重试。'
    elif source_explanation:
        code,message='source_explanation',source_explanation[:500]
    elif any(type(error).__name__=='HaokanMissingMediaError' for error in chain):
        code,message='no_media','来源页面两次均未返回这条视频的信息。可能是内容失效或临时响应异常，未取得可下载视频。'
    elif 'known to use drm protection' in lower:
        code,message='static_site_rule','当前解析器按站点规则拒绝处理，尚未读取实际媒体。这不代表所请求的视频已经确认带有 DRM；当前版本未提供该页面的公开下载路线。'
    elif 'drm protected' in lower:
        code,message='protected_media','当前返回的媒体格式受 DRM 保护，未取得可直接下载的普通媒体格式。登录或更换 Cookie 不保证能够解决。'
    elif 'fragment' in lower and any(x in lower for x in ('not found','unable to continue','giving up after')):
        code,message='fragment_unavailable','部分视频分片未能下载，已停止处理，未将缺失片段的文件计为成功。请稍后重试。'
    elif any(text in lower for text in ('video has not been found','video has been deleted','this video is no longer available')):
        code,message='not_found','来源站点未找到这条视频，或视频已被删除。请重新获取当前可以播放的作品链接。'
    elif (any(type(error).__name__ == 'GeoRestrictedError' for error in chain)
          or any(reason in lower for reason in ('not available from your location', 'geo restriction',
                 'not available in your country', 'has not made this video available in your country'))):
        code,message='region_restricted','发布方限制了这条视频的播放地区，当前地区无法下载。'
    elif 'cookies (not necessarily logged in)' in lower and 'fresh cookies' not in lower:
        code,message='anonymous_session_required','来源要求有效的浏览器会话，未明确要求登录。当前匿名解析未取得视频；这不是解码失败。'
    elif (urlsplit(url).hostname in ('youku.com','www.youku.com','v.youku.com','player.youku.com')
          and (reason := re.search(r'youku server reported error (-600[45])\b', lower))):
        code,message='playback_restricted',f'优酷限制了本次播放请求（{reason[1]}）。如果作者也在其他平台公开发布了这部作品，可粘贴作者给出的另一条作品链接。'
    elif 'fresh cookies' in lower:
        code,message='cookies_required','当前公开解析请求未获站点接受。解析器提示需要更新会话，但尚不能据此判断必须登录；本次未取得视频。'
        if (urlsplit(url).hostname or '') in ('www.douyin.com','v.douyin.com','douyin.com','m.douyin.com','www.iesdouyin.com','iesdouyin.com'):
            message='抖音未向当前会话提供视频。请确认作品仍可公开播放，重新复制该视频的分享链接后再试。'
    elif 'ip address is blocked' in lower:
        code,message='ip_access_restricted','解析器报告访问受限，本次未取得视频。可能与网络地区或链接有效性有关；请确认原页面当前可播放，不能仅凭此提示认定 IP 被封或必须登录。'
    elif 'empty media response' in lower:
        code,message='no_media','来源站点返回了空的媒体数据，未取得这条作品。可能与公开可见性或页面接口变化有关；请尝试另一条当前可公开播放的链接。'
    elif any(text in lower for text in ('protected by a password','video password')):
        code,message='password_protected','这条视频设置了访问密码，公开下载路线无法读取。请改用公开作品链接。'
    elif (any(text in lower for text in ('subscribers only','subscription required','premium only','purchase required'))
          or ('[youtube]' in lower and 'members-only content' in lower)):
        code,message='subscription_required','来源明确要求订阅或购买，本次未取得公开播放格式。当前公开路线不处理这类受限内容。'
    elif 'phantomjs not found' in lower:
        code,message='legacy_runtime_missing','该站点的现有解析规则依赖旧版脚本运行器，当前便携包没有这一组件；这不是解码失败或登录失效。'
    elif any(text in lower for text in (
        'sign in to confirm you’re not a bot', "sign in to confirm you're not a bot",
        'confirm you’re not a bot', "confirm you're not a bot", 'confirm you are not a bot',
        'verify you’re not a bot', "verify you're not a bot", 'verify you are not a bot',
        'cloudflare anti-bot challenge', 'blocked by an anti-bot',
    )):
        code,message='browser_challenge','来源站点要求完成访问验证，当前匿名访问未通过，未取得视频。这不是画质或解码问题，也不能据此认定必须登录。请稍后重试或检查网络连接。'
    elif 'private video' in lower and '[youtube]' in lower:
        code,message='private','发布者已将这条 YouTube 视频设为私密，当前无法公开下载。请选择其他公开作品。'
    elif any(text in lower for text in ('account authentication is required','only works when logged-in','login required','login-required','sign in to confirm','please sign in','log in to access','only available for registered users')):
        code,message='login_required','当前公开解析路线遇到登录或身份验证限制，未取得视频；这不代表该站点的所有公开视频都需要登录。'
    elif 'impersonat' in lower and any(text in lower for text in ('not available','are available','not installed','unavailable')):
        code,message='protocol_component_missing','当前解析组件缺少此站点要求的浏览器协议支持。请使用完整便携包，并在任务详情中查看缺失组件。'
    elif any(text in lower for text in ('no video formats found',"can't find any video",'no video could be found')):
        code,message='no_media','未从该页面取得可下载的视频。可能是内容限制或解析规则变化；请尝试另一条公开视频链接。'
    elif 'unexpected response from webpage' in lower or 'unable to extract' in lower or ('json' in lower and 'nonetype' in lower):
        code,message='parser_response_changed','当前解析器无法处理站点返回的内容。可能是页面变化或访问限制，具体原因请查看任务详情。'
    elif 'unsupported url' in lower or any(type(error).__name__=='UnsupportedError' for error in chain):
        code,message='unsupported_url','当前版本无法解析这个页面。请更换受支持的媒体页面，或使用可直接访问的媒体文件链接。'
    elif status in (401,403):code,message='access_denied',f'来源站点拒绝访问（HTTP {status}），当前未取得可下载内容。响应未明确原因，不能仅凭这个状态判断需要登录。'
    elif status in (404,410):code,message='not_found',f'来源地址不存在或已失效（HTTP {status}）。请重新获取链接。'
    elif status==429:code,message='rate_limited','来源站点限制了请求频率（HTTP 429），请稍后再试。'
    elif status and 500<=status<=599:code,message='source_http_error',f'来源服务返回异常状态（HTTP {status}），当前未取得媒体。可能是访问限制或服务暂时异常，请稍后重试。'
    elif any(isinstance(error,(TimeoutError,socket.timeout)) for error in chain) or 'timed out' in lower:
        code,message='timeout','连接来源站点超时，请检查网络或稍后重试。'
    elif 'certificate verify failed' in lower:code,message='certificate_error','无法验证来源站点的安全证书。请检查系统时间和网络代理设置。'
    elif ('unexpected_eof_while_reading' in lower or ('ssl' in lower and 'eof occurred' in lower)
          or ('curl: (35)' in lower and any(x in lower for x in ('connection was aborted','connection was reset','connection reset by peer')))
          or ('ssl' in lower and any(text in lower for text in ('connection closed abruptly','ssl_error_syscall')))):
        code,message='tls_connection_error','与来源站点建立安全连接时被中断，当前未取得媒体。请检查网络；若使用了系统代理，可在“高级选项 → 网络连接”中尝试“直接连接”。此错误不能据此认定需要登录。'
    elif any(isinstance(error,socket.gaierror) for error in chain) or 'name resolution' in lower or 'getaddrinfo failed' in lower:
        code,message='dns_error','无法解析来源站点地址，请检查网址和网络连接。'
    elif any(isinstance(error,ConnectionError) for error in chain) or any(text in lower for text in ('connectionreseterror','connection reset','connection was reset','connection aborted')):code,message='connection_error','与来源站点的连接中断，请检查网络或系统代理后重试。'
    elif '[youtube]' in lower and re.search(r': (?:this video is unavailable|video unavailable)[.!]?\s*$', lower, re.MULTILINE):
        code,message='video_unavailable','YouTube 提示这条视频当前不可播放。可查看作者是否提供了其他公开作品链接。'
    else:code,message='unknown','未能完成链接处理，请展开任务详情查看具体原因。'
    return {'code':code,'message':message,'error':str(exc),'detail':app_error.detail if app_error else raw}


def contextual_failure(error, url, diagnostics, transfer=None):
    """合并同一链接的上下文，避免把托管方的限流和媒体超时误报为解码失败。"""
    result = download_failure(error, url)
    if (result['code'] in ('login_required', 'browser_challenge', 'unknown')
            and any('[youtube]' in str(x).lower() and 'http error 429' in str(x).lower() for x in diagnostics)):
        result['original_code'] = result['code']
        result['code'] = 'rate_limited'
        result['message'] = 'YouTube 限制了请求频率（HTTP 429），本次未取得视频。请稍后再试，暂时不要连续重试。'
        result['detail'] = 'YouTube 页面返回 HTTP 429。\n' + result['detail']
    elif (result['code'] in ('incomplete_response','unknown')
          and any('[reddit]' in str(w).lower() and 'http error 403' in str(w).lower() for w in diagnostics)):
        result['code']='access_denied'
        result['message']='Reddit 拒绝了本次会话请求（HTTP 403），未取得完整的公开播放信息。'
    elif transfer and transfer.active and result['code'] in ('tls_connection_error','timeout','connection_error'):
        result['stage'] = 'media_transfer'
        result['message'] = '已取得 YouTube 媒体地址，但传输超时或连接中断。请稍后重试，当前未生成完整视频。'
    elif transfer and transfer.active and result['code']=='access_denied' and '403' in result['detail']:
        result['stage']='media_transfer'
        result['message']='已取得 YouTube 播放信息，但媒体服务器拒绝下载（HTTP 403）。当前没有完整文件。'
    elif (getattr(transfer,'media_host','') and result['code'] in ('tls_connection_error','timeout','connection_error')):
        result['stage']='media_transfer'
        result['message']='已取得播放地址，但连接媒体服务器时中断。请稍后在任务中心重试。'
        result['media_host']=transfer.media_host
    host = (urlsplit(url).hostname or '').rstrip('.').lower()
    if result['code'] in ('dns_error','source_http_error','connection_error','tls_connection_error','timeout'):
        if host in ('yizhibo.com','www.yizhibo.com','m.yizhibo.com','alcdn.hls.xiaoka.tv','playbackhls.xiaoka.tv'):
            result['message'] = result['message'].split('。', 1)[0] + '。一直播这条旧回放或其媒体地址未连通。可粘贴主办方另行发布的同场回放链接。'
        elif host in ('vod.kankan.com','pubnet.sandai.net'):
            result['message'] = result['message'].split('。', 1)[0] + '。未能连接迅雷看看的旧播放服务。可粘贴播出方提供的同一作品分集链接。'
    if host in ('bilibili.tv','www.bilibili.tv'):
        if any('the area is inaccessible' in str(x).lower() or '10003003' in str(x) for x in diagnostics):
            result.update(code='region_restricted',message='哔哩哔哩国际版返回地区不可用，请检查国际版链接实际使用的网络出口。')
        elif result['code']=='access_denied' and getattr(transfer,'intl_media',False):
            result.update(stage='media_transfer',message='国际版已返回播放信息，但媒体服务器拒绝了本次传输。请检查网页与音视频是否使用同一出口。')
    if (host in ('reddit.com','www.reddit.com','old.reddit.com','redd.it')
            and result['code'] == 'access_denied'):
        result['message']='Reddit 拒绝读取帖子。若已有公开的 v.redd.it 视频链接，可直接粘贴下载。不能用帖子编号替代视频编号。'
    if (host == 'rutube.ru' and result['code'] in ('tls_connection_error','timeout','connection_error')
            and any(re.search(r'\b(?:river-\d+|bl)\.rutube\.ru\b',str(w)) for w in diagnostics)):
        result['stage']='media_transfer'
        result['message']='已取得 RUTUBE 播放信息，但连接媒体服务器时中断。请稍后重试。更改输出格式无法修复连接。'
    return result

def validate_url(url):
    try:
        p=urlsplit(url);port=p.port
    except ValueError as exc:raise AppError('链接格式或端口无效，请检查后重试',str(exc)) from exc
    if p.scheme not in ('http','https') or not p.hostname:raise AppError('请输入完整的 http 或 https 链接')
    if p.username or p.password:raise AppError('不支持在链接中包含用户名和密码')
    return p

def normalize_url(url):
    """保留链接语义，将中文域名、路径和参数编码为可传输的 URL。"""
    p=validate_url(url)
    try:host='['+p.hostname+']' if ':' in p.hostname else p.hostname.encode('idna').decode('ascii')
    except UnicodeError as exc:raise AppError('链接中的域名无效，请检查后重试',str(exc)) from exc
    if p.port is not None:host+=':'+str(p.port)
    return urlunsplit((p.scheme,host,quote(p.path,safe="/%:@!$&'()*+,;=-._~"),quote(p.query,safe="%/?@:!$&'()*+,;=-._~"),quote(p.fragment,safe="%/?@:!$&'()*+,;=-._~")))

class RedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        newurl=normalize_url(newurl)
        require_supported_source(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)

class Logger:
    def __init__(self,ctx):self.ctx=ctx
    def debug(self,msg):pass
    def info(self,msg):pass
    def warning(self,msg):self.ctx.diagnostics.append(str(msg))
    def error(self,msg):self.ctx.diagnostics.append(str(msg))

def _direct(url,folder,ctx,index,total,network_route='system',*,retry=True,max_bytes=None):
    """普通直链按强验证标识续传。验证标识或长度变化时从头读，拒绝拼接两个版本。"""
    from http.client import IncompleteRead,RemoteDisconnected
    from email.utils import parsedate_to_datetime
    from common import filesystem_error
    p=validate_url(url);name=Path(unquote(p.path)).name or '下载文件'
    target=output_path(folder,Path(name).stem,Path(name).suffix or '.bin')
    cache=ctx.output_dir/'.下载缓存';cache.mkdir(parents=True,exist_ok=True)
    key=hashlib.sha256(url.encode('utf-8')).hexdigest()
    partial=cache/(key+'.part');state=cache/(key+'.json')
    if cache.is_symlink() or getattr(cache,'is_junction',lambda:False)() or partial.is_symlink() or state.is_symlink():
        raise AppError('下载缓存位置无效，请更换保存文件夹。')
    def mark(**values):
        work=cache/(key+'.'+uuid.uuid4().hex+'.tmp')
        try:
            with work.open('x',encoding='utf-8')as stream:json.dump(values,stream,ensure_ascii=False)
            os.replace(work,state)
        finally:work.unlink(missing_ok=True)
    def strong(text):
        if not isinstance(text,str) or len(text)>512 or '\r'in text or '\n'in text:return None
        if re.fullmatch(r'"[^"]*"',text):return text
        try:
            if text.endswith(' GMT')and parsedate_to_datetime(text):return text
        except (TypeError,ValueError,OverflowError):pass
        return None
    def valid_size(size):
        if max_bytes is not None and (size<=0 or size>max_bytes):
            error=AppError('无法通过分段读取确认尺寸，且文件超过本地探测上限或大小未知。若能接受原始尺寸，请改选“最佳可用清晰度”。')
            error.code='unknown_resolution';raise error
    handlers=[RedirectHandler()]
    if network_route=='direct':handlers.insert(0,urllib.request.ProxyHandler({}))
    opener=urllib.request.build_opener(*handlers)
    failures=0;reset=False
    while True:
        ctx.check_cancel()
        try:saved=json.loads(state.read_text(encoding='utf-8'))
        except (OSError,ValueError):saved={}
        if not isinstance(saved,dict):saved={}
        etag=strong(saved.get('validator'));actual=partial.stat().st_size if partial.is_file()else 0
        size=saved.get('size',0)
        if not isinstance(size,int)or size<0:size=0
        if not reset and saved.get('complete') and actual and actual==size:
            valid_size(size);ctx.check_cancel();partial.replace(target);state.unlink(missing_ok=True);return str(target)
        start=actual if etag and not reset and (not size or actual<size) else 0
        headers={'User-Agent':f'YuhuaiCaotangLaogan-VideoDownloader/{APP_VERSION}','Accept-Encoding':'identity'}
        if start:headers.update({'Range':f'bytes={start}-','If-Range':etag})
        try:
            with opener.open(urllib.request.Request(url,headers=headers),timeout=15)as response:
                validate_url(response.url)
                if response.headers.get_content_type()in ('text/html','application/xhtml+xml','application/json'):
                    raise AppError('来源返回了网页或提示信息，未取得原文件。请检查链接是否仍然有效。')
                length=int(response.headers.get('Content-Length','0')or'0')
                validator=strong(response.headers.get('ETag')) or strong(response.headers.get('Last-Modified'))
                if response.status==206:
                    span=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',response.headers.get('Content-Range',''),re.I)
                    valid=bool(span and int(span[1])==start and start<=int(span[2])<int(span[3]) and
                               (not length or length==int(span[2])-start+1) and
                               (not start or (validator==etag and (not size or size==int(span[3])))))
                    if not valid:
                        if start:
                            reset=True;ctx.diagnostics.append('服务器返回的范围、文件标识或长度已变化，放弃旧分片并重新请求。');continue
                        raise AppError('服务器返回的分段范围有误，已停止保存。')
                    size=int(span[3])
                elif response.status==200:
                    if start:ctx.diagnostics.append('服务器未接受续传，从头重新下载。')
                    start=0;size=length
                else:raise AppError('来源没有返回可保存的文件。')
                valid_size(size)
                count=start;reset=False
                if start:ctx.diagnostics.append(f'已核对文件标识，从第 {start} 字节继续下载。')
                with partial.open('ab' if start else 'wb')as file:
                    mark(validator=validator,size=size)
                    while True:
                        ctx.check_cancel();chunk=response.read(65536)
                        if not chunk:break
                        if size and count+len(chunk)>size:raise AppError('文件长度超过来源声明，已停止保存。')
                        file.write(chunk);count+=len(chunk)
                        pct=min(.99,count/size) if size else 0
                        ctx.progress((index+pct)/total*100,('正在续传' if start else '正在下载')+f'　{target.name}（{count/1048576:.1f} MiB）')
                        if size and count==size:break
                if not count or size and count!=size:raise IncompleteRead(b'',max(size-count,0))
                mark(validator=validator,size=count,complete=True)
                ctx.check_cancel();partial.replace(target);state.unlink(missing_ok=True)
                return str(target)
        except (Cancelled,AppError):raise
        except (OSError,IncompleteRead,RemoteDisconnected)as exc:
            status=getattr(exc,'code',None)
            if status==416 and start and not reset:
                exc.close();reset=True;ctx.diagnostics.append('断点已失效，重新读取原文件。');continue
            if isinstance(exc,urllib.error.HTTPError):
                exc.close()
                if status not in (408,500,502,503,504):raise
            elif not isinstance(exc,(IncompleteRead,ConnectionError,TimeoutError,urllib.error.URLError)):
                raise filesystem_error(exc) from exc
            if isinstance(getattr(exc,'reason',None),__import__('ssl').SSLError):raise
            if not retry or failures>=2:
                if isinstance(exc,IncompleteRead):
                    raise AppError('文件传输中断，请重试。若来源支持续传，将从已保存的位置继续。')from exc
                raise
            failures+=1
            ctx.diagnostics.append(f'直链传输中断，自动重试 {failures}/2。')
            ctx.progress(index/total*100,f'传输中断，正在重试（{failures}/2）')
            ctx.cancel_event.wait(.4*failures);ctx.check_cancel()


def _verified_original(url,folder,ctx,index,total,route,limit,vertical,wait):
    """来源未声明尺寸且不能定位尾部时，对小型公开单文件执行隔离校验。"""
    import tempfile
    from common import probe,duration_of
    from media_dimensions import real_size,problem
    from download_integrity import verify_downloaded_video
    with tempfile.TemporaryDirectory(dir=folder,prefix='.核对-')as stage:
        ctx.progress(index/total*100,'来源未标注尺寸，正在本机核对单个视频文件')
        path=Path(_direct(url,stage,ctx,index,total,route,retry=wait,max_bytes=64*1024*1024))
        with path.open('rb') as f:head=f.read(12)
        if head[4:8] not in (b'ftyp',b'wide',b'moov',b'free',b'mdat'):
            problem('unconfirmed_video','此地址没有返回可识别的 MP4 视频，未保存文件。')
        media=probe(path,ctx)
        w,h=real_size(media,limit,vertical)
        checked=verify_downloaded_video(path,ctx)
        ctx.check_cancel()
        target=output_path(folder,path.stem,path.suffix)
        checked.update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),filepath=str(target))
        ctx.check_cancel();path.rename(target)
        ctx.diagnostics.append('使用同一条原文件地址，在本机确认尺寸和完整解码后保存。')
        return str(target),dict(url=url,title=target.name,extractor='MP4',width=w,height=h,
            public_route='local_mp4_check',measured_mp4=True,available_heights=[h],duration=duration_of(media),integrity=checked)

def _bind_postprocessor(pp,ctx):
    """仅给本次后处理实例绑定可取消的 Popen，不修改 yt-dlp 模块全局对象。

    保留所安装 yt-dlp 的命令构建逻辑；只替换三个已知 FFmpeg/ffprobe
    执行方法的局部全局字典。取消时等待本次拥有的子进程退出后才返回。
    """
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
    from yt_dlp.utils import Popen
    if not isinstance(pp,FFmpegPostProcessor):return
    class OwnedPopen:
        @classmethod
        def run(cls,*args,timeout=None,input=None,**kwargs):
            ctx.check_cancel()
            if input is not None and kwargs.get('stdin') is None:kwargs['stdin']=subprocess.PIPE
            started=time.monotonic();first=True
            with Popen(*args,**kwargs) as proc:
                ctx.diagnostics.append(f'本次媒体后处理子进程启动：{proc.pid}')
                try:
                    while True:
                        ctx.check_cancel()
                        if timeout and time.monotonic()-started>timeout:raise subprocess.TimeoutExpired(args[0],timeout)
                        try:
                            stdout,stderr=proc.communicate(input=input if first else None,timeout=.1)
                            empty='' if kwargs.get('text') or kwargs.get('encoding') else b''
                            return stdout or empty,stderr or empty,proc.returncode
                        except subprocess.TimeoutExpired:first=False
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:proc.wait(timeout=3)
                        except subprocess.TimeoutExpired:proc.kill();proc.wait()
                    ctx.diagnostics.append(f'本次媒体后处理子进程结束：{proc.pid}，退出码 {proc.returncode}')
    for name in ('real_run_ffmpeg','get_audio_codec','get_metadata_object'):
        method=getattr(pp,name);fn=method.__func__
        if 'Popen' not in fn.__globals__:continue
        bound=types.FunctionType(fn.__code__,{**fn.__globals__,'Popen':OwnedPopen},fn.__name__,fn.__defaults__,fn.__closure__)
        bound.__kwdefaults__=fn.__kwdefaults__
        setattr(pp,name,types.MethodType(bound,pp))

def _entries(info):
    if not info:return
    if info.get('entries') is not None:
        for item in info['entries']:
            yield from _entries(item)
    else:yield info

def _native_downloader(info,params={},**kwargs):
    """拒绝跳转到未受本应用取消控制的外部网络下载进程。"""
    from yt_dlp.downloader import get_suitable_downloader
    from yt_dlp.downloader.external import ExternalFD,FFmpegFD
    from yt_dlp.downloader.hls import HlsFD
    from yt_dlp.downloader.fragment import FragmentFD
    from yt_dlp.downloader.http import HttpFD
    selected=get_suitable_downloader(info,params,**kwargs)
    if not set((info.get('protocol') or '').split('+'))<={'http','https','m3u8','m3u8_native','http_dash_segments','http_dash_segments_generator'}:
        raise AppError('当前本地版仅支持 HTTP 媒体及普通 HLS/DASH 点播下载，暂不支持这种流协议')
    if selected and issubclass(selected,ExternalFD):
        raise AppError('该媒体需要外部流下载器，当前本地版暂不支持；可尝试普通点播或媒体直链')
    if selected and issubclass(selected,HlsFD):
        class NoExternalFallback:
            available=FFmpegFD.available
            def __init__(self,*args,**kwargs):
                raise AppError('此 HLS 流需要外部下载器，当前本地版暂不支持这种流格式')
        class NativeHls(selected):pass
        original=selected.real_download
        clone=types.FunctionType(original.__code__,{**original.__globals__,'FFmpegFD':NoExternalFallback},original.__name__,original.__defaults__,original.__closure__)
        clone.__kwdefaults__=original.__kwdefaults__
        NativeHls.real_download=clone
        selected=NativeHls
    if selected and issubclass(selected,FragmentFD):
        class OwnedFragments(selected):
            def download_and_append_fragments(self,fragment_ctx,*args,**kwargs):
                try:return super().download_and_append_fragments(fragment_ctx,*args,**kwargs)
                finally:
                    # 上游异常退出未必关闭合并中的 .part；取消后立即释放本任务文件句柄。
                    stream=fragment_ctx.get('dest_stream')
                    if stream is not None and not stream.closed:
                        try:stream.close()
                        except OSError:pass
        return OwnedFragments
    if selected is HttpFD and not params.get('test') and info.get('request_data') is None:
        from transport_compat import youtube_media_url
        if youtube_media_url(info.get('url') or ''):
            class MediaHttpFD(HttpFD):
                def report_retry(self, err, count, retries, *args, **kwargs):
                    transfer = getattr(self.ydl, 'public_track_retry', None)
                    if transfer is not None:
                        transfer.pause(err, count, retries)
                    return super().report_retry(err, count, retries, *args, **kwargs)
            return MediaHttpFD
    return selected

def run_download(params:dict,ctx:TaskContext,inspect_only=False)->dict:
    from contextlib import ExitStack
    with ExitStack() as resources:
        return _run_download(params,ctx,inspect_only,resources)

def _run_download(params,ctx,inspect_only,resources):
    from intl_route import is_international,dedicated
    intl_proxy=None
    urls=[normalize_url(x.strip()) for x in params.get('urls',[]) if x.strip()]
    if not urls:raise AppError('请先输入至少一个链接')
    network_route=params.get('network_route','system')
    if network_route not in ('system','direct'):raise AppError('网络连接方式无效，请重新选择')
    from download_plan import require_maintained,plan_download,mode_conflict
    for url in urls:validate_url(url)
    mode=params.get('mode','video')
    if any(params.get(k) for k in ('replay_page','use_jiupai_edition','jiupai_post','post_search','post_origin')):
        for url in urls:require_maintained(url)
        if params.get('post_origin'):require_maintained(params['post_origin'])
    plans=[plan_download(u,mode) for u in urls]
    ctx.diagnostics.append('下载策略计划：'+json.dumps(plans,ensure_ascii=False))
    if len(urls)>100:raise AppError('每个任务最多支持 100 个链接，请分批处理')
    edition = None
    from dawuhan_public import is_catalog,canonical as news_url
    if any(is_catalog(u) for u in urls) and (len(urls)!=1 or not inspect_only):
        raise AppError('请单独打开大武汉九派栏目，勾选需要下载的报道。')
    if params.get('dawuhan_selection') and not all(news_url(u)==u for u in urls):
        raise AppError('栏目中的报道链接已变化，请重新选片。')
    choices = ('replay_page', 'use_public_archive', 'publisher_project', 'use_jiupai_edition', 'jiupai_post', 'post_search', 'post_origin')
    if sum(bool(params.get(key)) for key in choices) > 1:
        raise AppError('每项任务只能选用一个片源，请重新选择。')
    if ('post_matches' in params)!=bool(params.get('post_origin')):
        raise AppError('缺少所选投稿的来源记录，请重新查找。')
    if 'post_search' in params and (not params['post_search'] or not inspect_only or len(urls)!=1
            or params.get('playlist') or params.get('mode','video') not in ('video','audio')):
        raise AppError('请单独查找一个房间或九派新闻的公开投稿，勾选后再下载。')
    from public_post_search import prepare_choices
    editions=prepare_choices(params,urls) if params.get('post_origin') else {}
    if params.get('jiupai_post'):
        if len(urls)!=1 or params.get('playlist') or params.get('mode','video') not in ('audio','video'):
            raise AppError('九派新闻往期报道仅支持单条链接，请选择视频或音频。')
        from jiupai_editions import prepare_post,is_news_page
        from dawuhan_public import canonical as report_url
        story=report_url(params['jiupai_post'])
        if story and is_news_page(urls[0]):
            edition=dict(published_url=story,input_share_url=urls[0],public_route='jiupai_article_player')
        else:
            edition = prepare_post(urls[0], params['jiupai_post'])
    elif params.get('use_jiupai_edition') is True:
        if len(urls) != 1 or params.get('playlist') or params.get('mode','video') not in ('audio','video'):
            raise AppError('九派新闻发行版适用于单条报道，请选择视频或音频。')
        from jiupai_editions import prepare_edition
        edition = prepare_edition(urls[0], network_route, ctx)
    elif params.get('replay_page'):
        if len(urls)!=1 or params.get('playlist') or params.get('publisher_project') or params.get('use_public_archive') or params.get('mode','video') not in ('audio','video'):
            raise AppError('投稿回放适用于单条原房间链接，请单独选择这一片源。')
        from attributed_replay import prepare_replay
        edition = prepare_replay(urls[0], params['replay_page'])
    elif params.get('use_public_archive') is True:
        if len(urls) != 1 or params.get('playlist') or params.get('publisher_project') or params.get('mode','video') not in ('audio','video') or params.get('subtitles'):
            raise AppError('公开存档支持单条优酷作品的视频或音频，请单独选择这一片源。')
        from youku_archive import resolve_archive
        edition = resolve_archive(urls[0], network_route, ctx)
    elif params.get('publisher_project'):
        if len(urls) != 1 or params.get('mode', 'video') not in ('video', 'audio') or params.get('playlist'):
            raise AppError('作者版本适用于单条作品，请选择视频或音频并关闭播放列表。')
        from publisher_editions import resolve_edition
        edition = resolve_edition(urls[0], params['publisher_project'], network_route, ctx)
    folder=ctx.output_dir/('链接信息_' if inspect_only else '下载_')
    folder=folder.with_name(folder.name+time.strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:6]);folder.mkdir(parents=True)
    outputs=[];summaries=[];errors=[];integrity_records={}
    from transport_compat import ConnectionWindow
    window=ConnectionWindow(ctx,not inspect_only and not params.get('playlist') and params.get('wait_network',True))
    def cancelled(index):
        return Cancelled({'outputs':outputs,'partial':True,'cancelled':True,
            'summary':f'已取消；保留 {len(outputs)} 个完整输出，可重试未完成链接。',
            'metadata':{'items':summaries,'errors':errors,'pending_urls':urls[index:]}})
    for index,submitted_url in enumerate(urls):
        if editions:edition=editions[submitted_url]
        url = edition['published_url'] if edition else submitted_url
        if ctx.cancel_event.is_set():raise cancelled(index)
        diagnostic_start = len(ctx.diagnostics)
        transfer = None
        ctx.progress(index/len(urls)*100,f'正在处理第 {index+1} / {len(urls)} 个链接')
        try:
            require_maintained(url)
            if mode=='original' and mode_conflict(url):
                raise AppError('作品页面不能作为文件直链，请改为视频或音频。')
            if params.get('post_search'):
                from public_post_search import search_programs
                summaries.extend(search_programs(url,params['post_search'],network_route,ctx,options=params))
                continue
            if is_catalog(url):
                from dawuhan_public import catalog
                entries,note=catalog(network_route,ctx)
                summaries.extend(entries)
                if note:ctx.diagnostics.append(note)
                continue
            if edition and (edition.get('publisher_file_page') or edition.get('archive_identifier')):
                from publisher_files import save_file_edition
                item, saved = save_file_edition(edition, folder, params, ctx, inspect_only)
                summaries.append(item)
                if saved:
                    outputs.append(saved)
                continue
            from wechat import is_wechat_url, resolve, save_media, public_metadata
            if is_wechat_url(url):
                profile=resolve(url,params.get('auth_directory'),ctx,network_route=network_route)
                if not inspect_only:outputs.append(save_media(profile,folder,ctx,params.get('mode','video'),index,len(urls),network_route=network_route))
                summaries.append(public_metadata(profile))
                continue
            require_supported_source(url)
            from douyin_links import canonical
            from publisher_editions import native_work_page, work_id as youku_work_id
            url=native_work_page(canonical(url))
            use_intl=bool(params.get('intl_verge') is True and is_international(url))
            if use_intl:
                if network_route!='system':raise AppError('专用连接与直接连接不能同时使用。请选择使用系统代理设置。')
                if not intl_proxy:
                    ctx.progress(index/len(urls)*100,'正在核对 Clash Verge 当前海外出口')
                    intl_proxy=resources.enter_context(dedicated(ctx))
                url='https://www.bilibili.tv'+urlsplit(url).path
            direct=Path(urlsplit(url).path).suffix.lower() in DIRECT_EXT
            if not inspect_only and params.get('mode')=='original' and not direct:
                raise AppError('“文件直链”用于带媒体文件扩展名的下载地址。网页分享链接请选择“视频（含可用音频）”或“仅音频”。')
            if direct and not inspect_only and params.get('mode','video')=='original':
                direct_file=_direct(url,folder,ctx,index,len(urls),network_route,retry=params.get('wait_network',True));outputs.append(direct_file)
                summaries.append({'title':Path(direct_file).name,'url':url});continue
            import yt_dlp
            from transport_compat import PublicTrackRetry, PublicReadRecovery
            transfer = PublicTrackRetry(ctx)
            recovery = PublicReadRecovery(ctx)
            from publisher_players import huajiao_room, reject_room_promo, verify_room_page
            room = None if edition else huajiao_room(submitted_url)
            media_info_ready=False
            from yt_dlp.postprocessor.common import PostProcessor
            class CompletedFile(PostProcessor):
                def run(self,info):
                    path=info.get('filepath')
                    if path and Path(path).is_file() and path not in outputs:
                        if room:
                            reject_room_promo(path, folder)
                        from common import probe,duration_of
                        if info.get('extractor_key')=='NetflixTudumPublic':
                            from xhe_audio import make_compatible
                            make_compatible(path,ctx)
                        loop_check=None
                        if info.get('extractor_key')=='Coub' and params.get('mode','video')=='video':
                            from coub_media import ensure_coub_loop
                            loop_check=ensure_coub_loop(path,ctx,extractor='Coub')
                            if loop_check.get('applied'):
                                integrity_records[(info.get('extractor_key'),info.get('id'))]=dict(loop_check)
                                info['duration']=loop_check['audio_duration_after']
                        if info.get('extractor_key') in ('Youku','YoukuPublic') and params.get('mode','video')=='video':
                            from download_integrity import verify_youku_file
                            integrity_records[(info.get('extractor_key'),info.get('id'))]=verify_youku_file(
                                path,ctx,public_hls=info.get('extractor_key')=='YoukuPublic')
                        actual=probe(path,ctx)
                        if limit and mode=='video':
                            from media_dimensions import real_size
                            try:
                                width,height=real_size(actual,limit,vertical)
                                info.update(width=width,height=height)
                            except AppError:
                                # 只清理本任务刚生成且已证实越界的临时成果。
                                rejected=Path(path).resolve()
                                if rejected.parent==folder.resolve() and not Path(path).is_symlink():
                                    rejected.unlink(missing_ok=True)
                                raise
                        if (info.get('extractor_key') in ('YoukuInternationalTrailer','YoukuPublic') and params.get('mode','video') == 'video'
                                and not any(s.get('codec_type') == 'audio' for s in actual.get('streams',[]))):
                            err = AppError('优酷视频文件缺少音轨，未计为完整下载。')
                            err.code = 'incomplete_media'
                            raise err
                        from download_integrity import verify_declared_duration, video_track_seconds
                        video_times = None
                        if info.get('_local_duration_validation') == 'strict_bidirectional' and params.get('mode','video') == 'video':
                            video_times = video_track_seconds(path, actual.get('streams',[]), ctx)
                        from replay_tracks import match_tail
                        declared_check=match_tail(info,duration_of(actual),video_times,actual.get('streams',[]))
                        if declared_check:
                            ctx.progress(99,'原片音轨稍长，已分别核对原始分片索引及音画时长')
                        else:
                            declared_check=verify_declared_duration(info,duration_of(actual),video_times)
                        if (info.get('extractor_key')=='DawuhanJiupai' or info.get('_local_check_replay_tracks')) and params.get('mode','video')=='video':
                            if not any(s.get('codec_type')=='audio' for s in actual.get('streams',[])):
                                raise AppError('成片缺少音轨，未按完整视频计入。')
                        if params.get('mode','video')=='video' and not any(s.get('codec_type')=='video' for s in actual.get('streams',[])):
                            raise AppError('返回的文件不包含视频轨道，未计为视频下载成功')
                        try:expected=float(info.get('duration') or 0)
                        except (ValueError,TypeError):expected=0
                        if expected and duration_of(actual)<expected-max(5,expected*.05):
                            raise AppError('下载文件时长明显不足，可能只取得预览片段，未计为完整下载',f'页面时长：{expected:.1f} 秒；文件时长：{duration_of(actual):.1f} 秒')
                        if params.get('mode','video')=='video' and info.get('extractor_key') not in ('Youku','YoukuPublic') and not (loop_check and loop_check.get('full_decode_passed')):
                            from download_integrity import verify_downloaded_video
                            integrity_records[(info.get('extractor_key'),info.get('id'))]=verify_downloaded_video(path,ctx)
                        checked=integrity_records.get((info.get('extractor_key'),info.get('id')))
                        if checked and loop_check:checked['coub_loop']=loop_check
                        if checked and declared_check:checked['declared_duration']=declared_check
                        if checked and checked.get('full_decode_passed'):
                            digest=hashlib.sha256()
                            with Path(path).open('rb') as stream:
                                for block in iter(lambda:stream.read(1024*1024),b''):ctx.check_cancel();digest.update(block)
                            checked.update(filepath=str(path),sha256=digest.hexdigest())
                        outputs.append(str(path))
                    for subtitle in (info.get('requested_subtitles') or {}).values():
                        path=subtitle.get('filepath')
                        if path and Path(path).is_file() and path not in outputs:outputs.append(str(path))
                    return [],info
            class LocalYoutubeDL(yt_dlp.YoutubeDL):
                public_track_retry = transfer
                connection_window = window
                selecting_youtube = False

                def post_process(self, filename, info, files_to_move=None):
                    if room or info.get('extractor_key') == 'LocalHuajiaoVideo':
                        reject_room_promo(filename, folder)
                    if info.get('extractor_key') == 'LocalHuajiaoVideo' and Path(filename).stat().st_size != info['_huajiao_source_bytes']:
                        err = AppError('花椒短视频文件未完整传输，请重试。')
                        err.code = 'incomplete_media'
                        raise err
                    return super().post_process(filename, info, files_to_move)

                def _select_formats(self, formats, selector):
                    selected = super()._select_formats(formats, selector)
                    if getattr(self,'replay_precheck',None):
                        from replay_tracks import select_replay
                        select=super()._select_formats
                        return select_replay(self,formats,selected,lambda fs:select(fs,selector),self.replay_precheck,ctx,edition)
                    if not self.selecting_youtube:
                        return selected
                    from download_policy import youtube_single_file
                    preferred = youtube_single_file(selected, formats)
                    if preferred is not selected:
                        ctx.diagnostics.append('YouTube 公开格式提供同清晰度的音画合一文件，使用单个媒体连接。')
                    return preferred

                def process_video_result(self,info_dict,*args,**kwargs):
                    nonlocal media_info_ready
                    media_info_ready=True
                    if room:
                        native = info_dict.get('extractor_key') == 'Huajiao' and str(info_dict.get('id')) == room.rsplit('/',1)[1]
                        verify_room_page(room, info_dict.get('webpage_url'), info_dict.get('title'), native_room=native)
                    from download_policy import fill_declared_resolution,exclude_weibo_posters
                    exclude_weibo_posters(info_dict)
                    fill_declared_resolution(info_dict)
                    if mode=='video' and (inspect_only or limit):
                        from media_dimensions import fill_missing,list_heights
                        fill_missing(info_dict,self,ctx,inspect=inspect_only,cap=limit,direct=direct)
                        heights=list_heights(info_dict,vertical)
                        info_dict['_local_heights']=heights
                        if limit and not inspect_only and info_dict.get('_local_measured') and heights and min(heights)>int(limit):
                            fmts=info_dict.get('formats')or[info_dict]
                            if all(f.get('height') or f.get('vcodec')=='none' for f in fmts):
                                from media_dimensions import problem
                                problem('quality_exceeded',f'可确认的最低画质为 {min(heights)}p，超过所选的 {limit}p 上限。请提高上限或选择“最佳可用清晰度”。')
                    if direct:
                        self.blocked_or_declared=bool(info_dict.get('has_drm') or info_dict.get('is_live') or
                            info_dict.get('_local_heights') or any(f.get('has_drm')for f in info_dict.get('formats')or[]))
                    self.selecting_youtube = (info_dict.get('extractor_key')=='Youtube' and not inspect_only
                        and not info_dict.get('is_live') and params.get('mode','video')=='video')
                    self.replay_precheck=None
                    if (edition and edition.get('public_route')=='attributed_replay'
                            and info_dict.get('extractor_key')=='BiliBili' and info_dict.get('_local_check_replay_tracks')
                            and not inspect_only and params.get('mode','video')=='video'):
                        self.replay_precheck=info_dict.get('_local_expected_duration')
                    try:return super().process_video_result(info_dict,*args,**kwargs)
                    finally:
                        self.selecting_youtube=False
                        self.replay_precheck=None
                def run_pp(self,pp,info):
                    if type(pp).__name__=='FFmpegMergerPP' and info.get('_local_check_replay_tracks'):
                        from replay_tracks import source_indexes
                        indexes=source_indexes(info,folder)
                        if indexes:
                            info['_local_replay_indexes']=indexes
                    if info.get('extractor_key')=='NetflixTudumPublic' and type(pp).__name__=='FFmpegExtractAudioPP':
                        from xhe_audio import make_compatible
                        make_compatible(info['filepath'],ctx)
                    _bind_postprocessor(pp,ctx)
                    return super().run_pp(pp,info)
                def urlopen(self,req):
                    from yt_dlp.networking.common import Request
                    if isinstance(req,str):req=Request(req)
                    request_url=req if isinstance(req,str) else req.url
                    from download_policy import is_internal_hls
                    from transport_compat import public_host
                    if not is_internal_hls(request_url):validate_url(request_url)
                    require_supported_source(request_url)
                    if is_international(url):
                        if media_info_ready:transfer.intl_media=True
                        if use_intl:
                            from intl_route import _ALLOWED
                            parsed=urlsplit(request_url)
                            if parsed.scheme!='https' or parsed.netloc not in _ALLOWED:
                                raise AppError('国际版提供了未核对的媒体主机，专用连接已停止。')
                            req.proxies={'http':intl_proxy,'https':intl_proxy}
                    ctx.check_cancel()
                    if media_info_ready and not inspect_only and not direct and not params.get('playlist'):
                        transfer.prepare(req)
                        transfer.media_host=(urlsplit(request_url).hostname if public_host(request_url,True) else '')
                    sys.audit('video_downloader.request',request_url)
                    send = super().urlopen
                    try:response=send(req)
                    except Exception as error:
                        if (urlsplit(url).hostname == 'www.youku.tv' and urlsplit(request_url).hostname == 'valipl.cp31.ott.cibntv.net'
                                and getattr(error, 'status', None) in (401,403,451)):
                            denied = AppError(f'优酷国际站允许播放这条公开预告，但媒体服务器拒绝了本次文件下载（HTTP {error.status}）。')
                            denied.code = 'media_access_denied'
                            raise denied from None
                        from transport_compat import may_retry_http1,open_http1
                        def resume(problem):
                            # YouTube 单文件轨道已有分段续传和退避。避免同一个请求重复等待。
                            if (inspect_only or direct or params.get('playlist') or not isinstance(req, Request)):
                                raise problem
                            if transfer.active and transfer.waited < 2:
                                raise problem
                            try:
                                if transfer.active:
                                    raise problem
                                return recovery.resume(req, problem, send, media=media_info_ready)
                            except Exception as last:
                                return self.connection_window.send(req,last,send,media=media_info_ready,page_url=url)
                        if may_retry_http1(req,error):
                            try:response=open_http1(self,req,ctx)
                            except Exception as retry_error:response=resume(retry_error)
                        else:response=resume(error)
                    sys.audit('video_downloader.response',response.url)
                    return response
                def close(self):
                    try:return super().close()
                    finally:
                        director=getattr(self,'_http1_compat_director',None)
                        if director is not None:director.close()
                def dl(self,*args,**kwargs):
                    original=super().dl.__func__
                    clone=types.FunctionType(original.__code__,{**original.__globals__,'get_suitable_downloader':_native_downloader},original.__name__,original.__defaults__,original.__closure__)
                    clone.__kwdefaults__=original.__kwdefaults__
                    return clone(self,*args,**kwargs)
            def hook(data):
                ctx.check_cancel()
                size=data.get('total_bytes') or data.get('total_bytes_estimate') or 0
                downloaded=data.get('downloaded_bytes',0)
                percent=(downloaded/size*100 if size else 0)
                ctx.progress((index+min(percent,99)/100)/len(urls)*100,
                             f'正在下载媒体：已传输 {downloaded/1048576:.1f} MiB'+(f' / 当前轨道约 {size/1048576:.1f} MiB' if size else '') if data.get('status')=='downloading' else '正在整理下载结果')
            options={'quiet':True,'no_warnings':True,'logger':Logger(ctx),'progress_hooks':[hook],
                'postprocessor_hooks':[lambda _:ctx.check_cancel()], 'socket_timeout':15,
                'retries':2,'fragment_retries':2,'concurrent_fragment_downloads':4,'skip_unavailable_fragments':False,
                'noplaylist':not params.get('playlist',False),
                'xj_select':bool(inspect_only and len(urls)==1 and not params.get('playlist') and params.get('mode')!='original'),
                'playlistend':int(params.get('playlist_limit',50)), 'windowsfilenames':True,
                'ffmpeg_location':str(Path(tool_path('ffmpeg')).parent),'overwrites':False,
                'outtmpl':str(folder/'%(title).120B [%(id)s].%(ext)s'),
                'paths':{'home':str(folder)},'cachedir':False,'continuedl':True,
                'writesubtitles':bool(params.get('subtitles',False)),
                'subtitleslangs':['zh.*','en.*'],'subtitlesformat':'srt/vtt/best',
                'ignoreerrors':False,'extract_flat':'in_playlist' if inspect_only else False,
                'hls_prefer_native':True,
                'match_filter':lambda info,**_: '本地版暂不支持直播录制' if info.get('is_live') else None}
            if network_route=='direct':options['proxy']=''
            node=Path(__file__).resolve().parent/'tools'/'node.exe'
            if node.is_file():options['js_runtimes']={'node':{'path':str(node)}}
            mode=params.get('mode','video')
            limit=None;vertical=False
            if mode=='audio':
                options.update(format='bestaudio/best',postprocessors=[{'key':'FFmpegExtractAudio','preferredcodec':'mp3','preferredquality':'192'}])
            else:
                from download_policy import format_selector
                vertical = urlsplit(url).hostname in ('bilibili.com','www.bilibili.com','m.bilibili.com','b23.tv')
                options['format']=format_selector(params.get('quality','best'),vertical=vertical)
                if inspect_only:
                    # 查询所有画质，不用上次选中的档位过滤可用列表。
                    options['format']=format_selector('best')
                elif params.get('quality','best') != 'best':
                    limit=options['xj_height_limit']=params['quality']
            from download_policy import apply_site_options
            apply_site_options(options,url)
            if use_intl:options['proxy']=intl_proxy
            if is_international(url):
                options.setdefault('http_headers',{}).update({'Origin':'https://www.bilibili.tv','Referer':'https://www.bilibili.tv/'})
            if network_route=='direct':options['proxy']=''
            before=len(outputs)
            with LocalYoutubeDL(options,auto_init=False) as ydl:
                from douyu_adapter import LocalDouyuShowIE
                ydl.add_info_extractor(LocalDouyuShowIE(ydl,ctx))
                from site_adapters import LocalXHSNoteIE, LocalXHSShortLinkIE, register_adapters
                from kuai_video import LocalKuaiVideoIE
                from huajiao_video import LocalHuajiaoVideoIE
                from media_choices import LocalHuluPressIE
                from trek_public import LocalStarTrekIE
                from awards_public import LocalAnimeAwardsIE
                from vk_live_clip import LocalVKLiveClipIE
                from youku_trailer import YoukuInternationalTrailerIE
                from youku_public import YoukuPublicIE
                from tencent_news_public import TencentNewsPublicIE, TencentNewsChannelIE
                from disney_video import DisneyVideoTrailerIE
                from netflix_public import NetflixTudumPublicIE
                from prime_public import PrimePublicTrailerIE
                from site_sessions import populate_optional_session,site_for_url
                register_adapters(ydl,ctx)
                from public_routes import PublicPageIE, remember
                router=PublicPageIE(ydl,ctx,lambda text:ctx.progress(index/len(urls)*100,text))
                # 沿用 yt-dlp 的域名和路径调度。专用解析器和媒体直链仍优先。
                ydl.add_info_extractor(router)
                site=site_for_url(url)
                if site and not edition:populate_optional_session(params.get('site_auth_directory'),url,ydl.cookiejar,ctx.diagnostics)
                if len(ydl.cookiejar):
                    ydl.connection_window=ConnectionWindow(ctx,False)
                # 公开播放器可能同时提供受保护与普通格式；只选择可实际读取的普通格式。
                if site=='vimeo' or urlsplit(url).hostname in ('ted.com','www.ted.com'):
                    # TED 的页面可能列出失效 MP4；先测试候选格式，再选择可读取的完整流。
                    ydl.params['check_formats']='selected'
                ydl.add_post_processor(CompletedFile(ydl),when='after_move')
                fallback_url=None;primary_error=None
                from dawuhan_public import canonical as report_url, resolve as resolve_report
                report_info = resolve_report(url,network_route,ctx,strict=bool(edition or params.get('dawuhan_selection'))) if report_url(url) else None
                try:
                    if report_info:
                        if edition and edition.get('selected_article'):
                            from combined_news import verify_news
                            verify_news(edition,report_info)
                        info=ydl.process_ie_result(report_info,download=not inspect_only)
                    elif edition and edition.get('public_route')=='tencent_news_video':
                        from combined_news import verify_news
                        raw=ydl.extract_info(url,download=False,process=False,ie_key=TencentNewsPublicIE.ie_key())
                        verify_news(edition,raw)
                        info=ydl.process_ie_result(raw,download=not inspect_only)
                    elif edition and edition.get('selected_article'):
                        raise AppError('没有取得该报道的正文视频，已停止下载。')
                    elif edition and edition.get('public_route') == 'jiupai_selected_post':
                        from jiupai_editions import extract_post
                        ctx.progress(0, '正在核对所选报道的发布账号和片长')
                        info = extract_post(ydl, edition, inspect_only)
                    elif edition and edition.get('public_route') == 'jiupai_publisher_edition':
                        from jiupai_editions import extract_edition
                        ctx.progress(0, '正在核对九派新闻的发布账号、报道标题和视频时长')
                        info = extract_edition(ydl, edition, inspect_only)
                    elif edition and edition.get('replay_bvid'):
                        from attributed_replay import extract_replay
                        ctx.progress(0,'正在核对投稿注明的原房间、发布账号和视频时长')
                        info = extract_replay(ydl, edition, inspect_only)
                    elif edition:
                        from publisher_editions import extract_edition
                        ctx.progress(0, '已在作者项目中找到同一作品，正在读取 YouTube 公开版本')
                        info = extract_edition(ydl, edition, inspect_only)
                    elif (YoukuPublicIE.suitable(url) and youku_work_id(url) and not len(ydl.cookiejar)
                          and not params.get('playlist')):
                        ydl.add_info_extractor(YoukuPublicIE(ydl,ctx))
                        info=ydl.extract_info(url,download=not inspect_only,ie_key=YoukuPublicIE.ie_key())
                    else:
                        info=ydl.extract_info(url,download=not inspect_only)
                except Exception as original_error:
                    if edition or report_info:
                        raise
                    if youku_work_id(url):
                        # 优酷目录和推荐位也会播放无关预览，保留这部单片本身的错误。
                        raise
                    # 单片要核对作品编号，通用网页扫描无法排除推荐位。
                    if any(ie.suitable(url) for ie in (LocalHuajiaoVideoIE, LocalKuaiVideoIE, LocalHuluPressIE, LocalStarTrekIE, LocalAnimeAwardsIE, LocalVKLiveClipIE, YoukuInternationalTrailerIE, TencentNewsPublicIE, TencentNewsChannelIE, LocalXHSNoteIE, LocalXHSShortLinkIE)) or is_international(url):
                        raise
                    failure_code=contextual_failure(original_error,url,ctx.diagnostics[diagnostic_start:],transfer)['code']
                    if (failure_code=='no_downloadable_format' and direct and mode=='video' and limit
                            and not inspect_only and not site and not params.get('playlist') and not params.get('subtitles')
                            and len(outputs)==before and urlsplit(url).path.lower().endswith(('.mp4','.m4v','.mov'))
                            and not getattr(ydl,'blocked_or_declared',False)
                            and not any(x in str(original_error).lower() for x in ('drm','protected','encrypted'))):
                        final,item=_verified_original(url,folder,ctx,index,len(urls),network_route,limit,vertical,params.get('wait_network',True))
                        outputs.append(final);summaries.append(item);continue
                    if room and failure_code == 'no_public_replay':
                        raise
                    if router.attempted and (failure_code in (
                            'ambiguous_media','invalid_media_url','unconfirmed_video','protected_media',
                            'access_denied','browser_challenge','captcha_required','login_required',
                            'ip_access_restricted','cookies_required','preview_only','publisher_player_unavailable','no_public_replay') or media_info_ready):
                        raise
                    if failure_code in ('rate_limited','http_451','private','certificate_error','region_restricted','playback_restricted','legacy_media_unavailable','video_unavailable','subscription_required'):
                        raise
                    if media_info_ready and failure_code=='access_denied':
                        # 已经确认是媒体服务器拒绝传输，重新扫描普通网页无助于恢复当前轨道。
                        raise
                    # YouTube 明确要求真人验证时，重新打开无账号浏览器无法代替用户完成验证。
                    if (failure_code=='browser_challenge'
                            and (urlsplit(url).hostname or '') in ('youtube.com','www.youtube.com','m.youtube.com','music.youtube.com','youtu.be')):
                        raise
                    # 普通公开 Vimeo 页面触发 web 客户端登录要求时，尝试同一视频的公开嵌入播放器。
                    ident=re.fullmatch(r'https?://(?:www\.)?vimeo\.com/(\d+)/?(?:\?.*)?',url)
                    if ident and (failure_code=='no_downloadable_format' and not limit or 'only works when logged-in' in str(original_error)):
                        ctx.check_cancel();ctx.diagnostics.append('Vimeo 普通网页未取得媒体，尝试同一视频的公开播放器。')
                        fallback_url='https://player.vimeo.com/video/'+ident[1]
                    elif ((download_failure(original_error,url)['code'] in ('unsupported_url','parser_response_changed','no_media','cookies_required','anonymous_session_required','login_required','access_denied','ip_access_restricted','browser_challenge')
                           or (not media_info_ready and download_failure(original_error,url)['code'] in ('tls_connection_error','connection_error','timeout')))
                          and not any(x in str(original_error).lower() for x in ('password','subscribers only','premium','purchase'))
                          and not (urlsplit(url).hostname=='press.disneyplus.com' and urlsplit(url).path.startswith(('/news/','/media-kits/')))
                          and not DisneyVideoTrailerIE.suitable(url)
                          # 两个专用公开播放器已用独立浏览器检查过。不要再交给普通网页扫描。
                          and not NetflixTudumPublicIE.suitable(url) and not PrimePublicTrailerIE.suitable(url)
                          and not params.get('playlist') and not direct and len(outputs)==before):
                        primary_error=original_error
                    else:raise
                # 离开旧异常处理块后再调用，避免上游报告器把先前的登录错误挂到新错误上。
                if fallback_url:info=ydl.extract_info(fallback_url,download=not inspect_only)
                if primary_error is not None:
                    ctx.check_cancel();ctx.progress(index/len(urls)*100,'正在用匿名浏览器检查公开页面（最多 40 秒）')
                    try:
                        from public_fallback import browser_info
                        fallback_info=browser_info(url,ydl,ctx)
                    except Cancelled:raise
                    except Exception as fallback_error:
                        ctx.diagnostics.append('匿名公开页面备用路线未成功：'+str(fallback_error))
                        # 页面未完全加载并不能推翻来源已明确返回的访问验证原因。
                        # 保留原始响应，避免把 bot 确认误报成普通网络/加载故障。
                        if (getattr(fallback_error,'code',None)=='page_load_incomplete'
                                and download_failure(primary_error,url)['code'] in ('browser_challenge','tls_connection_error','connection_error','timeout')):
                            raise primary_error from None
                        if getattr(fallback_error,'code',None) in ('captcha_required','preview_only','page_load_incomplete','no_public_replay'):raise fallback_error from None
                        raise primary_error from None
                    if router.attempted:router.route='browser'
                    info=ydl.process_ie_result(fallback_info,download=not inspect_only)
                ctx.check_cancel()
                if not info:raise AppError('没有取得可用的媒体信息')
                entries=list(_entries(info))
                if not inspect_only and len(outputs)==before:raise AppError('没有生成完整媒体文件；该链接可能是直播或不受支持')
                if (router.route and router.page_url and not inspect_only and mode=='video'
                        and len(entries)==1 and len(outputs)>before and not site and not params.get('playlist')):
                    remember(router.page_url,router.route)
                summaries.extend({'title':e.get('title','未命名媒体'),'url':e.get('_local_select_url') or e.get('webpage_url') or e.get('url') or url,
                                  **({'select_url':e['_local_select_url']} if options['xj_select'] and e.get('_local_select_url') else {}),
                                  'duration':e.get('duration'),'extractor':e.get('extractor_key') or e.get('extractor'),
                                  'public_route':'publisher_edition' if edition else e.get('_local_public_route') or router.route,
                                  **(edition or {}),
                                  **({'publisher_article_id':e['_local_article_id'],'publisher_date':e['_local_date'],
                                      'published_url':e['webpage_url']} if e.get('_local_public_route')=='jiupai_article_player' else {}),
                                  **({'source_video_id':e['_local_source_video_id'],'publisher':e.get('uploader')} if e.get('_local_source_video_id') else {}),
                                  'available_heights':e.get('_local_heights',[]),
                                  'measured_mp4':bool(e.get('_local_measured')),
                                  'format_id':e.get('format_id'),'width':e.get('width'),'height':e.get('height'),
                                  'integrity':integrity_records.get((e.get('extractor_key'),e.get('id')))} for e in entries)
        except Cancelled:raise cancelled(index)
        except Exception as exc:
            if ctx.cancel_event.is_set():raise cancelled(index)
            failure=contextual_failure(exc,url,ctx.diagnostics[diagnostic_start:],transfer)
            if params.get('quality','best')!='best' and failure['code']=='no_downloadable_format':
                failure['message']='未取得符合所选清晰度的可下载格式。请尝试“最佳可用清晰度”；来源访问限制也可能导致没有可用格式。'
            errors.append({'index':index+1,'url':submitted_url if edition or ('v.youku.com' == urlsplit(submitted_url).hostname) else url,**(edition or {}),**failure})
    if summaries:
        report=folder/'链接信息.json';report.write_text(json.dumps(summaries,ensure_ascii=False,indent=2),encoding='utf-8')
        if inspect_only:outputs.append(str(report))
    # 只返回完整直链文件或 after_move 确认的媒体；分片、失败转码残留和元数据
    # 不能把一次全部失败的下载变成“部分成功”。残留留在原目录供诊断/恢复。
    if errors:
        detail=json.dumps(errors,ensure_ascii=False,indent=2)
        if not outputs:
            message=errors[0]['message']
            if len(errors)>1 and any(item['message']!=message for item in errors):message=f'{len(errors)} 个链接均未成功，请展开任务详情查看各项原因。'
            failure=AppError(message,detail)
            if len(errors)==1:failure.code=errors[0]['code']
            raise failure
        return {'outputs':outputs,'summary':f'部分完成：{len(errors)} 个链接未成功，请查看技术详情','metadata':{'items':summaries,'errors':errors,'routing_plans':plans},'partial':True}
    if params.get('post_search'):
        ctx.progress(100,'公开投稿查找完成')
        return {'outputs':outputs,'summary':f'找到 {len(summaries)} 条候选视频，请核对后勾选下载。'+summaries[0].get('lookup_note',''),
                'metadata':{'items':summaries,'network':'关键词发给哔哩哔哩。一直播可读取公开音画索引。九派另读取腾讯新闻认证频道，在本机匹配标题及大武汉目录。'}}
    ctx.progress(100,'链接解析完成' if inspect_only else '下载完成')
    return {'outputs':outputs,'summary':f'已解析 {len(summaries)} 项媒体信息' if inspect_only else f'下载完成，共生成 {len(outputs)} 个文件',
            'metadata':{'items':summaries,'routing_plans':plans,'network':'视频号访问腾讯元宝、视频号详情接口及腾讯媒体 CDN；其他链接直接连接其来源站点及媒体分发服务'}}
