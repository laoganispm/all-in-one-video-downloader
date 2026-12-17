"""按站点隔离的 Cookie 存储；仅保存用户主动导入或在独立窗口取得的会话。"""
import json
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from http.cookiejar import Cookie, MozillaCookieJar
from common import AppError
from storage import data_directory
from wechat_auth import _crypt

SITES = {
    'douyin': ('抖音', 'https://www.douyin.com/', ('douyin.com', 'iesdouyin.com')),
    'kuaishou': ('快手', 'https://www.kuaishou.com/', ('kuaishou.com', 'gifshow.com')),
    'xiaohongshu': ('小红书', 'https://www.xiaohongshu.com/', ('xiaohongshu.com', 'xhslink.com')),
    'iqiyi': ('爱奇艺', 'https://www.iqiyi.com/', ('iqiyi.com',)) ,
    'vimeo': ('Vimeo', 'https://vimeo.com/log_in', ('vimeo.com',)),
    'dailymotion': ('Dailymotion', 'https://www.dailymotion.com/', ('dailymotion.com',)),
    'reddit': ('Reddit', 'https://www.reddit.com/login/', ('reddit.com',)),
    'imdb': ('IMDb', 'https://www.imdb.com/', ('imdb.com',)),
    'bilibili': ('哔哩哔哩', 'https://www.bilibili.com/', ('bilibili.com', 'b23.tv')),
    'youtube': ('YouTube', 'https://www.youtube.com/', ('youtube.com', 'youtu.be')),
    'tiktok': ('TikTok', 'https://www.tiktok.com/', ('tiktok.com',)),
    'instagram': ('Instagram', 'https://www.instagram.com/', ('instagram.com',)),
    'facebook': ('Facebook', 'https://www.facebook.com/', ('facebook.com', 'fb.watch')),
    'twitter': ('X', 'https://x.com/', ('x.com', 'twitter.com', 't.co')),
    'weibo': ('微博', 'https://weibo.com/', ('weibo.com', 'weibo.cn')),
    'youku': ('优酷', 'https://www.youku.com/', ('youku.com',)),
    'tencent': ('腾讯视频', 'https://v.qq.com/', ('qq.com',)),
    'mango': ('芒果 TV', 'https://www.mgtv.com/', ('mgtv.com',)),
    'twitch': ('Twitch', 'https://www.twitch.tv/', ('twitch.tv',)),
}

def domain_allowed(domain, site):
    host = domain.lower().lstrip('.').rstrip('.')
    if site=='tencent':return host=='qq.com' or host=='v.qq.com' or host.endswith('.v.qq.com')
    return any(host == root or host.endswith('.' + root) for root in SITES[site][2])

def site_for_url(url):
    host = urlsplit(url).hostname or ''
    return next((key for key in SITES if domain_allowed(host, key)), None)

def cookie_record(cookie):
    return {'domain': cookie.domain, 'path': cookie.path or '/', 'name': cookie.name,
            'value': cookie.value, 'secure': bool(cookie.secure), 'expires': cookie.expires or 0,
            'domain_initial_dot': cookie.domain_initial_dot, 'domain_specified': cookie.domain_specified}

def populate_optional_session(directory, url, jar, diagnostics):
    """会话文件损坏不阻断公开内容；不删除凭据，不重试权限或访问验证。"""
    site=site_for_url(url)
    if not site:return 0
    try:
        SiteSessions(directory).populate(site,jar)
    except AppError:
        diagnostics.append('本站保存的会话无法读取，本次继续尝试公开内容；需要身份验证时可在“站点授权”更新会话。')
    return len(jar)

class SiteSessions:
    def __init__(self, directory=None):
        self.directory = Path(directory or data_directory()) / '站点会话'

    def path(self, site):
        if site not in SITES: raise AppError('尚未配置这个站点的授权入口')
        return self.directory / (site + '.bin')

    def load(self, site):
        p = self.path(site)
        if not p.exists(): return []
        try:
            data = json.loads(_crypt(p.read_bytes(), True))
            if data.get('site') != site or data.get('version') != 1: raise ValueError()
            return [c for c in data['cookies'] if domain_allowed(c['domain'], site)
                    and (not c.get('expires') or c['expires'] > time.time())]
        except Exception:
            raise AppError('无法读取该站点的本机会话，请在“站点授权”中重新保存。') from None

    def save(self, site, cookies):
        safe = [c for c in cookies if domain_allowed(c.get('domain', ''), site)
                and c.get('name') and c.get('value') and (not c.get('expires') or c['expires'] > time.time())]
        if not safe: raise AppError('没有取得该站点仍有效的 Cookie。请先访问或登录站点，再保存。')
        p = self.path(site); p.parent.mkdir(parents=True, exist_ok=True)
        data = {'version': 1, 'site': site, 'saved_at': int(time.time()), 'cookies': safe}
        tmp = p.with_suffix('.' + uuid.uuid4().hex + '.tmp')
        try:
            tmp.write_bytes(_crypt(json.dumps(data, ensure_ascii=False).encode('utf-8')))
            tmp.replace(p)
        finally: tmp.unlink(missing_ok=True)
        return len(safe)

    def import_file(self, site, path):
        if Path(path).stat().st_size > 4 * 1024 * 1024: raise AppError('Cookie 文件过大，请仅导出所选站点的会话。')
        jar = MozillaCookieJar()
        # 导出工具常用 0 表示会话 Cookie；先读取，再按正数到期时间过滤。
        try: jar.load(str(path), ignore_discard=True, ignore_expires=True)
        except Exception: raise AppError('无法读取 Cookie 文件。请选择 Netscape 格式的 cookies.txt。') from None
        return self.save(site, [cookie_record(c) for c in jar])

    def forget(self, site): self.path(site).unlink(missing_ok=True)

    def populate(self, site, jar):
        for c in self.load(site):
            jar.set_cookie(Cookie(0, c['name'], c['value'], None, False, c['domain'],
                                 c.get('domain_specified', True), c.get('domain_initial_dot', False),
                                 c.get('path', '/'), True, c.get('secure', True), c.get('expires') or None,
                                 not bool(c.get('expires')), None, None, {}))
