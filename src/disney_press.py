"""读取 Disney 官方新闻和单部作品媒体资料包的公开预告。"""
import hashlib,json,os,re,shutil,subprocess,sys,tempfile,time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.networking.exceptions import RequestError
from yt_dlp.utils import ExtractorError
from common import AppError,Cancelled,tool_path

HELPER_SHA256='76a0f480a4c0fb6d09531ebc5adc9824611d60b01a8f170079746c8797808c4a'


def _error(code, message, detail=''):
    error = AppError(message, detail)
    error.code = code
    return error


class _ArticleHTML(HTMLParser):
    """只从主文章段落收集链接。保留段落内的换行，以区别预告和其他素材。"""

    _VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
             'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.canonicals = []
        self.main_count = self.article_count = self.body_count = 0
        self.headings = []
        self.visible = []
        self.lines = []
        self.cards = []

    def _inside(self, role):
        return any(active == role for _, active in self.stack)

    def _new_line(self):
        self.lines.append({'text': [], 'links': []})

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get('class') or '').split()
        role = ''
        if self._inside('hidden') or tag in ('script', 'style', 'template', 'noscript') or 'hidden' in attrs or attrs.get('aria-hidden') == 'true':
            role = 'hidden'
        elif tag == 'head':
            role = 'head'
        elif tag == 'link' and self._inside('head') and 'canonical' in (attrs.get('rel') or '').lower().split():
            self.canonicals.append(attrs.get('href') or '')
        elif tag == 'main':
            self.main_count += 1
            role = 'main'
        elif tag == 'h1' and self._inside('main'):
            self.headings.append([])
            role = 'heading'
        elif tag == 'section' and self._inside('main') and 'inc_rich_article' in classes:
            self.article_count += 1
            role = 'article'
        elif tag == 'section' and self._inside('main') and attrs.get('data-module') == 'card_grid':
            role = 'kit_grid'
        elif tag == 'li' and self._inside('kit_grid') and attrs.get('data-title'):
            self.cards.append({'title': attrs['data-title'], 'anchors': []})
            role = 'kit_card'
        elif self._inside('kit_card') and attrs.get('data-type') == 'externallink':
            role = 'kit_external'
        elif self._inside('kit_external') and 'details-container' in classes:
            role = 'kit_details'
        elif tag == 'a' and self._inside('kit_details') and attrs.get('href'):
            self.cards[-1]['anchors'].append({'href': attrs['href'], 'label': []})
            role = 'kit_anchor'
        elif self._inside('article') and 'text-content' in classes:
            self.body_count += 1
            role = 'body'
        elif tag == 'p' and self._inside('body'):
            role = 'paragraph'
            self._new_line()
        elif self._inside('paragraph'):
            if tag == 'br':
                self._new_line()
            elif tag == 'a' and attrs.get('href'):
                self.lines[-1]['links'].append(attrs['href'])
        if tag not in self._VOID:
            self.stack.append((tag, role))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self._inside('hidden') or not data.strip():
            return
        self.visible.append(data.strip())
        if self._inside('heading'):
            self.headings[-1].append(data)
        if self._inside('paragraph'):
            self.lines[-1]['text'].append(data)
        if self._inside('kit_anchor'):
            self.cards[-1]['anchors'][-1]['label'].append(data)


def _news_trailer_link(address):
    # 旧新闻正文有 HTTP 写法。只取正式视频编号，不访问 HTTP 或跟随跳转。
    if isinstance(address, str) and address.startswith('http://'):
        legacy = re.fullmatch(
            r'http://(?:(?:www\.)?youtube\.com/watch\?v=([A-Za-z0-9_-]{11})(?:&feature=youtu\.be)?'
            r'|youtu\.be/([A-Za-z0-9_-]{11}))', address)
        if not legacy:
            return None
        return 'https://www.youtube.com/watch?v=' + (legacy[1] or legacy[2])
    return _youtube_link(address)


def _explicit_trailer(lines):
    targets = set()
    for line in lines:
        if not line.get('links') or not re.search(r'\btrailer\b', line.get('text', ''), re.I):
            continue
        try:
            candidates = {_news_trailer_link(link) for link in line['links']}
        except (TypeError, ValueError):
            candidates = {None}
        if None in candidates and len(candidates) > 1:
            raise _error('ambiguous_media', '预告所在行含有其他素材链接，无法确认要下载的作品。')
        targets.update(candidates - {None})
    if len(targets) != 1:
        raise _error('ambiguous_media' if targets else 'no_media', '本篇新闻没有唯一、明确的公开预告链接。')
    return targets.pop()


