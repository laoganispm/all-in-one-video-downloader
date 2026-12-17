"""没有专用解析器时，在通用解析器已读取的网页里确认主作品。"""
import hashlib
import ipaddress
import json
import os
import re
import socket
import threading
import time
import uuid
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from yt_dlp.extractor.generic import GenericIE
from yt_dlp.utils import parse_duration, unsmuggle_url
from yt_dlp.networking.common import Request
from yt_dlp.networking.exceptions import HTTPError
from common import AppError, Cancelled
from storage import data_directory

LABELS = {'schema':'页面作品信息','video':'网页播放器','meta':'分享信息',
          'stream':'播放清单','embed':'嵌入播放器','browser':'匿名网页'}
_LOCK = threading.Lock()
_MIME = {'video/mp4':'mp4','video/webm':'webm','video/ogg':'ogv',
         'application/vnd.apple.mpegurl':'m3u8','application/x-mpegurl':'m3u8',
         'application/dash+xml':'mpd'}
_SKIP = {'template','noscript','svg'}
_VOID = {'source','meta','link','input','br','img','track','area','base','hr','embed','wbr','col','param'}
_UNRELATED = re.compile(r'(?:^|[ _-])(?:ads?|advert|preroll|related|suggested|recommended|sponsored|background)(?:[ _-]|$)',re.I)

def failure(code, text):
    err=AppError(text)
    err.code=code
    raise err

def _key(url):
    host=(urlsplit(url).hostname or '').lower().rstrip('.')
    return hashlib.sha256(host.encode('idna')).hexdigest()

def _cache():
    target=data_directory()/'公开网站匹配.json'
    try:
        if target.stat().st_size>65536:return {}
        rows=json.loads(target.read_text('utf8'))
        if not isinstance(rows,dict):return {}
        now=time.time()
        return {k:v for k,v in rows.items() if re.fullmatch('[a-f0-9]{64}',k) and
                isinstance(v,list) and len(v)==2 and isinstance(v[0],str) and v[0] in LABELS and
                type(v[1]) is int and now-30*86400<v[1]<=now+60}
    except (ValueError,OSError,RecursionError):return {}

def preference(url):
    return _cache().get(_key(url),[''])[0]

def remember(url, route):
    """只在本地保存完整验证后的方法名、域名摘要与时间。缓存损坏或目录只读不影响下载。"""
    if route not in LABELS:return
    with _LOCK:
        path=data_directory()/'公开网站匹配.json'
        tmp=path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
        try:
            rows=_cache();rows[_key(url)]=[route,int(time.time())]
            rows=dict(sorted(rows.items(),key=lambda t:t[1][1])[-128:])
            path.parent.mkdir(parents=True,exist_ok=True)
            tmp.write_text(json.dumps(rows,ensure_ascii=False),'utf8')
            os.replace(tmp,path)
        except (OSError,ValueError):pass
        finally:
            try:tmp.unlink(missing_ok=True)
            except OSError:pass

def safe_target(base, raw):
    """网页发现的媒体不得带凭据或引向本机、保留地址。允许用户主动打开的同源本机页面。"""
    if not isinstance(raw,str) or not raw.strip() or len(raw)>8192:return None
    if re.search(r'[\x00-\x20\\\x7f]',raw):return None
    try:
        p=urlsplit(urljoin(base,raw));source=urlsplit(base);host=(p.hostname or '').rstrip('.')
        if not host or p.scheme not in ('http','https') or p.username is not None or p.password is not None:return None
        if '%'in host or p.port==0 or host.startswith('.'):return None
        if (p.scheme,p.hostname,p.port)!=(source.scheme,source.hostname,source.port):
            if source.scheme=='https' and p.scheme!='https':return None
            if host.lower().endswith(('.localhost','.local','.internal','.home.arpa')) or '.' not in host and ':' not in host:return None
            try:ip=ipaddress.ip_address(host)
            except ValueError:
                try:ip=ipaddress.ip_address(socket.inet_aton(host))
                except OSError:ip=None
            if ip is not None and (not ip.is_global or ip.is_multicast):return None
        return p._replace(fragment='').geturl()
    except (ValueError,UnicodeError):return None

