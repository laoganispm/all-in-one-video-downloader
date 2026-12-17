"""下载前的确定性判断与策略计划，不发网络请求，不把计划记为执行结果。"""
from urllib.parse import urlsplit

from common import AppError

RETIRED = {'yizhibo.com': '一直播', 'jiupainews.com': '九派新闻'}
PAGE_DOMAINS = ('douyin.com','iesdouyin.com','bilibili.com','b23.tv','bilibili.tv',
                'youtube.com','youtu.be','kuaishou.com','gifshow.com','xiaohongshu.com','xhslink.com',
                'vimeo.com','dailymotion.com','reddit.com','weibo.com',
                'youku.com','iqiyi.com','v.qq.com','news.qq.com')

def domain(url):
    try:return (urlsplit(url).hostname or '').lower().rstrip('.')
    except ValueError:return ''

def under(host,root):return host==root or host.endswith('.'+root)

def retired_site(url):
    host=domain(url)
    return next((name for root,name in RETIRED.items() if under(host,root)),None)

def require_maintained(url):
    name=retired_site(url)
    if name:
        error=AppError(name+'已停止支持。请使用发布方在其他平台提供的单条作品链接。')
        error.code='site_retired'
        raise error

def mode_conflict(url):
    host=domain(url)
    # 播放页与短分享链接不能当作文件。真实文件及未知无扩展名端点仍按服务器响应处理。
    from downloader import DIRECT_EXT
    if any(urlsplit(url).path.lower().endswith(ext) for ext in DIRECT_EXT):return False
    return any(under(host,root) for root in PAGE_DOMAINS)

def plan_download(url,mode='video'):
    host=domain(url)
    name=retired_site(url)
    if name:return dict(domain=host,state='stopped',reason='site_retired',steps=[])
    from wechat import is_wechat_url
    if is_wechat_url(url):
        return dict(domain=host,state='planned',reason=None,steps=['wechat_authorized','transfer','integrity'])
    if mode=='original':
        return dict(domain=host,state='blocked' if mode_conflict(url) else 'planned',
                    reason='page_is_not_file' if mode_conflict(url) else None,steps=['file_response','integrity'])
    from wechat import is_wechat_url
    steps=(['wechat_authorized'] if is_wechat_url(url) else
           ['site_extractor','generic_page','declared_media','embedded_player','anonymous_browser_if_eligible'])
    return dict(domain=host,state='planned',reason=None,steps=steps+['format_selection','transfer','integrity'],
                note='列出适用策略，实际执行结果以解析器、公开匹配方法和完整性收据为准。')
