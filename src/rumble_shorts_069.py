"""Rumble 官网短视频页面公开数据；不改动原有长视频与嵌入解析器。"""
import json,sys
from html.parser import HTMLParser
from urllib.parse import urlsplit
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError,int_or_none,float_or_none,unified_timestamp

class _ShortState(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False);self.inside=False;self.active=False;self.count=0;self.parts=[]
    def handle_starttag(self,tag,attrs):
        if tag=='rum-shorts':self.inside=True
        if tag=='script' and self.inside and dict(attrs).get('type')=='application/json':self.active=True;self.count+=1
    def handle_endtag(self,tag):
        if tag=='script':self.active=False
        if tag=='rum-shorts':self.inside=False
    def handle_data(self,data):
        if self.active:self.parts.append(data)

def short_info(page,ident):
    parser=_ShortState();parser.feed(page)
    try:
        if parser.count!=1:raise ValueError('state count')
        items=json.loads(''.join(parser.parts))['items']
        matches=[v for v in items if isinstance(v,dict) and v.get('object_type')=='video' and v.get('permalink_id')==ident]
        if len(matches)!=1:raise ValueError('target count')
    except (TypeError,KeyError,ValueError) as e:
        raise ExtractorError('Rumble 页面未返回唯一匹配的目标短视频，未使用推荐内容代替。',expected=True) from e
    v=matches[0];canonical=urlsplit(v.get('url',''))
    if canonical.hostname not in ('rumble.com','www.rumble.com') or canonical.path.rstrip('/')!='/shorts/'+ident:
        raise ExtractorError('Rumble 作品地址与输入编号不一致，已停止处理。',expected=True)
    if (v.get('visibility')!='public' or v.get('availability') is not None or v.get('downloadable') is not True
        or v.get('live') is not False or v.get('is_age_restricted') is not False or v.get('is_processing') is not False):
        raise ExtractorError('此 Rumble 作品未提供可匿名保存的公开点播媒体，未尝试会员、直播或受限内容。',expected=True)
    formats=[]
    for f in v.get('videos') or []:
        if not isinstance(f,dict) or f.get('type')!='mp4':continue
        try:
            p=urlsplit(f.get('url',''));host=p.hostname or '';port=p.port
        except (TypeError,ValueError):continue
        if p.scheme!='https' or p.username or p.password or port not in (None,443) or not host.endswith('.cdn.rumble.cloud') or not p.path.endswith('.mp4'):continue
        height=int_or_none(f.get('resolution'));formats.append(dict(url=f['url'],ext='mp4',format_id=str(height or len(formats)),height=height,tbr=float_or_none(f.get('bitrate_kbps'))))
    if not formats:raise ExtractorError('Rumble 目标短视频未提供可核实的普通 MP4 地址。',expected=True)
    return dict(id=ident,title=v.get('title') or 'Rumble 短视频 '+ident,formats=formats,duration=float_or_none(v.get('duration')),
                uploader=(v.get('by') or {}).get('name'),timestamp=unified_timestamp(v.get('upload_date')),webpage_url=v['url'])

class LocalRumbleShortIE(InfoExtractor):
    IE_NAME='local:rumble-shorts'
    _VALID_URL=r'https?://(?:www\.)?rumble\.com/shorts/(?P<id>v[a-z0-9]+)(?:[/?#]|$)'
    def _real_extract(self,url):
        from curl_cffi import requests
        ident=self._match_id(url);target='https://rumble.com/shorts/'+ident
        # 当前实测：curl 默认 TLS 返回公开数据；Chrome 模拟和普通 Python 请求均为403。
        # 只请求这一官方单作品页面，不读取浏览器/应用会话，不修改全局请求设置。
        sys.audit('video_downloader.request',target)
        try:
            with requests.Session(impersonate='chrome', trust_env=self.get_param('proxy')!='') as session:
                response=session.get(target,timeout=min(float(self.get_param('socket_timeout') or 15),20),allow_redirects=False)
            sys.audit('video_downloader.response',response.url)
            if response.status_code!=200:
                raise ExtractorError(f'Rumble 短视频页面拒绝本次匿名访问（HTTP {response.status_code}），未取得目标媒体。',expected=True)
            if len(response.content)>8_000_000:raise ExtractorError('Rumble 页面数据异常过大，已停止解析。',expected=True)
            page=response.text
        except requests.RequestsError as error:
            raise ExtractorError('Rumble 短视频页面连接失败，请稍后重试。',cause=error,expected=True) from error
        return short_info(page,ident)

def register_rumble_shorts_069(ydl):ydl.add_info_extractor(LocalRumbleShortIE(ydl))
