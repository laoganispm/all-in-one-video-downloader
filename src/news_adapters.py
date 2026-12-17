"""按目标文章编号读取公开页面里的主视频数据。"""
import re,json
from html import unescape
from urllib.parse import urlsplit
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError,url_or_none
from yt_dlp.networking import Request
from common import AppError

class LocalThePaperIE(InfoExtractor):
    IE_NAME='本地澎湃视频'
    _VALID_URL=r'https?://(?:www|m)\.thepaper\.cn/newsDetail_forward_(?P<id>\d+)'
    def _real_extract(self,url):
        ident=self._match_id(url)
        page=self._download_webpage('https://www.thepaper.cn/newsDetail_forward_'+ident,ident)
        props=self._search_nextjs_data(page,ident).get('props',{}).get('pageProps',{})
        detail=props.get('detailData',{}).get('contentDetail',{})
        if str(detail.get('contId'))!=ident:raise ExtractorError('当前地址不是单条视频文章，未将专题推荐内容当作目标视频。',expected=True)
        video=detail.get('videos') or {};formats=[]
        for item in video.get('playInfos') or []:
            if url_or_none(item.get('url')):formats.append({'url':item['url'],'ext':'mp4','width':item.get('width'),'height':item.get('height'),'format_id':str(len(formats))})
        if not formats:
            for k in ('url','hdurl'):
                if url_or_none(video.get(k)):formats.append({'url':video[k],'ext':'mp4','format_id':k})
        if not formats:raise ExtractorError('这篇文章未提供主视频播放地址。',expected=True)
        return {'id':ident,'title':detail.get('name') or ident,'formats':formats,'duration':video.get('durationNum'),
                'description':detail.get('summary'),'webpage_url':url,'http_headers':{'Referer':url}}

class LocalTEDIE(InfoExtractor):
    IE_NAME='本地TED公开演讲'
    _VALID_URL=r'https?://(?:www\.)?ted\.com/talks/(?P<id>[\w-]+)(?:[/?#]|$)'
    def _real_extract(self,url):
        slug=self._match_id(url);page=self._download_webpage(url,slug)
        data=self._search_nextjs_data(page,slug).get('props',{}).get('pageProps',{}).get('videoData') or {}
        player=data.get('videoPlayerData') or data.get('playerData') or {}
        if isinstance(player,str):player=self._parse_json(player,slug)
        if not player or player.get('slug',slug)!=slug: return self.url_result(url,ie='TedTalk')
        ident=str(data.get('id') or player.get('id') or slug);formats=[]
        for item in (player.get('resources') or {}).get('h264') or []:
            if url_or_none(item.get('file')):formats.append({'url':item['file'],'ext':'mp4','tbr':item.get('bitrate'),'format_id':'http-'+str(item.get('bitrate','')),'preference':1})
        # 页面声明的完整演讲流优先；不使用带 preview 参数的预览流。
        hls=data.get('hlsUrl')
        if url_or_none(hls):formats+=self._extract_m3u8_formats(hls,ident,'mp4',entry_protocol='m3u8_native',fatal=False)
        if not formats:return self.url_result(url,ie='TedTalk')
        return {'id':ident,'title':data.get('title') or player.get('title') or slug,'formats':formats,
                'duration':float(data.get('duration') or player.get('duration') or 0),'webpage_url':url,'description':data.get('description')}

class LocalPeopleIE(InfoExtractor):
    IE_NAME='本地人民视频'
    _VALID_URL=r'https?://v\.people\.cn/n1/\d+/\d+/[^/?#]+-(?P<id>\d+)\.html'
    def _real_extract(self,url):
        ident=self._match_id(url);page=self._download_webpage(url,ident)
        block=self._search_regex(r'showPlayer\(\{.*?videoInfo\s*:\s*(\[.*?\])',page,'主视频配置',flags=re.S,default='')
        urls=re.findall(r"src\s*:\s*['\"](https?://[^'\"]+)['\"]",block)
        if not urls:raise ExtractorError('未在本文找到主视频配置。',expected=True)
        return {'id':ident,'title':self._html_extract_title(page),'webpage_url':url,
                'formats':[{'url':u,'ext':'mp4','format_id':str(i)} for i,u in enumerate(dict.fromkeys(urls))],
                'http_headers':{'Referer':url}}