def _kit_trailer(document, slug):
    if len(document.headings) != 1:
        raise _error('ambiguous_media', '资料包包含多个作品或季度，请粘贴所需预告的单篇新闻链接。')
    title = ' '.join(''.join(document.headings[0]).split())
    if re.sub('[^a-z0-9]+', '-', title.casefold()).strip('-') != slug:
        raise _error('article_mismatch', '媒体资料包标题与请求的作品地址不匹配。')
    labels = {'trailer', 'official trailer', title.casefold() + ' trailer', title.casefold() + ' official trailer'}
    targets = set()
    for card in document.cards:
        label = ' '.join(card['title'].casefold().split())
        if label not in labels:
            continue
        for anchor in card['anchors']:
            if ' '.join(''.join(anchor['label']).casefold().split()) != label:
                continue
            address = anchor['href']
            # 老资料包标注了 HTTP 的 YouTube 链接。仅提取作品编号，实际委托统一使用 HTTPS。
            if address.startswith('http://'):
                address = 'https://' + address[7:]
            elif re.fullmatch(r'(?:www\.)?youtube\.com/watch\?v=[a-zA-Z0-9_-]{11}', address):
                # 一份官方资料页把完整域名写成相对路径。仅接受明确的单个作品编号。
                address = 'https://' + address
            try:
                target = _youtube_link(address)
            except (TypeError, ValueError):
                target = None
            if target is None:
                raise _error('no_media', '资料包中的预告指向了当前无法处理的媒体来源。')
            targets.add(target)
    if len(targets) != 1:
        raise _error('ambiguous_media' if targets else 'no_media', '未找到唯一的官方预告卡片，请粘贴所需预告的单篇新闻链接。')
    return targets.pop(), title


def _read_trailer(page, final_url, requested):
    wanted = validate_url(requested)
    try:
        same_url = validate_url(final_url) == wanted and final_url.rstrip('/') == requested.rstrip('/')
    except (ValueError, AppError):
        same_url = False
    if not same_url:
        raise _error('article_mismatch', '来源返回了其他页面，无法确认所请求的新闻。')
    document = _ArticleHTML()
    document.feed(page)
    document.close()
    visible = ' '.join(document.visible)
    if re.search(r'\b(?:verify (?:that )?you are human|just a moment\b|confirm you.?re not a bot|checking your browser)\b', visible, re.I):
        raise _error('browser_challenge', '官方新闻页面要求完成访问验证。')
    if re.search(r'\b(?:access denied|access forbidden|you do not have permission to access)\b', visible, re.I):
        raise _error('access_denied', '官方新闻页面拒绝访问。')
    canonical = document.canonicals[0] if len(document.canonicals) == 1 else ''
    # 一篇真实新闻将 canonical 标为 HTTP。这里只校对声明，网络请求始终使用 HTTPS。
    if canonical.startswith('http://'):
        canonical = 'https://' + canonical[len('http://'):]
    try:
        same_article = validate_url(canonical) == wanted and canonical.rstrip('/') == requested.rstrip('/')
    except (ValueError, AppError):
        same_article = False
    is_kit = urlsplit(requested).path.startswith('/media-kits/')
    # 当前官方资料包的 canonical 标签没有 href，使用最终 HTTPS 路径及唯一作品标题双重核对。
    if document.main_count != 1 or not (same_article or (is_kit and document.canonicals in ([], ['']))):
        raise _error('article_mismatch', '无法确认官方新闻地址和页面主体。')
    if is_kit:
        return _kit_trailer(document, wanted)
    if not document.article_count and not document.body_count and not document.headings:
        return None  # 已确认地址的页面尚未生成正文，可使用旧版官方网页导航。
    if document.article_count != 1 or document.body_count != 1 or len(document.headings) != 1:
        raise _error('article_mismatch', '官方新闻的正文或标题不唯一，无法确认预告归属。')
    title = ''.join(document.headings[0]).strip()
    if not title:
        raise _error('article_mismatch', '官方新闻缺少作品标题。')
    lines = ({'text': ''.join(line['text']), 'links': line['links']} for line in document.lines)
    return _explicit_trailer(lines), title


def validate_url(url):
    p=urlsplit(url)
    if (p.scheme!='https' or p.netloc!='press.disneyplus.com' or p.query or p.fragment
            or not re.fullmatch(r'/(?:news|media-kits)/[a-z0-9-]{1,180}/?',p.path)):
        raise AppError('请粘贴 Disney 官方资料站的单篇新闻或单部作品的媒体资料包链接。')
    return p.path.rstrip('/').rsplit('/',1)[-1]


