"""公开资料页中的单片选择。数据只来自本次输入的公开网页，未点选的目标不会下发下载。"""
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, unquote

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError


def _hulu_embed(url):
    return bool(re.fullmatch(r'https://press\.hulu\.com/video/[\w-]+/embed', url or '', re.ASCII))


def btime_item(url):
    """返回北京时间公开作品页的编号，支持网页和移动分享格式。"""
    if not isinstance(url, str) or len(url) > 2048:
        return None
    match = re.fullmatch(r'https?://(?:item\.btime\.com/|m\.btime\.com/item/)([a-z0-9]{20,40})/?(?:\?from=[\w-]+)?', url, re.ASCII)
    return match[1] if match else None


NEWS_CHANNEL = r'https://news\.qq\.com/omn/author/(?P<id>[A-Za-z0-9_-]{6,60})/?\Z'


def news_channel(url):
    return re.fullmatch(NEWS_CHANNEL, url) if isinstance(url,str) else None


def news_video(url):
    match = re.fullmatch(r'https://news\.qq\.com/rain/a/(\d{8}V[A-Z0-9]{7})',url) if isinstance(url,str) else None
    return match[1] if match else None


def safe_choice(page, target):
    """对解析信息与本机历史再次做同源和目标校验，不接受会话参数和任意站外文件。"""
    if not isinstance(target, str) or not isinstance(page, str) or re.search(r'[\s\\\x00-\x1f]', target):
        return False
    try:
        p, t = urlsplit(page), urlsplit(target)
        if not p.hostname or not t.hostname or t.username is not None or t.password is not None:
            return False
        if p.username is not None or p.password is not None or p.scheme not in ('http','https'):
            return False
        from dawuhan_public import is_catalog, canonical
        if is_catalog(page):
            return bool(target and canonical(target)==target)
        if p.hostname == 'news.qq.com' and p.path.startswith('/omn/author/'):
            return bool(news_channel(page) and news_video(target))
        if p.hostname in ('item.btime.com', 'm.btime.com'):
            parent = btime_item(page)
            child = btime_item(target)
            return bool(parent and child and parent != child and target == 'https://item.btime.com/' + child)
        if t.fragment or t.query or t.geturl() != target or t.path.startswith('//') or len(target)>2048:
            return False
        decoded=unquote(t.path)
        if re.search(r'[\x00-\x1f\\]',decoded) or any(x in ('.','..') for x in decoded.split('/')):
            return False
        if t.scheme == 'https' and t.port is None:
            if _hulu_embed(target):
                return p.netloc == 'press.hulu.com' and bool(re.fullmatch(r'/shows/[\w-]+(?:/videos)?/?',p.path))
            if t.netloc in ('www.youtube.com','youtube.com','www.youtube-nocookie.com'):
                return bool(re.fullmatch(r'/embed/[\w-]{11}/?',t.path,re.ASCII))
            if t.netloc == 'player.vimeo.com':
                return bool(re.fullmatch(r'/video/[0-9]+/?',t.path))
        if (p.scheme, p.netloc) != (t.scheme, t.netloc) or t.port == 0:
            return False
        return bool(re.search(r'\.(?:mp4|webm|mov|m4v|ogv|mkv)$', t.path, re.I))
    except ValueError:
        return False


def choice_result(ie, target, title):
    return ie.url_result(target, video_title=title, _local_select_url=target)


def collection(page, players, embeds, captions):
    """只列出每个播放器均有唯一文件的页面，或纯嵌入页。混合页面和多档位单独处理。"""
    if players and embeds:
        return []
    if players:
        if any(len({v[0] for v in group}) != 1 for group in players):
            return []
        targets = [group[0][0] for group in players]
    else:
        targets = embeds
    targets = list(dict.fromkeys(targets))
    if not 2 <= len(targets) <= 100 or not all(safe_choice(page, u) for u in targets):
        return []
    output = []
    for i, url in enumerate(targets, 1):
        leaf = unquote(urlsplit(url).path.rstrip('/').split('/')[-1])
        title = captions.get(url) or leaf
        title = ' '.join(title.split())[:140]
        output.append((url, f'{i:02d} · {title}'))
    return output