class LocalXinhuaIE(InfoExtractor):
    IE_NAME='本地新华视频'
    _VALID_URL=r'https?://(?:www\.)?news\.cn/(?:video|politics|local|world|tech)/\d{8}/(?P<id>[a-f\d]+)/c\.html'
    def _real_extract(self,url):
        ident=self._match_id(url);page=self._download_webpage(url,ident)
        urls=list(dict.fromkeys(re.findall(r'video_src=["\'](https?://[^"\']+)["\']',page)))
        if len(urls)!=1:raise ExtractorError('当前文章未提供唯一主视频，无法自动确定要下载的内容。',expected=True)
        return {'id':ident,'title':self._html_extract_title(page),'url':urls[0],'ext':'mp4','webpage_url':url,'http_headers':{'Referer':url}}

class LocalCTDSBIE(InfoExtractor):
    IE_NAME='本地极目新闻'
    _VALID_URL=r'https?://(?:www\.)?ctdsb\.net/c\d+_\d+/(?P<id>\d+)\.html'
    def _real_extract(self,url):
        ident=self._match_id(url);page=self._download_webpage(url,ident)
        body=self._search_regex(r'<div class="content">(.*?)<div class="editor">',page,'新闻正文',flags=re.S)
        urls=list(dict.fromkeys(unescape(u) for u in re.findall(r'<video\b[^>]*\bsrc=["\'](https?://[^"\']+)',body,re.S)))
        if not urls:raise ExtractorError('新闻正文中未提供视频文件。',expected=True)
        entries=[];title=self._html_extract_title(page)
        for index,u in enumerate(urls):
            # 站点的资源地址没有扩展名，页面还会给出错误 MIME；以实际容器头识别，不关闭扩展名安全检查。
            response=self._request_webpage(Request(u,headers={'Range':'bytes=0-31','Referer':url}),ident,note='核对正文视频格式')
            try:header=response.read(32)
            finally:response.close()
            if len(header)<12 or header[4:8]!=b'ftyp':raise ExtractorError('正文媒体不是已确认的 MP4 文件。',expected=True)
            entries.append({'id':ident+'-'+str(index+1),'title':title+(f'（视频 {index+1}）' if len(urls)>1 else ''),
                            'url':u,'ext':'mp4','webpage_url':url,'http_headers':{'Referer':url}})
        if len(entries)==1:return entries[0]
        return {'_type':'multi_video','id':ident,'title':title,'entries':entries,'webpage_url':url}


class LocalTopnewsIE(InfoExtractor):
    IE_NAME='本地顶端新闻'
    _VALID_URL=r'https?://(?:www|m)\.topnews\.cn/news/(?P<id>[A-Fa-f\d]{16})(?:[/?#]|$)'

    def _real_extract(self,url):
        ident=self._match_id(url)
        # 手机版是脚本空壳；官方电脑版同一文章地址提供服务端渲染的主文章数据。
        page=self._download_webpage('https://www.topnews.cn/news/'+ident,ident)
        payload=self._search_regex(r'<script\b[^>]*\bid=["\']__NUXT_DATA__["\'][^>]*>(.*?)</script>',page,'文章数据',flags=re.S)
        flat=self._parse_json(payload,ident)
        if not isinstance(flat,list):raise ExtractorError('顶端新闻页面数据格式已变化。',expected=True)
        def ref(index):
            return flat[index] if type(index) is int and 0<=index<len(flat) else None
        matches=[]
        for obj in flat:
            if not isinstance(obj,dict) or ref(obj.get('encode_id'))!=ident:continue
            share=urlsplit(ref(obj.get('share_h5_url_v2')) or '')
            if share.hostname not in ('m.topnews.cn','www.topnews.cn') or share.path.rstrip('/')!='/news/'+ident:continue
            resources=ref(obj.get('n_resource_url'))
            if not isinstance(resources,list):continue
            urls=list(dict.fromkeys(ref(i) for i in resources if url_or_none(ref(i)) and urlsplit(ref(i)).path.lower().endswith('.mp4')))
            if urls:matches.append((str(ref(obj.get('n_id')) or ident),str(ref(obj.get('n_title')) or ident),tuple(urls)))
        matches=list(dict.fromkeys(matches))
        if len(matches)!=1:raise ExtractorError('未找到与该分享链接一致的唯一主视频文章，未下载其他推荐内容。',expected=True)
        article_id,title,urls=matches[0]
        entries=[{'id':article_id+('-'+str(i+1) if len(urls)>1 else ''),
                  'title':title+(f'（视频 {i+1}）' if len(urls)>1 else ''),'url':u,'ext':'mp4',
                  'webpage_url':url,'http_headers':{'Referer':'https://www.topnews.cn/news/'+ident}} for i,u in enumerate(urls)]
        return entries[0] if len(entries)==1 else {'_type':'multi_video','id':article_id,'title':title,'entries':entries,'webpage_url':url}