def _youtube_link(address):
    # Outlook安全链接中公开的目标只做本地解码，不请求重定向服务。
    for _ in range(2):
        p=urlsplit(address)
        if p.scheme!='https' or p.username or p.password or p.port:return None
        host=p.hostname or ''
        if host=='safelinks.protection.outlook.com' or host.endswith('.safelinks.protection.outlook.com'):
            values=parse_qs(p.query).get('url',[])
            if len(values)!=1:return None
            address=values[0];continue
        if host in ('youtube.com','www.youtube.com') and p.path=='/watch':
            values=parse_qs(p.query).get('v',[])
            ident=values[0] if len(values)==1 else ''
        elif host=='youtu.be':ident=p.path.strip('/')
        else:return None
        return 'https://www.youtube.com/watch?v='+ident if re.fullmatch(r'[\w-]{11}',ident,re.ASCII) else None
    return None


def select_trailer(observation,url):
    validate_url(url)
    snapshot=observation.get('snapshot') or {}
    actual=urlsplit(snapshot.get('url') or '');wanted=urlsplit(url)
    if (any(observation.get(k) for k in ('blocked','access_gate','certificate_error','cancelled')) or
            actual.scheme!='https' or actual.netloc!=wanted.netloc or
            actual.path.rstrip('/')!=wanted.path.rstrip('/') or actual.query or actual.fragment or
            observation.get('clicked_article')!=wanted.path.rstrip('/') or
            not observation.get('browser_closed') or not snapshot.get('title') or snapshot.get('article_scope') is not True):
        raise AppError('未能确认当前新闻与请求链接一致，或临时浏览器尚未关闭；没有选择其他作品。')
    return _explicit_trailer(snapshot.get('paragraphs') or []), snapshot['title']


def _check_browser_observation(observation):
    for flag, code, message in [
            ('certificate_error', 'certificate_error', '无法验证官方新闻页面的安全证书。'),
            ('access_gate', 'browser_challenge', '官方新闻页面要求完成访问验证。'),
            ('blocked', 'access_denied', '官方新闻页面拒绝访问。')]:
        if observation.get(flag):
            raise _error(code, message)
    # 首页超时也会导致旧辅助组件回报 article_missing。优先保留实际加载故障；
    # 若随后确实已读取目标文章，则不以先前的警告覆盖这次成功。
    if observation.get('snapshot') and observation.get('clicked_article') and not observation.get('error'):
        return
    detail = '\n'.join(str(value) for value in [*observation.get('errors', []), observation.get('error')] if value)
    if re.search(r'\btimeout(?:error)?\b|timed out|err_timed_out', detail, re.I):
        raise _error('timeout', '官方新闻页面加载超时，暂时无法读取预告。', detail)
    if detail:
        raise _error('page_load_incomplete', '官方新闻页面加载失败，暂时无法读取预告。', detail)
    if observation.get('article_missing'):
        raise _error('no_media', '当前公开列表中未找到该篇新闻。')


