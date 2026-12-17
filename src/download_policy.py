"""下载参数：清晰度选择与已验证的站点请求兼容策略。"""
from urllib.parse import urlsplit
import re
from common import AppError

QUALITY_CHOICES=[
    ('最佳可用清晰度','best'),
    ('最高 4320p · 8K','4320'),
    ('最高 2160p · 4K','2160'),
    ('最高 1440p','1440'),
    ('最高 1080p','1080'),
    ('最高 720p','720'),
    ('最高 480p','480'),
    ('最高 360p','360'),
    ('最高 240p · 省流','240'),
    ('最高 144p · 省流','144'),
]

def exclude_weibo_posters(info):
    """部分微博响应把封面也放进候选格式。静态封面不能用作视频或音频。"""
    if info.get('extractor_key') not in ('Weibo','WeiboMobile','WeiboVideo') or not info.get('formats'):
        return
    pictures={'jpg','jpeg','png','webp','avif','bmp'}
    def photo(fmt):
        suffix=urlsplit(fmt.get('url')or '').path.lower().rsplit('.',1)[-1]
        return (fmt.get('ext')or '').lower() in pictures or suffix in pictures
    streams=[f for f in info['formats'] if not photo(f)]
    if not streams:
        error=AppError('微博只返回了封面图，未取得可下载的视频。请确认原帖含有可播放的视频。')
        error.code='poster_only'
        raise error
    info['formats']=streams

def format_selector(quality='best', *, vertical=False):
    if quality not in {v for _,v in QUALITY_CHOICES}:raise AppError('清晰度设置无效，请重新选择')
    if quality=='best':return 'bestvideo*+bestaudio/best'
    if quality in ('144','240'):
        # 省流选项优先较低码率的音轨，保留有声单文件及普通音轨回退。
        regular = (f'bestvideo[height<={quality}]+bestaudio[abr<=64]/'
                   f'best[height<={quality}]/bestvideo[height<={quality}]+bestaudio')
    else:
        regular = f'bestvideo*[height<={quality}]+bestaudio/best[height<={quality}]'
    if not vertical:
        return regular
    # 限制竖屏的短边。保留真实宽高，缺少任一维度时不得猜测视频是竖屏。
    portrait = regular.replace(f'[height<={quality}]',f'[width>0][width<={quality}][height>{quality}]')
    return regular + '/' + portrait


def youtube_single_file(selected, formats):
    """仅在同一部视频有等规格的普通音画文件时，减少独立轨道连接。"""
    if len(selected) != 1 or len(selected[0].get('requested_formats') or []) != 2:
        return selected
    video, audio = selected[0]['requested_formats']
    if (not video.get('height') or video.get('vcodec') in (None, 'none')
            or audio.get('acodec') in (None, 'none') or video.get('acodec') != 'none'
            or audio.get('vcodec') != 'none' or video.get('has_drm') or audio.get('has_drm')):
        return selected
    for other in reversed(formats):
        if (other.get('protocol') != 'https' or other.get('has_drm') or other.get('fragments')
                or other.get('vcodec') in (None,'none') or other.get('acodec') in (None,'none')
                or other.get('height') != video['height'] or other.get('width') != video.get('width')
                or (other.get('fps') or 0) < (video.get('fps') or 0)
                or (other.get('dynamic_range') or 'SDR') != (video.get('dynamic_range') or 'SDR')
                or (audio.get('language') and audio['language'] != other.get('language'))
                or (other.get('audio_channels') or 0) < (audio.get('audio_channels') or 0)
                or (other.get('abr') or 0) < (audio.get('abr') or 0)
                or (other.get('vbr') or 0) < (video.get('vbr') or 0)):
            continue
        from transport_compat import youtube_media_url
        if youtube_media_url(other.get('url')):
            return [other]
    return selected

def apply_site_options(options,url):
    host=(urlsplit(url).hostname or '').lower()
    if host in ('dai.ly','dailymotion.com','v.ifeng.com','www.threads.com','www.threads.net','threads.com','threads.net','coub.com','www.coub.com') or host.endswith('.dailymotion.com'):
        # 只为实测需要 TLS/HTTP 浏览器兼容的站点启用。无账号、无外部解析服务。
        from yt_dlp.networking.impersonate import ImpersonateTarget
        options['impersonate']=ImpersonateTarget.from_str('chrome')
    if host in ('coub.com','www.coub.com'):
        options['socket_timeout']=30
    if host.endswith('.france24.com') or host=='france24.com':
        options['check_formats']='selected'

def fill_declared_resolution(info):
    # 来源只提供 format_note="480P" 时，使用来源声明选档；实际尺寸仍以 ffprobe 为准。
    for fmt in info.get('formats') or []:
        if fmt.get('height') is None:
            m=re.fullmatch(r'\s*(\d{3,4})[pP]\s*',fmt.get('format_note') or '')
            if m:
                fmt['height']=int(m[1]);fmt['resolution_source']='source_format_note'

def is_internal_hls(url):
    """仅允许解析器产生的有限长度内存清单；用户输入仍只接收HTTP(S)。"""
    if not isinstance(url,str) or not url.startswith('data:'):return False
    import base64,binascii
    prefix='data:application/vnd.apple.mpegurl;base64,'
    if not url.startswith(prefix) or len(url)>2_000_000:raise AppError('内部播放清单类型或长度不受支持')
    try:data=base64.b64decode(url[len(prefix):],validate=True)
    except (ValueError,binascii.Error) as error:raise AppError('内部播放清单编码无效') from error
    if not data.lstrip(b'\xef\xbb\xbf \r\n\t').startswith(b'#EXTM3U'):raise AppError('内部播放清单格式无效')
    return True
