"""从匿名浏览器实际收到的主页面提取媒体，拒绝猜选相关推荐视频。"""
import hashlib,json,re
from html import unescape
from urllib.parse import urlsplit,urljoin,unquote,parse_qs
from yt_dlp.extractor.common import InfoExtractor
from common import AppError

def _http(url):
    return isinstance(url,str) and urlsplit(url).scheme in ('http','https') and bool(urlsplit(url).hostname)


def _imdb_format(item, identity):
    """按同一作品的官方 MP4 档位保守选取，不生成 URL，也不改动签名参数。"""
    url = item['url']
    parts = urlsplit(url)
    label = (item.get('displayName') or {}).get('value') or ''
    match = re.search(r'(\d+)p', label)
    height = int(match[1]) if match else None
    result = dict(url=url, format_id=label, height=height,
                  preference=1 if parts.path.lower().endswith('.mp4') else 0)
    if (parts.scheme!='https' or parts.netloc!='imdb-video.media-imdb.com'
            or not re.fullmatch('vi[0-9]+',identity)):
        return result
    # 有的页面把 720p 文件标为 480p，同时把 480p 和 270p 都标为 240p。
    # 只接受主机、目录、文件中的两个作品编号都吻合的固定档位。
    path=re.fullmatch(r'/mc/'+identity+'/'+identity+r'_(240|270|360|480|540|720|1080|1440|2160|4320)p\.mp4',parts.path)
    if path and int(path[1]) > (height or 0):
        result.update(height=int(path[1]),format_id=path[1]+'p',imdb_display_label=label)
    return result

def _states(html):
    for text in re.findall(r'<script\b[^>]*type=["\']application/(?:ld\+)?json["\'][^>]*>(.*?)</script>',html,re.S|re.I):
        try:yield json.loads(text)
        except ValueError:continue