def kind(url, mime=''):
    ext=urlsplit(url).path.rsplit('.',1)[-1].lower()
    if ext in ('m3u8','mpd','mp4','m4v','mov','webm','ogv','mkv'):return ext
    return _MIME.get((mime or '').split(';')[0].strip().lower())

def _height(attrs):
    for k in ('height','data-height','size','data-res','res','label','data-quality'):
        m=re.fullmatch(r'(\d{2,4})p?',str(attrs.get(k,'')),re.I)
        if m and 16<=int(m[1])<=8640:return int(m[1])

class Signals(HTMLParser):
    def __init__(self,url):
        super().__init__(convert_charrefs=True)
        self.url=url
        self.videos=[];self.structured=[];self.meta=[];self.embeds=[];self.tracks=[]
        self.stack=[];self.blocked=False;self.suppressed=False
        self.ld=None;self.skip=0;self.main_depth=0;self.active=None
        self.unsafe=False;self.seen_video=False;self.login=False
        self.captions={};self.active_caption=''

    def media(self,group,value,mime='',height=None):
        if not value:return
        u=safe_target(self.url,value)
        if not u:
            if not str(value).startswith(('blob:','data:')):self.unsafe=True
            return
        ext=kind(u,mime)
        if ext and not any(a[0]==u for a in group) and len(group)<12:group.append((u,ext,height))

    def handle_starttag(self,tag,attrs):
        a={k:v or '' for k,v in attrs}
        skip=(tag in _SKIP or tag in ('aside','nav','footer') or 'hidden'in a or
              a.get('aria-hidden')=='true' or bool(_UNRELATED.search(a.get('class','')+' '+a.get('id',''))))
        main=tag=='main' or a.get('role')=='main'
        if tag not in _VOID:
            self.stack.append((tag,skip,main))
            self.skip+=int(skip);self.main_depth+=int(main)
        if self.skip or skip:
            if tag in ('video','source','iframe'):self.suppressed=True
            return
        if tag=='script'and a.get('type','').partition(';')[0].strip().lower()=='application/ld+json':self.ld=[]
        if tag=='meta':
            k=(a.get('property')or a.get('name')or a.get('itemprop','')).lower()
            if k in ('og:video','og:video:url','og:video:secure_url','twitter:player:stream','contenturl'):
                self.media(self.meta,a.get('content'))
        if tag=='input'and a.get('type','').lower()=='password':self.login=True
        if tag=='video':
            self.seen_video=True
            self.active=[]
            self.active_caption=a.get('title') or a.get('aria-label')
            self.videos.append((self.main_depth>0,self.active))
            if any(a.get(k) for k in ('data-drm','data-license-url','data-widevine')):self.blocked=True
        if tag in ('video','source')and self.active is not None:
            for k in ('src','data-src','data-video-src','data-lazy-src','data-hls','data-mp4','data-dash'):
                self.media(self.active,a.get(k),a.get('type'),_height(a))
            if self.active_caption:
                for source,_,_ in self.active:self.captions.setdefault(source,self.active_caption)
        if tag=='track' and self.active is not None and a.get('kind','subtitles').lower() in ('subtitles','captions'):
            target=safe_target(self.url,a.get('src'))
            lang=a.get('srclang','').strip()
            if target and re.fullmatch(r'[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{1,8})*',lang) and len(self.tracks)<64:
                ext=urlsplit(target).path.rsplit('.',1)[-1].lower()
                if ext in ('srt','vtt','ttml','ass','ssa'):
                    self.tracks.append((self.active,lang,dict(url=target,ext=ext)))
        if tag=='iframe':
            self.embed(a.get('data-src')or a.get('src'),a.get('title')or a.get('aria-label'))
        if tag in ('div','section') and ('data-video-src'in a or 'data-video-url'in a) and (
                'player'in a.get('class','').lower() or a.get('itemtype','').endswith('/VideoObject')):
            group=[]
            self.media(group,a.get('data-video-src') or a.get('data-video-url'))
            if group:self.videos.append((self.main_depth>0,group))

    def embed(self,value,title=''):
        u=safe_target(self.url,value)
        if not u:return
        p=urlsplit(u)
        if ((p.hostname in ('www.youtube.com','www.youtube-nocookie.com','youtube.com') and
              re.fullmatch('/embed/[a-zA-Z0-9_-]{11}/?',p.path)) or
             (p.hostname=='player.vimeo.com'and re.fullmatch('/video/[0-9]+/?',p.path))):
            if u not in self.embeds:self.embeds.append(u)
            if title:self.captions.setdefault(u,title)

    def handle_data(self,data):
        if self.ld is not None:self.ld.append(data)

    def jsonld(self,value):
        try:obj=json.loads(value)
        except (ValueError,RecursionError):return
        queue=[(obj,False)]
        steps=0
        while queue and steps<256:
            record,main=queue.pop();steps+=1
            if isinstance(record,list):
                queue.extend((t,main)for t in record[:48]);continue
            if not isinstance(record,dict):continue
            types=record.get('@type')or []
            if not isinstance(types,list):types=[types]
            if any(str(t).split('/')[-1]=='VideoObject' for t in types):
                if str(record.get('isAccessibleForFree','')).lower()=='false' or record.get('requiresSubscription') is True:
                    self.blocked=True;continue
                group=[]
                for val in [record.get('contentUrl'),record.get('contentURL')]:
                    if isinstance(val,str):
                        self.media(group,val,record.get('encodingFormat') if isinstance(record.get('encodingFormat'),str)else '',_height(record))
                if not group:self.embed(record.get('embedUrl'))
                if group:
                    d=record.get('duration')
                    dur=parse_duration(d) if isinstance(d,(int,float,str))and len(str(d))<64 else None
                    title=record.get('name')
                    self.structured.append((main,group,title if isinstance(title,str) else None,dur))
                continue
            for k in ('@graph','mainEntity','video'):
                if k in record:queue.append((record[k],k=='mainEntity' or main))

    def handle_endtag(self,tag):
        if tag=='script' and self.ld is not None:
            text=''.join(self.ld);self.ld=None
            if len(text)<=1048576:self.jsonld(text)
        if tag=='video':self.active=None
        if tag in _VOID:return
        for n in range(len(self.stack)-1,max(-1,len(self.stack)-65),-1):
            if self.stack[n][0]!=tag:continue
            while len(self.stack)>n:
                _,skip,main=self.stack.pop()
                self.skip-=int(skip);self.main_depth-=int(main)
            break

