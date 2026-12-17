"""视频号分享页：本机授权 → 腾讯元宝解析 → 视频号详情 → 腾讯媒体文件。"""
import json
import secrets
import time
import urllib.request
import urllib.error
from urllib.parse import urlsplit, parse_qs, urlencode
from common import AppError, Cancelled, output_path, probe, duration_of, ffmpeg_args
from wechat_auth import SessionStore, YuanbaoClient, NoRedirect, UA, AuthRequired

CHANNELS = 'https://channels.weixin.qq.com'
PREVIEW = CHANNELS + '/finder-preview/pages/feed'

def is_wechat_url(url):
    try: p = urlsplit(url)
    except ValueError: return False
    host = (p.hostname or '').lower().rstrip('.')
    return ((host == 'weixin.qq.com' and p.path.startswith('/sph/')) or
            (host == 'channels.weixin.qq.com' and p.path.startswith('/finder-preview/')))

def preview_keys(parsed):
    data = parsed.get('data')
    if not isinstance(data, dict): raise AppError('元宝没有返回视频号解析结果，请检查分享链接或稍后重试。')
    try: query = parse_qs(urlsplit(data.get('playable_url') or '').query)
    except (ValueError, TypeError): query = {}
    token = (query.get('token') or [''])[0]
    export_id = (query.get('eid') or [''])[0] or data.get('wx_export_id')
    if not token or not export_id:
        raise AppError('元宝未提供可播放的视频信息。链接可能已失效、内容受限，或接口已经变化。', '缺少预览授权或视频标识；不会将此问题误报为登录过期。')
    return str(token), str(export_id)

def feed_request(token, export_id, network_route='system'):
    params = urlencode({'_rid': f'{int(time.time()):x}-{secrets.token_hex(4)}', '_pageUrl': PREVIEW})
    reference = PREVIEW + '?' + urlencode({'entry_card_type': 48, 'comment_scene': 39, 'appid': 0,
                                          'token': token, 'entry_scene': 0, 'eid': export_id})
    body = json.dumps({'baseReq': {'generalToken': token}, 'exportId': export_id}).encode()
    request = urllib.request.Request(CHANNELS + '/finder-preview/api/feed/get_feed_info?' + params,
        data=body, headers={'User-Agent': UA, 'Accept': 'application/json', 'Content-Type': 'application/json',
                            'Origin': CHANNELS, 'Referer': reference})
    # 元宝 Cookie 不发送给视频号接口或媒体分发服务器。
    try:
        handlers=[NoRedirect()]
        if network_route=='direct':handlers.insert(0,urllib.request.ProxyHandler({}))
        with urllib.request.build_opener(*handlers).open(request, timeout=25) as response:
            raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024: raise AppError('视频号详情过大，已停止解析')
        result = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code == 429: raise AppError('视频号暂时限制了请求频率，请稍后重试。') from None
        raise AppError(f'视频号详情请求失败（HTTP {exc.code}），请稍后重试。') from None
    except (urllib.error.URLError, OSError):
        raise AppError('连接视频号失败，请检查网络后重试。') from None
    except (ValueError, UnicodeError):
        raise AppError('视频号返回格式发生变化，暂时无法解析。') from None
    if not isinstance(result, dict): raise AppError('视频号返回的数据格式无法识别。')
    if result.get('errCode') not in (None, 0, '0'):
        raise AppError('视频号未提供该内容的访问结果，请检查链接权限或稍后重试。')
    return result

def media_url(url):
    try:
        p = urlsplit(url); host = (p.hostname or '').lower()
        valid = p.scheme == 'https' and not p.username and not p.password and p.port in (None, 443)
        valid = valid and any(host == domain or host.endswith('.' + domain) for domain in ('video.qq.com', 'tc.qq.com', 'qpic.cn'))
    except (ValueError, TypeError): valid = False
    if not valid: raise AppError('视频号返回了未识别的媒体地址，已停止下载。', '只接受已识别的腾讯 HTTPS 媒体域名；未向其他地址发送授权信息。')
    return url

def profile_from_feed(result, share_url):
    data = result.get('data') or {}
    feed = data.get('feedInfo') or {}
    if not isinstance(feed, dict): raise AppError('视频号详情格式发生变化。')
    url = None
    for key in ('h264VideoInfo', 'h265VideoInfo', 'videoInfo'):
        item = feed.get(key)
        if isinstance(item, dict): url = item.get('videoUrl') or item.get('url')
        if url: break
    url = url or feed.get('videoUrl')
    if not url: raise AppError('视频号未返回可下载的视频流。该内容可能已删除、受权限限制，或不属于普通视频。')
    author = data.get('authorInfo') or feed.get('authorInfo') or {}
    return {'direct_url': media_url(url), 'title': str(feed.get('title') or feed.get('description') or feed.get('desc') or '视频号视频'),
            'author': str(author.get('nickname') or '') if isinstance(author, dict) else '',
            'url': share_url, 'extractor': '微信视频号 · 腾讯元宝授权', 'duration': None}