def observe_article(url,ctx,use_system_proxy=True,timeout=65):
    validate_url(url)
    from netflix_public import _edge
    try:browser=_edge()
    except AppError:raise AppError('读取Disney官方公开新闻需要本机已安装Microsoft Edge；不需要登录。') from None
    helper=Path(__file__).resolve().parent/'tools/disney_press_probe.cjs'
    if not helper.is_file() or hashlib.sha256(helper.read_bytes()).hexdigest()!=HELPER_SHA256:
        raise AppError('官方新闻读取组件版本不匹配，请使用同一版本的完整便携包。')
    folder=Path(tempfile.mkdtemp(prefix='xuanji-disney-control-'));proc=None
    try:
        ctx.check_cancel();request=folder/'input.json';response=folder/'output.json'
        request.write_text(json.dumps({'url':url,'browser':browser,'use_system_proxy':use_system_proxy,
            'cancelFile':str(folder/'cancel'),'profileInfoFile':str(folder/'profile.json')}),'utf8')
        proc=subprocess.Popen([tool_path('node'),str(helper),str(request),str(response)],stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        start=time.monotonic()
        while proc.poll() is None:
            ctx.check_cancel()
            if time.monotonic()-start>timeout:raise _error('timeout', 'Disney官方新闻读取超时，未取得本篇预告。')
            time.sleep(.1)
        if not response.is_file():raise AppError('官方新闻读取未返回结果，请检查完整便携包与Microsoft Edge。')
        observation=json.loads(response.read_text('utf8'))
        for host in observation.get('hosts',[]):sys.audit('video_downloader.request','https://'+host+'/')
        evidence=os.environ.get('LOCAL_MEDIA_BROWSER_EVIDENCE')
        if evidence:
            output=Path(evidence);output.mkdir(parents=True,exist_ok=True)
            (output/('disney-'+hashlib.sha256(url.encode()).hexdigest()[:12]+'.json')).write_text(json.dumps(observation,ensure_ascii=False,indent=2),'utf8')
        _check_browser_observation(observation)
        select_trailer(observation,url)
        return observation
    finally:
        if proc and proc.poll() is None:
            (folder/'cancel').write_text('cancel','ascii')
            try:proc.wait(5)
            except subprocess.TimeoutExpired:
                if os.name=='nt':subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
                else:proc.terminate()
                try:proc.wait(4)
                except subprocess.TimeoutExpired:ctx.diagnostics.append('Disney：本次辅助进程结束状态尚未确认。')
        info=folder/'profile.json'
        if info.is_file():
            try:
                owned=Path(json.loads(info.read_text('utf8'))['profile']).resolve()
                if owned.parent==Path(tempfile.gettempdir()).resolve() and owned.name.startswith('xuanji-disney-public-'):
                    deadline=time.monotonic()+3
                    while owned.exists():
                        try:shutil.rmtree(owned)
                        except FileNotFoundError:break
                        except OSError:
                            if time.monotonic()>=deadline:
                                ctx.diagnostics.append('Disney：本次临时浏览器缓存清理未完成。');break
                            time.sleep(.1)
            except (OSError,ValueError,KeyError):ctx.diagnostics.append('Disney：临时配置清理记录不完整。')
        assert folder.resolve().parent==Path(tempfile.gettempdir()).resolve() and folder.name.startswith('xuanji-disney-control-')
        try:shutil.rmtree(folder)
        except OSError:ctx.diagnostics.append('Disney：本次临时控制目录清理未完成。')


class DisneyPressTrailerIE(InfoExtractor):
    IE_NAME='Disney官方公开预告'
    _VALID_URL=r'https://press\.disneyplus\.com/(?:news|media-kits)/(?P<id>[a-z0-9-]+)'

    @classmethod
    def suitable(cls,url):
        try:validate_url(url);return True
        except (AppError,ValueError):return False

    def __init__(self,ydl,ctx):super().__init__(ydl);self.ctx=ctx

    def _article_target(self, url):
        # 复用当前任务的网络设置。证书错误、HTTP 拒绝及访问验证沿原错误路径返回。
        with self._request_webpage(url, validate_url(url), note=False) as response:
            if response.headers.get('Content-Type', '').split(';')[0].strip().lower() not in ('text/html', 'application/xhtml+xml'):
                raise _error('article_mismatch', '官方新闻地址返回的内容类型无法识别。')
            limit = 4 * 1024 * 1024
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise _error('page_load_incomplete', '官方新闻页面超出可读取的大小。')
            self.ctx.check_cancel()
            return _read_trailer(raw.decode('utf-8-sig', errors='replace'), response.url, url)

    def _real_extract(self,url):
        from downloader import download_failure
        self.ctx.check_cancel()
        self.ctx.progress(0, '正在读取 Disney 官方预告链接')
        primary_error = None
        try:
            parsed = self._article_target(url)
        except (ExtractorError, RequestError, TimeoutError, ConnectionError) as error:
            failure = download_failure(error, url)
            if urlsplit(url).path.startswith('/media-kits/') or failure['code'] not in {'timeout', 'connection_error', 'tls_connection_error', 'dns_error'}:
                raise
            self.ctx.diagnostics.append(failure['message'])
            primary_error = error
            parsed = None
        if parsed is None:
            self.ctx.check_cancel()
            self.ctx.progress(0, '正在用临时 Edge 读取官方新闻')
            try:
                observed = observe_article(url, self.ctx, self._downloader.params.get('proxy') != '')
                parsed = select_trailer(observed, url)
            except Cancelled:
                raise
            except AppError as fallback_error:
                if primary_error and getattr(fallback_error, 'code', None) not in {'access_denied', 'browser_challenge', 'certificate_error'}:
                    self.ctx.diagnostics.append(f'官方新闻浏览器复核：{fallback_error.message}')
                    raise primary_error from None
                raise
        target,title=parsed
        self.ctx.diagnostics.append('Disney 官方页面已确认预告，正在访问 YouTube 读取媒体。作品编号为 '+target.rsplit('=',1)[1])
        return self.url_result(target,ie='Youtube',video_title=title+' · 官方公开预告',url_transparent=True)