def _unique(groups):
    seen={}
    for g in groups:
        if g:seen.setdefault(tuple(sorted(t[0]for t in g)),g)
    return list(seen.values())

def resolve_html(url,html,preferred='',allow_choices=False,read_player=None):
    """强证据优先。域名记忆只在多个声明指向同一作品时用于排序。"""
    if len(html)>6*1024*1024:return None
    parsed=Signals(url)
    try:parsed.feed(html);parsed.close()
    except (ValueError,AssertionError,RecursionError):return None
    if parsed.blocked:failure('protected_media','页面标明内容需要订阅或受保护，未尝试其他播放地址。')
    if parsed.unsafe:failure('invalid_media_url','网页声明的媒体地址不安全或格式无效，已停止读取。')
    if read_player is not None and urlsplit(url).hostname in ('h.huajiao.com','www.dawuhanapp.com','www.app.dawuhanapp.com','dawuhanapp.com'):
        from publisher_players import publisher_match
        source = publisher_match(url, html, read_player, resolve_html)
        if source:
            return source
    data=[t for t in parsed.structured if t[0]]or parsed.structured
    schema=_unique(t[1] for t in data)
    players=_unique([t[1]for t in parsed.videos if t[0]]or[t[1]for t in parsed.videos])
    meta=_unique([[t]for t in parsed.meta])
    if parsed.login and not any((schema,players,meta,parsed.embeds)):
        failure('login_required','网页要求登录，未取得可公开读取的视频。')
    if not parsed.login and not schema and not meta and (len(players)>1 or len(parsed.embeds)>1):
        from media_choices import collection
        items=collection(url,players,parsed.embeds,parsed.captions)
        if items:
            if allow_choices:return dict(route='choices',items=items)
            failure('ambiguous_media','网页有多部视频。请单独粘贴此页，点击“解析信息”，再在任务结果中勾选要下载的视频。')
    if len(schema)>1 or len(players)>1 or (not schema and not players and len(meta)>1):
        failure('ambiguous_media','此页面有多个不同视频，请打开要下载的单条作品并粘贴它的网址。')
    if schema or players or meta:
        choices={k:v[0] for k,v in [('schema',schema),('video',players),('meta',meta)]if len(v)==1}
        main=players or schema or meta
        names={a[0] for a in main[0]}
        if schema and players and not names.intersection(a[0]for a in schema[0]):
            failure('ambiguous_media','页面作品信息与播放器地址不同，无法确认主视频。请使用单条作品的分享链接。')
        routes=[k for k,v in choices.items()if names.intersection(t[0]for t in v)]
        if preferred in routes:routes.remove(preferred);routes.insert(0,preferred)
        media={}
        for route in routes:
            for u,ext,height in choices[route]:
                if u in names or route=='video':
                    media.setdefault(u,(ext,height))
                    if height:media[u]=(ext,height)
        subtitles={}
        for group,lang,track in parsed.tracks:
            if any(item[0] in media for item in group) and track not in subtitles.get(lang,[]):
                subtitles.setdefault(lang,[]).append(track)
        return dict(route=routes[0],subtitles=subtitles,title=data[0][2] if schema else None,duration=data[0][3] if schema else None,
                    formats=[(u,*item)for u,item in media.items()])
    if len(parsed.embeds)>1:failure('ambiguous_media','页面中有多个嵌入播放器，请粘贴所需视频的单独链接。')
    if parsed.embeds:return dict(route='embed',target=parsed.embeds[0])
    if parsed.suppressed and not parsed.seen_video:
        failure('unconfirmed_video','仅检测到隐藏内容或相关推荐，未确认主视频。请打开具体作品。')
    return None