def select_media(result,source):
    snapshot=result.get('snapshot') or {};html=snapshot.get('html','');host=urlsplit(source).hostname or ''
    title=snapshot.get('title') or '公开视频';urls=[];duration=None;identity=None
    if any(host==d or host.endswith('.'+d) for d in ('douyin.com','iesdouyin.com')):
        from douyin_links import redirected_id
        requested=redirected_id(source,snapshot.get('url',''))
        if not requested:raise AppError('未确认抖音作品编号，请复制单条视频的分享链接。')
        for response in snapshot.get('responses',[]):
            endpoint=urlsplit(response.get('url',''))
            if endpoint.hostname!='www.douyin.com' or endpoint.path!='/aweme/v1/web/aweme/detail/':continue
            data=response.get('data') or {};item=data.get('aweme_detail') if isinstance(data,dict) else None
            if not isinstance(item,dict) or str(item.get('aweme_id'))!=requested:continue
            video=item.get('video') or {};identity=requested;title=item.get('desc') or title;duration=(video.get('duration') or 0)/1000
            streams=[x for x in video.get('bit_rate',[]) if x.get('format')=='mp4']
            if not streams and video.get('play_addr_h264'):streams=[{'play_addr':video['play_addr_h264'],'format':'mp4'}]
            for stream in streams:
                address=stream.get('play_addr') or {}
                for i,u in enumerate(address.get('url_list') or []):
                    if _http(u):urls.append({'url':u,'ext':'mp4','width':address.get('width'),'height':address.get('height'),
                        'filesize':address.get('data_size'),'tbr':(stream.get('bit_rate') or 0)/1000,
                        'vcodec':'hevc' if stream.get('is_h265') else 'h264',
                        'format_id':str(stream.get('gear_name','mp4'))+'-'+str(i)})
            break
        if not urls:
            # 部分公开作品直接把完整详情放在服务端渲染数据中。只读主详情，严格核对作品编号。
            found=re.search(r'<script\b[^>]*\bid=["\']RENDER_DATA["\'][^>]*>(.*?)</script>',html,re.S)
            if found:
                try:item=json.loads(unquote(found[1])).get('app',{}).get('videoDetail',{})
                except (ValueError,AttributeError):item={}
                if str(item.get('awemeId'))==requested:
                    video=item.get('video') or {};title=item.get('desc') or title
                    duration=(video.get('duration') or 0)/1000;identity=requested
                    streams=[x for x in video.get('bitRateList',[]) if x.get('format')=='mp4']
                    if not streams and video.get('playAddr'):streams=[{**video,'format':'mp4'}]
                    for stream in streams:
                        for i,address in enumerate(stream.get('playAddr') or []):
                            if _http(address.get('src')):urls.append({'url':address['src'],'ext':'mp4',
                                'width':stream.get('width'),'height':stream.get('height'),'filesize':stream.get('dataSize'),
                                'tbr':(stream.get('bitRate') or 0)/1000,'vcodec':'hevc' if stream.get('isH265') else 'h264',
                                'format_id':str(stream.get('gearName','mp4'))+'-'+str(i)})
    elif host in ('www.yangshipin.cn','m.yangshipin.cn','yangshipin.cn'):
        # 只使用官方匿名播放器实际取得并赋给 video 元素的地址，不生成签名、不改变清晰度权限。
        requested=parse_qs(urlsplit(source).query).get('vid',[])
        if len(requested)!=1 or not re.fullmatch(r'[A-Za-z0-9]+',requested[0]):raise AppError('请粘贴包含单条视频编号的央视频分享链接')
        target=requested[0]
        for response in snapshot.get('responses',[]):
            endpoint=urlsplit(response.get('url',''))
            if endpoint.hostname!='player-api.yangshipin.cn' or endpoint.path!='/v1/player/get_video_info':continue
            envelope=response.get('data') or {}
            if not isinstance(envelope,dict):continue
            data=envelope.get('data') or {}
            if not isinstance(data,dict):continue
            if envelope.get('code')!=0 or data.get('code')!=0:continue
            for video in (data.get('vl') or {}).get('vi') or []:
                if video.get('vid')!=target:continue
                filename=video.get('fn') or ''
                if not filename.startswith(target+'.') or not filename.endswith('.mp4'):continue
                allowed={urlsplit(x.get('url','')).hostname for x in (video.get('ul') or {}).get('ui') or []}
                for element in snapshot.get('videos') or []:
                    address=element.get('url');media=urlsplit(address or '')
                    if not _http(address) or media.hostname not in allowed or media.path.rsplit('/',1)[-1]!=filename:continue
                    full=float(video.get('td') or 0);preview=float(data.get('preview') or 0)
                    if full>0 and 0<preview<full-1:
                        error=AppError('央视频当前仅返回试看片段，未取得完整视频；本次不会将试看计为完整下载。')
                        error.code='preview_only';raise error
                    identity=target;title=video.get('ti') or title;duration=full or None
                    urls=[{'url':address,'ext':'mp4','width':video.get('vw'),'height':video.get('vh'),'filesize':video.get('fs')}]
                    break
                if urls:break
            if urls:break
    elif host=='imdb.com' or host.endswith('.imdb.com'):
        match=re.search(r'vi(\d+)',urlsplit(source).path)
        if not match:raise AppError('未识别到 IMDb 视频编号')
        states=list(_states(html))
        if snapshot.get('nextData'):
            try:states.insert(0,json.loads(snapshot['nextData']))
            except ValueError:pass
        for state in states:
            props=state.get('props',{}).get('pageProps',{}) if isinstance(state,dict) else {}
            if props.get('viconst')!='vi'+match[1]:continue
            video=props.get('videoPlaybackData',{}).get('video',{})
            if video.get('id') and video['id']!='vi'+match[1]:continue
            urls=[_imdb_format(p,'vi'+match[1]) for p in video.get('playbackURLs',[]) if _http(p.get('url'))]
            duration=video.get('runtime',{}).get('value');identity='vi'+match[1]
            break
    else:
        # 只接受页面明确声明的视频，不遍历整份状态中的推荐内容。
        videos=snapshot.get('videos') or []
        direct=[v for v in videos if _http(v.get('url')) and v.get('duration',0)]
        if len(direct)==1:
            urls=[{'url':direct[0]['url']}];duration=direct[0].get('duration');identity='main-video-element'
        elif len(videos)<=1:
            candidates=[]
            for text in snapshot.get('jsonld',[]):
                try:state=json.loads(text)
                except (ValueError,TypeError):continue
                items=state if isinstance(state,list) else [state]
                for item in items:
                    if isinstance(item,dict) and isinstance(item.get('@graph'),list):items.extend(item['@graph'])
                    if not isinstance(item,dict) or item.get('@type')!='VideoObject':continue
                    u=item.get('contentUrl')
                    if _http(u) and re.search(r'\.(mp4|webm|m3u8|mpd)(?:[?#]|$)',u,re.I):candidates.append(u)
            if len(set(candidates))==1:urls=[{'url':candidates[0]}];identity='unique-video-object'
    if not urls:
        text=snapshot.get('text','')
        if any(x in text for x in ('请完成下方验证','拖动左侧滑块','完成安全验证','Verify you are human')):
            error=AppError('来源站点的公开页面要求完成安全验证，本次未取得视频；当前程序不会自动处理验证码。')
            error.code='captcha_required';raise error
        if result.get('loaded') and host in ('huajiao.com','www.huajiao.com','h.huajiao.com'):
            from publisher_players import huajiao_room
            if huajiao_room(source):
                error=AppError('花椒页面已打开，未提供可核对为本场的回放。可选择注明原房间的投稿录像。')
                error.code='no_public_replay';raise error
        raise AppError('匿名页面未提供可确认属于当前作品的媒体地址')
    if host in ('huajiao.com', 'www.huajiao.com', 'h.huajiao.com'):
        from publisher_players import huajiao_room, verify_room_page
        verify_room_page(huajiao_room(source), snapshot.get('url'), title)
    urls=[v for v in urls if _http(v.get('url'))]
    if not urls:raise AppError('页面返回的媒体地址无效')
    return {'id':identity if identity and (identity.startswith('vi') or identity.isdecimal()) else hashlib.sha256(source.encode()).hexdigest()[:12],
            'title':title,'duration':duration,'webpage_url':source,'candidate_formats':urls,'identity_evidence':identity}