class LocalBtimeIE(InfoExtractor):
    IE_NAME='本地北京时间'
    _VALID_URL=r'https?://(?:item\.btime\.com/|m\.btime\.com/item/)(?P<id>[a-z\d]{20,})(?:[/?#]|$)'

    def _real_extract(self,url):
        ident=self._match_id(url);page=self._download_webpage('https://item.btime.com/'+ident,ident)
        data=self._search_json(r'\bpage_data\s*:',page,'新闻正文数据',ident)
        if data.get('gid')!=ident:raise ExtractorError('页面文章编号与输入链接不一致，未下载推荐内容。',expected=True)
        entries=[];seen=set()
        for block in data.get('content') or []:
            if block.get('type')!='video':continue
            payload=block.get('value') or {}
            if isinstance(payload,str):payload=self._parse_json(payload,ident)
            for item in payload.get('items') or []:
                video_id=str(item.get('video_id') or item.get('id') or '')
                if not video_id or video_id in seen:continue
                formats=[];duration=None
                for video in item.get('video') or []:
                    address=video.get('stream_url')
                    if url_or_none(address) and urlsplit(address).path.lower().endswith('.mp4'):
                        formats.append({'url':address,'ext':'mp4','format_id':str(video.get('quality') or len(formats)),
                                        'format_note':video.get('stream_vbt'),'tbr':video.get('stream_rate')})
                        if video.get('duration'):duration=float(video['duration'])
                if not formats and url_or_none(item.get('url')) and urlsplit(item['url']).path.lower().endswith('.mp4'):
                    formats=[{'url':item['url'],'ext':'mp4'}]
                if not formats:continue
                seen.add(video_id)
                entries.append({'id':video_id,'title':item.get('title') or data.get('title') or ident,
                                'formats':formats,'duration':duration,'webpage_url':url,
                                'http_headers':{'Referer':'https://item.btime.com/'+ident}})
        if not entries:
            if data.get('type')=='video':raise ExtractorError('No video formats found on the public article page',expected=True)
            raise AppError('这篇文章的正文没有提供可读取的视频文件；请粘贴包含视频的文章链接。')
        return entries[0] if len(entries)==1 else {'_type':'multi_video','id':ident,'title':data.get('title') or ident,'entries':entries,'webpage_url':url}


class LocalZuiyouIE(InfoExtractor):
    IE_NAME='本地最右公开视频'
    _VALID_URL=r'https?://share\.izuiyou\.com/(?:detail/|hybrid/share/post\?(?:[^#]*&)?pid=)(?P<id>\d+)'

    def _real_extract(self,url):
        ident=self._match_id(url);page=self._download_webpage(url,ident)
        data=self._search_json(r'window\.APP_INITIAL_STATE\s*=',page,'帖子数据',ident)
        post=((data.get('sharePost') or {}).get('postDetail') or {}).get('post') or {}
        if str(post.get('id'))!=ident:raise ExtractorError('页面没有返回该最右帖子，未下载相关推荐。',expected=True)
        entries=[]
        for key,video in (post.get('videos') or {}).items():
            media=url_or_none(video.get('url'))
            if media:entries.append({'id':ident+'-'+str(key),'title':post.get('content') or '最右视频 '+ident,
                'url':media,'ext':'mp4','duration':video.get('dur'),'webpage_url':url,'http_headers':{'Referer':url}})
        if not entries:raise ExtractorError('这条最右帖子未提供公开的视频文件。',expected=True)
        return entries[0] if len(entries)==1 else {'_type':'multi_video','id':ident,'title':post.get('content') or ident,'entries':entries}

class LocalThreadsVideoIE(InfoExtractor):
    IE_NAME='本地Threads公开视频'
    _VALID_URL=r'https?://(?:www\.)?threads\.(?:com|net)/@[^/?#]+/post/(?P<id>[A-Za-z0-9_-]+)'

    def _real_extract(self,url):
        ident=self._match_id(url);page=self._download_webpage(url,ident);found=[]
        for raw in re.findall(r'<script\b[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>',page,re.S):
            try:data=json.loads(raw)
            except ValueError:continue
            pending=[data];count=0
            while pending and count<100000:
                item=pending.pop();count+=1
                if isinstance(item,dict):
                    if item.get('code')==ident and item.get('media_type')==2 and item.get('video_versions'):found.append(item)
                    pending.extend(x for x in item.values() if isinstance(x,(dict,list)))
                elif isinstance(item,list):pending.extend(x for x in item if isinstance(x,(dict,list)))
        if not found:raise ExtractorError('页面未提供与该 Threads 帖子编号对应的公开视频。',expected=True)
        post=found[0];formats=[]
        for i,item in enumerate(post['video_versions']):
            if url_or_none(item.get('url')):formats.append({'format_id':str(i),'url':item['url'],'ext':'mp4','width':item.get('width'),'height':item.get('height')})
        if not formats:raise ExtractorError('该 Threads 视频当前没有公开播放地址。',expected=True)
        return {'id':ident,'title':(post.get('caption') or {}).get('text') or 'Threads 视频 '+ident,
                'formats':formats,'duration':post.get('video_duration'),'webpage_url':url,'http_headers':{'Referer':url}}