def resolve(share_url, directory, ctx, network_route='system'):
    store = SessionStore(directory)
    session = store.load()
    ctx.check_cancel(); ctx.progress(0, '正在检查本机保存的元宝授权')
    client = YuanbaoClient(session['cookies'],network_route=network_route)
    try:
        user_id = client.verify()
        store.save(client.cookies, user_id)
        session=store.load()
        ctx.check_cancel(); ctx.progress(0, '正在解析视频号分享链接')
        result = client.request('/api/weixin/get_parse_result', {'type': 'video_channel_url', 'url': share_url, 'scene': 1})
        store.save(client.cookies, user_id)
    except AuthRequired:
        try:store.invalidate(session)
        except (OSError,ValueError,AppError):
            ctx.diagnostics.append('本次授权已失效，但未能保存失效标记；请在视频号授权中重新登录。')
        raise
    ctx.check_cancel()
    token, export_id = preview_keys(result)
    profile = profile_from_feed(feed_request(token, export_id,network_route=network_route), share_url)
    ctx.check_cancel()
    return profile

class MediaRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        media_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def save_media(profile, folder, ctx, mode='video', index=0, total=1, network_route='system'):
    target = output_path(folder, profile['title'][:90], '.mp4')
    partial = target.with_suffix('.mp4.part')
    url = media_url(profile['direct_url'])
    try:
        request = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': CHANNELS + '/', 'Accept-Encoding': 'identity'})
        handlers=[MediaRedirect()]
        if network_route=='direct':handlers.insert(0,urllib.request.ProxyHandler({}))
        with urllib.request.build_opener(*handlers).open(request, timeout=20) as response:
            media_url(response.url)
            size = int(response.headers.get('Content-Length') or 0); count = 0
            with partial.open('wb') as stream:
                while True:
                    ctx.check_cancel(); block = response.read(64 * 1024)
                    if not block: break
                    stream.write(block); count += len(block)
                    pct = min(count / size, .97) if size else 0
                    ctx.progress((index + pct) / total * 100, f'正在下载视频号：{count/1048576:.1f} MB' + (f' / {size/1048576:.1f} MB' if size else ''))
            if not count or (size and size != count): raise AppError('视频号文件下载不完整，请重新提交该链接。')
        ctx.check_cancel()
        try:
            info = probe(partial, ctx)
        except Cancelled: raise
        except AppError:
            raise AppError('下载内容不是可读取的视频。可能使用了当前版本不支持的媒体封装或加密，未生成成功结果。') from None
        if not any(s.get('codec_type') == 'video' for s in info.get('streams', [])):
            raise AppError('下载结果不含有效视频轨道，未生成成功结果。')
        profile['duration'] = duration_of(info)
        if mode == 'audio':
            if not any(s.get('codec_type') == 'audio' for s in info.get('streams', [])):
                raise AppError('该视频没有音轨，无法保存为 MP3。请改选“视频与音频”。')
            audio = output_path(folder, profile['title'][:90], '.mp3')
            audio_part = audio.with_suffix('.mp3.part')
            try:
                ctx.run(ffmpeg_args(['-i', str(partial), '-vn', '-c:a', 'libmp3lame', '-b:a', '192k', '-f', 'mp3', str(audio_part)]), profile['duration'])
                ctx.check_cancel(); audio_part.replace(audio)
                return str(audio)
            finally: audio_part.unlink(missing_ok=True)
        ctx.check_cancel(); partial.replace(target)
        return str(target)
    except Cancelled: raise
    except urllib.error.HTTPError as exc:
        raise AppError(f'腾讯媒体下载失败（HTTP {exc.code}），请重新解析链接后再试。', '媒体地址可能过期或访问受限；元宝授权仍保留。') from None
    except (urllib.error.URLError, TimeoutError):
        raise AppError('连接腾讯媒体服务器失败，请检查网络后重新提交。') from None
    except OSError:
        raise AppError('保存视频号文件失败，请检查网络、磁盘空间和输出目录权限。') from None
    finally:
        partial.unlink(missing_ok=True)

def public_metadata(profile):
    # 带签名的媒体 URL 与预览 token 只在内存使用，不进入历史记录或结果文件。
    return {key: profile.get(key) for key in ('title', 'author', 'url', 'extractor', 'duration')}