def public_browser_url(url):
    from douyin_links import canonical,is_douyin_link
    browser_url=url
    host=urlsplit(url).hostname or ''
    if is_douyin_link(url):
        browser_url=canonical(url)
    elif host=='m.yangshipin.cn' and urlsplit(url).path in ('/portrait_video','/video/home'):
        values=parse_qs(urlsplit(url).query).get('vid',[])
        if len(values)==1 and re.fullmatch(r'[A-Za-z0-9]+',values[0]):
            browser_url='https://www.yangshipin.cn/video/home?vid='+values[0]
    return browser_url


def browser_info(url,ydl,ctx):
    from anonymous_browser import discover
    browser_url=public_browser_url(url)
    result=discover(browser_url,ctx,use_system_proxy=ydl.params.get('proxy')!='')
    # 只带入此次匿名浏览器生成的域限定 Cookie；不导入用户已有会话。
    import http.cookiejar
    ydl.cookiejar.clear()
    for c in result.get('cookies',[]):
        if not c.get('domain'):continue
        cookie=http.cookiejar.Cookie(0,c['name'],c['value'],None,False,c['domain'],True,c['domain'].startswith('.'),c.get('path') or '/',True,c.get('secure',False),None,True,None,None,{})
        ydl.cookiejar.set_cookie(cookie)
    try:selected=select_media(result,url)
    except AppError as error:
        if getattr(error,'code',None) in ('captcha_required','invalid_video_id'):raise
        if not result.get('loaded'):
            error=AppError('公开页面未完成加载，本次没有取得视频。请稍后重试，或更换一条当前可播放的链接。',str(result.get('error') or '页面观察达到时限，尚未确认目标媒体'))
            error.code='page_load_incomplete';raise error from None
        host=urlsplit(url).hostname or ''
        retry_domains=('douyin.com','iesdouyin.com','ixigua.com','reddit.com','dailymotion.com')
        if result.get('cookies') and any(host==d or host.endswith('.'+d) for d in retry_domains):
            ctx.check_cancel();ctx.diagnostics.append('使用本次网页自然生成的匿名会话重试解析；未读取用户账号。')
            return ydl.extract_info(url,download=False)
        raise
    headers={'User-Agent':result.get('user_agent') or 'Mozilla/5.0','Referer':result.get('snapshot',{}).get('url') or url}
    ie=InfoExtractor(ydl);formats=[]
    if any('imdb_display_label' in item for item in selected['candidate_formats']):
        ctx.diagnostics.append('IMDb 网页标签与同一作品的媒体档位不一致，已按较高档位核对清晰度上限。')
    for item in selected.pop('candidate_formats'):
        u=item['url'];path=urlsplit(u).path.lower()
        if path.endswith('.m3u8'):
            formats.extend(ie._extract_m3u8_formats(u,selected['id'],'mp4',entry_protocol='m3u8_native',fatal=False,headers=headers))
        elif path.endswith('.mpd'):
            formats.extend(ie._extract_mpd_formats(u,selected['id'],fatal=False,headers=headers))
        else:formats.append({**item,'ext':'webm' if path.endswith('.webm') else 'mp4','http_headers':headers})
    if not formats:raise AppError('匿名页面提供了播放地址，但未解析出可下载的格式')
    selected.update(formats=formats,http_headers=headers,extractor='匿名公开页面',extractor_key='AnonymousPublicPage')
    ctx.diagnostics.append('已从匿名页面确认目标媒体：'+selected['identity_evidence'])
    return selected