class LocalYYReplayIE(InfoExtractor):
    IE_NAME='本地YY录播'
    _VALID_URL=r'https?://(?:www\.)?yy\.com/x/(?P<id>\d+_[A-Fa-f0-9]+_\d+_\d+)'

    def _real_extract(self,url):
        ident=self._match_id(url);page=self._download_webpage(url,ident)
        match=re.search(r'\bsubVideoArray\s*:\s*',page)
        try:items=json.JSONDecoder().raw_decode(page[match.end():].lstrip())[0] if match else []
        except (ValueError,TypeError):items=[]
        target=next((i for i in items if isinstance(i,dict) and i.get('resid')==ident),None)
        if not target or not url_or_none(target.get('url')):raise ExtractorError('该 YY 页面未提供与链接编号一致的公开录播。',expected=True)
        formats=self._extract_m3u8_formats(target['url'],ident,'mp4',entry_protocol='m3u8_native',headers={'Referer':url})
        try:duration=int(target.get('end',0))-int(target.get('begin',0))
        except (ValueError,TypeError):duration=0
        return {'id':ident,'title':target.get('title') or ident,'formats':formats,'duration':duration if duration>0 else None,
                'webpage_url':url,'http_headers':{'Referer':url}}

class LocalWeishiIE(InfoExtractor):
    IE_NAME='本地腾讯微视'
    _VALID_URL=r'https?://(?:h5\.weishi\.qq\.com/weishi/feed/|m\.weishi\.qq\.com/vise/share/index\.html\?(?:[^#]+&)?id=)(?P<id>[A-Za-z0-9]+)'

    def _real_extract(self,url):
        ident=self._match_id(url)
        page=self._download_webpage('https://m.weishi.qq.com/vise/share/index.html?id='+ident,ident)
        data=self._search_json(r'window\.Vise\.initState\s*=',page,'主视频数据',ident)
        feed=next((f for f in data.get('feedsList',[]) if isinstance(f,dict) and str(f.get('id'))==ident),None)
        if not feed:raise ExtractorError('分享页面未返回这条微视作品，未选取推荐视频。',expected=True)
        formats=[]
        for key,item in (feed.get('videoSpecUrls') or {}).items():
            media=url_or_none(item.get('url'))
            if not media:continue
            if media.startswith('http://v.weishi.qq.com/'):media='https://'+media[7:]
            formats.append({'format_id':str(key),'url':media,'ext':'mp4','height':item.get('height'),
                            'width':item.get('width'),'filesize':int(item.get('size') or 0) or None})
        if not formats:raise ExtractorError('这条微视作品未提供公开播放格式。',expected=True)
        return {'id':ident,'title':feed.get('feedDesc') or ident,'formats':formats,'webpage_url':url,
                'duration':float((feed.get('video') or {}).get('duration') or 0)/1000 or None,'http_headers':{'Referer':url}}

class LocalKankanDetailIE(InfoExtractor):
    IE_NAME='本地看看新闻'
    _VALID_URL=r'https?://(?:www|m)\.kankanews\.com/detail/(?P<id>[A-Za-z0-9]+)'

    def _real_extract(self,url):
        ident=self._match_id(url);page=self._download_webpage('https://www.kankanews.com/detail/'+ident,ident)
        detail=self._search_nuxt_data(page,ident).get('newsDetail') or {}
        if detail.get('content_id')!=ident:raise ExtractorError('页面作品编号不匹配，未选择其他推荐视频。',expected=True)
        video=detail.get('video_info') or {};media=url_or_none(video.get('play_url'))
        if not media:raise ExtractorError('这篇看看新闻文章未提供主视频文件。',expected=True)
        return {'id':ident,'title':detail.get('title') or ident,'url':media,'ext':'mp4',
                'duration':float(video.get('duration') or 0)/1000 or None,'webpage_url':url,
                'http_headers':{'Referer':url}}