class _ShowHTML(HTMLParser):
    """每个播放按钮只接收下一播放按钮之前明确对应的同站嵌入地址。"""
    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.links = set()
        self.cards = []
        self.active = None
        self.inert = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'noscript', 'template'):
            self.inert += 1
        if self.inert:
            return
        a = dict(attrs)
        if tag == 'a' and a.get('href'):
            self.links.add(urljoin(self.url, a['href']))
        if tag != 'button':
            return
        classes = (a.get('class') or '').split()
        if 'watch-video' in classes:
            self.active = None
            if a.get('data-type') == 'video' and len(a) == len(attrs):
                self.active = (' '.join((a.get('title') or 'Hulu 公开短片').split())[:160], set())
                self.cards.append(self.active)
        elif self.active and a.get('data-url') and len(a) == len(attrs):
            target = urljoin(self.url, a['data-url'])
            if _hulu_embed(target):
                self.active[1].add(target)

    def handle_endtag(self, tag):
        if tag in ('script','style','noscript','template'):
            self.inert = max(0, self.inert-1)


def _fail(message):
    raise ExtractorError(message, expected=True)


class LocalHuluPressIE(InfoExtractor):
    IE_NAME = '本地Hulu Press公开视频页'
    _VALID_URL = r'https?://press\.hulu\.com/shows/(?P<id>[\w-]+)(?P<list>/videos)?/?(?:[?#]|$)'

    def _read(self, url, ident):
        if self._downloader is None:
            text = self._download_webpage(url, ident)
        else:
            text, handle = self._download_webpage_handle(url, ident)
            p = urlsplit(handle.url)
            if p.netloc != 'press.hulu.com' or p.scheme != 'https' or p.path.rstrip('/') != urlsplit(url).path.rstrip('/'):
                _fail('Hulu 资料页发生跳转，未确认原节目。请重新复制节目链接。')
        parser = _ShowHTML(url)
        parser.feed(text)
        parser.close()
        return parser

    def _real_extract(self, url):
        match = self._match_valid_url(url)
        ident = match['id']
        show = 'https://press.hulu.com/shows/'+ident+'/'
        tab = show+'videos/'
        if not match['list']:
            if tab not in self._read(show,ident).links:
                _fail('此 Hulu 资料页未列出本节目的公开视频栏目。')
        cards = self._read(tab,ident).cards
        targets = {}
        for title,links in cards:
            if len(links) == 1:
                targets.setdefault(next(iter(links)), title)
            elif len(links)>1:
                _fail('同一播放按钮对应多个视频，无法核对作品。请改用单条分享地址。')
        if not targets:
            _fail('Hulu Press 页面没有公开的官方视频嵌入链接。')
        if self._downloader and any(len(links)!=1 for title,links in cards):
            _fail('部分播放按钮缺少独立视频地址，请从该节目中复制单条公开分享链接。')
        if len(targets)==1:
            return self.url_result(next(iter(targets)))
        if self._downloader and self.get_param('noplaylist'):
            if not self.get_param('xj_select'):
                _fail('此节目有多部公开短片。请单独粘贴此页，点“解析信息”后勾选作品，或在高级选项中启用“下载播放列表”。')
            if len(targets)>100:
                _fail('此栏目超过 100 部作品，请缩小范围或提供单条链接。')
            self._downloader.params['playlistend']=len(targets)
            return self.playlist_result([choice_result(self, t, v) for t,v in targets.items()],ident,'Hulu 公开短片')
        entries = [self.url_result(t,video_title=v,url_transparent=True) for t,v in targets.items()]
        return self.playlist_result(entries,ident,'Hulu 公开短片')