class PublicPageIE(GenericIE):
    """保留现有专用解析器的先后顺序，仅替换末尾 Generic 的网页发现步骤。"""
    @classmethod
    def ie_key(cls):return 'Generic'

    def __init__(self,ydl,ctx,progress):
        super().__init__(ydl)
        self.ctx=ctx;self.report=progress;self.route=None;self.page_url=None
        self.attempted=False

    def _check_variant(self,url,headers):
        # 仅在同一个播放器提供多个文件时检查过期项。不给明确拒绝的地址换身份重试。
        try:
            # 部分服务器的 HEAD 正常，实际 GET 却返回空文件、错误页或过期提示。
            trial=dict(headers);trial.update({'Range':'bytes=0-511','Accept-Encoding':'identity'})
            with self._downloader.urlopen(Request(url,headers=trial)) as response:
                if not safe_target(self.page_url,response.url):
                    failure('invalid_media_url','媒体重定向地址无效，已停止读取。')
                mime=response.headers.get('Content-Type','').partition(';')[0].strip().lower()
                if mime in ('text/html','application/json','application/xhtml+xml'):return False
                prefix=response.read(512).lstrip().lower()
                return bool(prefix) and not prefix.startswith((b'<!doctype html',b'<html',b'{"error"',b'{"message"'))
        except HTTPError as exc:
            if exc.status in (404,410,500,502,503,504):return False
            if exc.status in (405,416,501):return True
            raise

    def _extract_embeds(self,url,webpage,*,urlh=None,info_dict=None):
        info_dict=info_dict or {}
        if not self.get_param('noplaylist') or self.attempted:
            return super()._extract_embeds(url,webpage,urlh=urlh,info_dict=info_dict)
        self.attempted=True
        self.ctx.check_cancel()
        base=urlh.url if urlh else unsmuggle_url(url,{})[0]
        self.page_url=base
        self.report('正在匹配网页主视频和公开播放器')
        last=preference(base)
        def read_player(address, video_id):
            self.ctx.check_cancel()
            self.report('正在读取报道正文指定的发行方播放器')
            body, response = self._download_webpage_handle(address, video_id, note=False,
                expected_status=(401,403,404,405,410,429,451))
            return body, response.url, response.status
        match=resolve_html(base,webpage,last,allow_choices=bool(self.get_param('xj_select')),read_player=read_player)
        if not match:
            self.report('正在检查通用播放器与嵌入链接')
            results=list(super()._extract_embeds(url,webpage,urlh=urlh,info_dict=info_dict))
            if len(results)>1:failure('ambiguous_media','找到了多个播放器，请打开单条作品后再下载。')
            if results:self.route='embed'
            return results
        self.route=match['route']
        if self.route=='choices':
            from media_choices import choice_result
            self._downloader.params['playlistend']=len(match['items'])
            self.report('已找到多部视频，请在解析结果中勾选要下载的内容')
            return [choice_result(self,target,title)for target,title in match['items']]
        self.ctx.diagnostics.append('公开网页匹配到'+LABELS[self.route]+('，与本站上次成功的方法一致。'if last==self.route else '。'))
        if self.route=='embed':
            self.report('正在读取页面指定的嵌入播放器')
            return [self.url_result(match['target'])]
        ident=hashlib.sha256(base.encode('utf8')).hexdigest()[:16]
        origin=urlsplit(base)
        headers={'Referer':f'{origin.scheme}://{origin.netloc}/'}
        formats=[];subs=match.get('subtitles') or {}
        for i,(target,ext,height) in enumerate(match['formats'][:6]):
            self.ctx.check_cancel()
            if len(match['formats'])>1 and not self._check_variant(target,headers):
                self.ctx.diagnostics.append('播放器的一个地址已失效，继续检查同一视频的其他格式。')
                continue
            if ext in ('m3u8','mpd'):
                self.report('正在读取公开播放清单和可用画质')
                try:
                    if ext=='m3u8':
                        found,captions=self._extract_m3u8_formats_and_subtitles(target,ident,'mp4',entry_protocol='m3u8_native',m3u8_id=f'hls-{i}',headers=headers)
                    else:
                        found,captions=self._extract_mpd_formats_and_subtitles(target,ident,mpd_id=f'dash-{i}',headers=headers)
                except Cancelled:raise
                except Exception as exc:
                    from downloader import download_failure
                    if download_failure(exc,base)['code'] not in ('no_media','parser_response_changed','not_found') or len(match['formats'])==1:raise
                    self.ctx.diagnostics.append('该播放清单未提供可用格式，继续核对同一播放器的其他来源。')
                    continue
                if any(f.get('has_drm') for f in found):failure('protected_media','播放清单标有加密保护，已停止读取。')
                for f in found:
                    for endpoint in [f.get('url'),*(frag.get('url')for frag in (f.get('fragments')or[]))]:
                        if endpoint and not safe_target(base,endpoint):failure('invalid_media_url','播放清单指向无效的媒体地址，已停止读取。')
                formats.extend(found);self._merge_subtitles(captions,target=subs)
            else:
                formats.append(dict(url=target,ext=ext,height=height,format_id=f'{ext}-{i}',http_headers=headers))
        if not formats:failure('unavailable_formats','同一播放器提供的地址均不可用。请打开作品页确认是否仍能播放。')
        self.report('已确认主视频，正在选择画质')
        return [dict(id=ident,formats=formats,subtitles=subs,http_headers=headers,
                     title=match.get('title')or info_dict.get('title')or '网页视频',
                     duration=match.get('duration'),webpage_url=base,public_route=self.route)]