class LocalIfengVideoIE(InfoExtractor):
    IE_NAME='本地凤凰视频'
    _VALID_URL=r'https?://v\.ifeng\.com/c/(?P<id>[A-Za-z0-9]+)'

    def _real_extract(self,url):
        from yt_dlp.utils import parse_duration
        ident=self._match_id(url);page=self._download_webpage(url,ident)
        for raw in re.findall(r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',page,re.S):
            try:data=json.loads(raw)
            except ValueError:continue
            for item in data.get('@graph',[data]) if isinstance(data,dict) else []:
                if not isinstance(item,dict) or item.get('@type')!='VideoObject':continue
                if urlsplit(item.get('@id','')).path!='/c/'+ident:continue
                media=url_or_none(item.get('contentUrl'))
                if media:return {'id':ident,'title':item.get('name') or ident,'url':media,'ext':'mp4',
                                 'duration':parse_duration(item.get('duration')),'webpage_url':url,'http_headers':{'Referer':url}}
        raise ExtractorError('当前凤凰视频页面未提供与作品编号对应的公开视频文件。',expected=True)

class LocalNeteaseVideoIE(InfoExtractor):
    IE_NAME='本地网易视频'
    _VALID_URL=r'https?://(?:www\.)?163\.com/v/video/(?P<id>[A-Za-z0-9]+)\.html'

    def _real_extract(self,url):
        from yt_dlp.utils import extract_attributes
        ident=self._match_id(url);page=self._download_webpage(url,ident)
        players=[extract_attributes(m[0]) for m in re.finditer(r'<div\b[^>]*\bid=["\']dplayer["\'][^>]*>',page)]
        if len(players)!=1 or not url_or_none(players[0].get('data-url')):
            raise ExtractorError('这篇网易视频页面未提供唯一主视频地址。',expected=True)
        media=players[0]['data-url'];formats=[]
        if '.m3u8' in urlsplit(media).path.lower():
            formats=self._extract_m3u8_formats(media,ident,'mp4',entry_protocol='m3u8_native',headers={'Referer':url})
        else:formats=[{'url':media}]
        return {'id':ident,'title':self._html_extract_title(page),'formats':formats,'webpage_url':url,
                'thumbnail':players[0].get('data-poster'),'http_headers':{'Referer':url}}

class LocalGuardianVideoIE(InfoExtractor):
    IE_NAME='本地卫报主视频'
    _VALID_URL=r'https?://(?:www\.)?theguardian\.com/.+/video/\d{4}/[a-z]{3}/\d{2}/(?P<id>[^/?#]+)'
    def _real_extract(self,url):
        from html.parser import HTMLParser
        from common import AppError
        ident=self._match_id(url);page=self._download_webpage(url,ident);items=[]
        class Parser(HTMLParser):
            def handle_starttag(self,tag,attrs):
                attrs=dict(attrs)
                if tag!='gu-island' or attrs.get('name')!='YoutubeBlockComponent':return
                try:item=json.loads(attrs.get('props',''))
                except ValueError:return
                if isinstance(item,dict) and item.get('isMainMedia') is True and item.get('expired') is False and re.fullmatch(r'[A-Za-z0-9_-]{11}',str(item.get('assetId',''))):items.append(item['assetId'])
        Parser().feed(page)
        if len(items)!=1:
            error=AppError('该卫报页面未提供唯一且未过期的主视频，未下载页面中的推荐作品。');error.code='no_media';raise error
        return self.url_result('https://www.youtube.com/watch?v='+items[0],ie='Youtube')

from yt_dlp.extractor.leeco import LeIE
class LocalLeIE(LeIE):
    IE_NAME='本地乐视公开页'
    def _real_extract(self,url):
        try:return super()._real_extract(url)
        except KeyError as error:
            if error.args!=('flag',):raise
            from common import AppError
            failure=AppError('乐视接口未返回该视频的可用播放信息。请确认原作品仍可公开播放，或尝试另一条当前链接。','播放接口缺少预期的 flag 字段。')
            failure.code='no_media';raise failure from error

def register_news(ydl):
    for cls in (LocalLeIE,LocalGuardianVideoIE,LocalZuiyouIE,LocalThreadsVideoIE,LocalYYReplayIE,LocalWeishiIE,LocalKankanDetailIE,LocalIfengVideoIE,LocalNeteaseVideoIE,LocalThePaperIE,LocalTEDIE,LocalPeopleIE,LocalXinhuaIE,LocalCTDSBIE,LocalTopnewsIE,LocalBtimeIE):ydl.add_info_extractor(cls(ydl))
