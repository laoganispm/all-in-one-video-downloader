"""识别花椒手机原房间和大武汉正文播放器，区分评论、推荐与主作品。"""
from html.parser import HTMLParser
from pathlib import Path
import hashlib
import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.utils import clean_html, get_element_by_class, get_element_html_by_class

from attributed_replay import room_url
from publisher_editions import _fail, _parts


# 两个不同的真实花椒房间被通用下载网站交付了同一个宣传文件。
PROMO_BYTES = 6_316_568
PROMO_SHA256 = "e0b657dbf35b717967278756b0ded9d01d2567a1760738790543bcc52a2a9ccb"


def huajiao_room(url):
    canonical = room_url(url)
    return canonical if canonical and canonical.startswith("https://www.huajiao.com/l/") else None


def verify_room_page(room, final_url, title, *, native_room=False):
    """房间可以跨手机与桌面地址，但不能落到已结束、首页或另一个房间。"""
    if not room:
        return
    page = _parts(final_url)
    if page and page.hostname in ("huajiao.com", "www.huajiao.com", "h.huajiao.com"):
        final_room = huajiao_room(final_url)
        if page.path in ("", "/", "/l/finished") or (final_room and final_room != room):
            _fail("no_public_replay", "花椒链接已转到首页、结束页或其他房间，未取得本场回放。")
    headline = re.sub(r"[\W_]+", "", title or "")
    if not native_room and headline == "花椒直播直播眼前精彩":
        _fail("no_public_replay", "这个播放器只给出了花椒的宣传标题，未能确认本场回放。可选择注明原房间的投稿录像。")


def reject_room_promo(filename, output_dir):
    """只检验本任务目录中的文件，大小相同的正常短片仍按内容判断。"""
    if not filename:
        return
    path = Path(filename)
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(Path(output_dir).resolve()):
        return
    if path.stat().st_size != PROMO_BYTES:
        return
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest == PROMO_SHA256:
        path.unlink()
        _fail("no_public_replay", "取得的是已核实的 15 秒花椒宣传片，已丢弃。本场回放尚未取得。")


class _Frames(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == "iframe":
            fields = dict(attrs)
            if "hidden" not in fields and fields.get("aria-hidden") != "true":
                self.urls.append(fields.get("src"))


def player_id(url):
    p = _parts(url)
    if not p or p.scheme != "https" or p.hostname != "app.app.dawuhanapp.com" or p.path != "/video/player/index" or p.fragment:
        return None
    query = parse_qs(p.query, keep_blank_values=True)
    optional_empty = {"next", "channel", "type"}
    if (set(query) - {"vid", "sid", "autoStart", "thumb", "customid"} - optional_empty
            or any(len(v) != 1 for v in query.values()) or any(query[k] != [""] for k in query.keys() & optional_empty)):
        return None
    vid = query.get("vid", [""])[0]
    return vid if re.fullmatch(r"[1-9][0-9]{0,11}", vid) else None


def article_player(url, html):
    p = _parts(url)
    if (not p or p.hostname not in ("www.dawuhanapp.com", "www.app.dawuhanapp.com", "dawuhanapp.com")
            or not re.fullmatch(r"/(?:shipin/)?p/[1-9][0-9]{1,12}\.html", p.path)):
        return None
    article = get_element_html_by_class("video-main", html)
    if not article:
        return None
    title = clean_html(get_element_by_class("video-title", article)) or ""
    content = get_element_html_by_class("video-content", article) or ""
    player = get_element_html_by_class("player", content) or ""
    frames = _Frames()
    frames.feed(player)
    frames.close()
    if not title or not frames.urls:
        return None
    if len(frames.urls) != 1 or not player_id(frames.urls[0]):
        _fail("publisher_player_unavailable", "报道正文中的播放器无法唯一对应这条视频。")
    return title, frames.urls[0]


def publisher_match(url, html, read_player, resolve):
    host = urlsplit(url).hostname
    if host == "h.huajiao.com":
        path = urlsplit(url).path
        if path == "/l/finished" and "花椒直播结束" in html:
            _fail("no_public_replay", "花椒标明这场直播已结束，原分享页没有提供本场回放。")
        if room_url(url):
            stage = get_element_html_by_class("js_video_wrap_2", html) or ""
            match = resolve(url, stage) if stage else None
            if not match or match.get("route") not in ("schema", "video", "meta"):
                _fail("no_public_replay", "这条花椒分享页没有提供本场可保存的点播录像。可在花椒客户端查看直播状态。")
            return match
        return None
    article = article_player(url, html)
    if not article:
        return None
    title, frame = article
    body, final_url, status = read_player(frame, player_id(frame))
    if status != 200:
        _fail("publisher_player_unavailable", f"《{title}》的发行方播放器返回 HTTP {status}，当前无法下载。")
    if player_id(final_url) != player_id(frame):
        _fail("publisher_player_unavailable", "发行方播放器跳转后的作品编号无法核对。")
    match = resolve(final_url, body)
    if not match or match.get("route") not in ("schema", "video", "meta"):
        _fail("publisher_player_unavailable", f"已找到《{title}》的发行方播放器，但播放器没有提供可下载的媒体。")
    return dict(match, title=title)
