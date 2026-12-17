"""按作者公开项目说明核对同一作品的优酷和 YouTube 发行地址。"""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import html
import math
import re
import time
from urllib.parse import parse_qs, unquote, urlsplit

import requests

from common import AppError


@dataclass(frozen=True)
class Reference:
    repo: str
    video: str
    title: str
    lines: tuple


# 2026-12-14 核对的项目说明。保存作品编号、原文行号和完整文档摘要。
REFERENCES = {
    "XMzkxMjI4ODY2OA==": Reference("libingzeng/BART-Animations", "2veK2uj-yFk", "厨房动画", (35, 51)),
    "XMzkxMjMxOTk4MA==": Reference("libingzeng/BART-Animations", "yfTIEGcqGfU", "机器人动画", (36, 52)),
    "XMzkxMjMwMDAxNg==": Reference("libingzeng/BART-Animations", "U0Dylgw_qUk", "博物馆动画", (37, 53)),
    "XODg3ODY2Mjg0": Reference("netbeen/flyingACE", "EL8_TlL1kLY", "飞行游戏演示", (6, 7, 87, 88)),
    "XMjgyMjM0MTYwNA==": Reference("kbengine/kbengine", "sWtk3CfxyGY", "服务器压力测试演示", (44, 45)),
    "XMzQ4ODQ1MzQxNg==": Reference("neo-robotics/NRC", "u59L_q37pxc", "车辆协同演示", (17, 19)),
}
README_DIGEST = {
    "libingzeng/BART-Animations": "880b8691d19ce1443b2e03b6e2b5a4dfdd4f7e5df7e856a885cba8827a861855",
    "netbeen/flyingACE": "d8a455a07f8fc9966d6776f6da6ab96d4bab468fcb0ea1ead60952dad8115a87",
    "kbengine/kbengine": "2dd0b8a770be7e6c7e75b85e77dbe68794c4fc59027d490a08bdb84d5bcd6861",
    "neo-robotics/NRC": "47d5a4f6e3699d8eb996e6105f3c6a474d8d7fd16217052e68ef4299e50a42b3",
}
URL = re.compile(r'https?://[^\s<>()\[\]{}"“”\'，。；、（）]+', re.I)
MARKDOWN_LINK = re.compile(r'\[[^\]\n]{0,500}\]\((https?://[^()\s]+)\)')
PROJECT = re.compile(r"/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_][A-Za-z0-9_.-]{0,99})/?")
YOUKU = re.compile(r"/v_show/id_(X[A-Za-z0-9_-]{5,48}={0,2})(?:\.html)?/?")
YOUKU_ID = re.compile(r"X[A-Za-z0-9_-]{5,48}={0,2}")
YOUTUBE = re.compile(r"[A-Za-z0-9_-]{11}")
PLATFORM = re.compile(r"(?i)youtube|youku|优酷")
SINGULAR = re.compile(r"同一(?:个|部|段|条)?(?:演示|作品|视频)|演示视频|(?:our|the same)\s+(?:demo\s+)?video\b", re.I)
MAX_README = 512 * 1024


def _fail(code, message, detail=""):
    error = AppError(message, detail)
    error.code = code
    raise error


def _parts(address):
    if not isinstance(address, str) or len(address) > 4096 or re.search(r"[\s\\\x00-\x1f]", address):
        return None
    try:
        parsed = urlsplit(address)
        if parsed.scheme in ("https", "http") and parsed.netloc == parsed.hostname:
            return parsed
    except ValueError:
        pass
    return None


def work_id(address):
    parsed = _parts(address)
    if not parsed or parsed.fragment:
        return None
    tracking = {"spm", "from", "sharefrom", "sharekey", "source", "sharetype", "ishttps"}
    query = parse_qs(parsed.query, keep_blank_values=True)
    path = unquote(parsed.path)
    if parsed.hostname == "v.youku.com" and path == "/video":
        values = query.get("vid", [])
        catalog_fields = {"vid", "scm", "alginfo", "scg_id"}
        if set(query) <= tracking | catalog_fields and len(values) == 1 and YOUKU_ID.fullmatch(values[0]):
            return values[0]
    elif set(query) <= tracking:
        if parsed.hostname == "v.youku.com":
            match = YOUKU.fullmatch(path)
            return match[1] if match else None
        if parsed.hostname == "player.youku.com":
            match = re.fullmatch(r"/embed/([^/]+)/?", path)
            if match and YOUKU_ID.fullmatch(match[1]):
                return match[1]
    return None


def is_topic_page(address):
    parsed = _parts(address)
    return bool(parsed and parsed.hostname == "t.youku.com" and re.fullmatch(r"/yep/page/pc/[A-Za-z0-9_-]+/?", parsed.path))


def native_work_page(address):
    """优酷新版首页卡片与经典播放页共用 vid。只转换已识别的单片地址。"""
    parsed = _parts(address)
    if parsed and parsed.hostname == "v.youku.com" and parsed.path == "/video":
        ident = work_id(address)
        if ident:
            return f"https://v.youku.com/v_show/id_{ident}.html"
    return address


def project_name(address):
    parsed = _parts(address)
    if not parsed or parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.query or parsed.fragment not in ("", "readme"):
        return None
    match = PROJECT.fullmatch(parsed.path)
    if match and not match[2].endswith((".git", ".")) and ".." not in match[2]:
        return "/".join(match.groups())
    return None


def _youtube_id(address):
    p = _parts(address)
    if not p or p.fragment:
        return None
    if p.hostname == "youtu.be" and not p.query:
        candidate = p.path.lstrip("/") if p.path.count("/") == 1 else ""
    elif p.hostname in ("youtube.com", "www.youtube.com") and p.path == "/watch":
        args = parse_qs(p.query, keep_blank_values=True)
        candidate = args["v"][0] if set(args) == {"v"} and len(args["v"]) == 1 else ""
    else:
        return None
    return candidate if YOUTUBE.fullmatch(candidate) else None


_COURSE_SOURCES = re.compile(
    r"\b(?:tutorial|lesson)\s+\d+\s+video\b[^.!?]{0,100}\b(?:sources|versions)\s+below\s*[:.]?$"
    r"|第\s*[\d一二三四五六七八九十]+\s*课.{0,20}视频.{0,25}(?:以下来源|发行地址如下)[：:]?$", re.I)
_VERSION_LABEL = re.compile(r"(English|Chinese)\s+version|英语版|英文版|中文版|普通话版", re.I)
_PLATFORM_ROW = re.compile(r"(?:[-*+]\s+)?(YouTube|YouKu|优酷|Facebook|BiliBili|哔哩哔哩)\s*[:：]\s*<?(https?://[^\s<>]+)>?", re.I)


def _course_groups(lines, original):
    """按单课声明和语言小节核对地址，保留实际说明的行号。"""
    groups = []
    sections = []
    intro = None
    section = None
    for number, line in lines:
        if _COURSE_SOURCES.search(line):
            intro, section = number, None
            continue
        if intro is None:
            continue
        if _VERSION_LABEL.fullmatch(line):
            section = [(set(), set(), intro), (set(), set(), number)]
            sections.append(section)
            continue
        row = _PLATFORM_ROW.fullmatch(line)
        if not row or section is None:
            intro = section = None
            continue
        label, url = row[1].casefold(), row[2]
        if label in ("youtube", "youku", "优酷"):
            origin = work_id(url) if label != "youtube" else None
            edition = _youtube_id(url) if label == "youtube" else None
            if not (origin or edition):
                section.clear()
                intro = section = None
                continue
            section.append(({origin} if origin else set(), {edition} if edition else set(), number))
    editions = {}
    for entries in sections:
        if not entries:
            continue
        origins = set().union(*(entry[0] for entry in entries))
        videos = set().union(*(entry[1] for entry in entries))
        if origins and videos:
            for video in videos:
                editions.setdefault(video, set()).update(origins)
            groups.append(entries)
    if any(original in origins and len(origins) > 1 for origins in editions.values()):
        _fail("publication_ambiguous", "语言小节把多个优酷作品指向同一版本，请在作者页面核对。")
    return groups


def find_pair(document, original, repo):
    """接受同名作品、作者明确并列的演示链接，以及已人工核对的单作品小节。"""
    reference = REFERENCES.get(original)
    named = defaultdict(list)
    groups = []
    headings = []
    previous = None
    intro = ""
    fence = ""
    course_lines = []
    # 保持原文行号，同一份说明中隐藏的注释和代码示例不提供发行证据。
    document = re.sub(r"<!--.*?(?:-->|\Z)", lambda m: "\n" * m[0].count("\n"), document, flags=re.S)
    for number, raw in enumerate(document.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        marker = re.match(r"^(~~~+|\x60{3,})", line)
        if marker:
            course_lines.append((number, ""))
            token = marker[0]
            if not fence:
                fence = token
            elif token.startswith(fence):
                fence = ""
            previous = None
            intro = ""
            continue
        if fence:
            continue
        heading = re.match(r"^(#{1,6})\s+(.+)", line)
        if heading:
            course_lines.append((number, heading[2].strip()))
            depth = len(heading[1])
            headings = [h for h in headings if h[0] < depth] + [(depth, heading[2].strip().casefold(), number)]
            previous = None
            intro = heading[2]
            continue
        line = html.unescape(MARKDOWN_LINK.sub(r"\1", re.sub(r"\x60[^\x60]*\x60", "", line)))
        course_lines.append((number, line))
        tokens = list(URL.finditer(line))
        origins = {v for m in tokens if (v := work_id(m[0]))}
        editions = {v for m in tokens if (v := _youtube_id(m[0]))}
        if not origins and not editions:
            previous = None
            intro = line
            continue
        item = (origins, editions, number)
        if origins and editions:
            if SINGULAR.search(line) and not re.search(r"对比|不同|不是同一|comparison|versus", line, re.I):
                groups.append([item])
            previous = None
        else:
            # 去掉平台标签后保留作者的作品名，如 Kitchen、Robot 或 Demo。
            prefix = line[:tokens[0].start()]
            name = PLATFORM.sub("", prefix).strip(" \t-*+>_[]<:：|").casefold()
            scope = tuple(headings)
            generic = name in ("link", "video", "videos", "链接", "视频", "合集", "推荐", "其他")
            if name and not generic and len(name) <= 120 and re.fullmatch(r"[\w \-·（）()]+", name):
                named[(scope, name)].append(item)
                previous = None
            elif not name:
                if previous:
                    before, caption = previous
                    pinned = (reference and reference.repo.casefold() == repo.casefold()
                              and original == "XMjgyMjM0MTYwNA==" and headings and headings[-1][1] == "stresstest")
                    if SINGULAR.search(caption) or pinned:
                        groups.append([before, item])
                previous = (item, intro)
            else:
                previous = None
        intro = ""
    groups.extend(named.values())
    groups.extend(_course_groups(course_lines, original))
    matches = {}
    for group in groups:
        origins = set().union(*(r[0] for r in group))
        editions = set().union(*(r[1] for r in group))
        if original not in origins or not editions:
            continue
        if len(origins) != 1 or len(editions) != 1:
            _fail("publication_ambiguous", "作者说明列出了多部作品，无法为这条优酷链接确定唯一对应的视频。")
        video, = editions
        matches.setdefault(video, set()).update(r[2] for r in group)
    if len(matches) != 1:
        _fail("publication_unconfirmed", "作者说明没有为这条优酷链接明确标出唯一的 YouTube 版本。请核对项目网址，或取消勾选后使用原链接。")
    video, = matches
    if reference and (repo.casefold() != reference.repo.casefold() or video != reference.video):
        _fail("publication_changed", "作者项目与已核对的作品记录不一致，请查看当前发布说明。")
    return video, sorted(matches[video])


def read_public_text(url, network_route, ctx, limit=MAX_README):
    # 使用访客请求，网络配置只作用于本次连接。
    with requests.Session() as client:
        client.trust_env = False
        proxies = requests.utils.get_environ_proxies(url) if network_route == "system" else {}
        for attempt in range(2):
            ctx.check_cancel()
            try:
                with client.get(url, proxies=proxies, timeout=(6, 8), allow_redirects=False, stream=True) as res:
                    if res.status_code != 200:
                        _fail("publication_unavailable", f"作者的公开项目说明暂时无法读取（HTTP {res.status_code}）。")
                    data = bytearray()
                    until = time.monotonic() + 18
                    for part in res.iter_content(16384):
                        ctx.check_cancel()
                        if len(data) + len(part) > limit or time.monotonic() > until:
                            _fail("publication_unavailable", "作者说明超过本次读取范围，请检查项目地址。")
                        data.extend(part)
                return data.decode("utf-8-sig"), hashlib.sha256(data).hexdigest()
            except (requests.RequestException, UnicodeError) as exc:
                temporary = isinstance(exc, (requests.Timeout, requests.ConnectionError))
                if isinstance(exc, requests.exceptions.SSLError):
                    temporary = "UNEXPECTED_EOF" in str(exc)
                if attempt or not temporary:
                    _fail("publication_unavailable", "未能读取作者的公开项目说明，请检查网络及项目网址。", type(exc).__name__)
                ctx.progress(0, "读取作者说明时连接中断，正在重新连接")


def _read_project(repo, network_route, ctx):
    return read_public_text(f"https://raw.githubusercontent.com/{repo}/HEAD/README.md", network_route, ctx)


def resolve_edition(original_url, project, network_route, ctx):
    original = work_id(original_url)
    from publisher_files import file_page, resolve_file
    selected = file_page(project)
    if selected and original:
        ctx.check_cancel()
        return resolve_file(original, selected, network_route, ctx)
    repo = project_name(project)
    reference = REFERENCES.get(original)
    if not original or not repo or (reference and repo.casefold() != reference.repo.casefold()):
        _fail("publication_unconfirmed", "请使用单条优酷作品链接和对应作者的 GitHub 项目主页。")
    ctx.check_cancel()
    if reference:
        repo, video, lines = reference.repo, reference.video, list(reference.lines)
        digest, check = README_DIGEST[repo], "随包保存的作者说明（2026-12-14）"
    else:
        ctx.progress(0, "正在读取作者说明，核对同一作品的两个发布地址")
        document, digest = _read_project(repo, network_route, ctx)
        video, lines = find_pair(document, original, repo)
        check = "本次联网核对的作者说明"
    return {"input_work_url": f"https://v.youku.com/v_show/id_{original}.html",
            "publisher_project": "https://github.com/" + repo, "publisher_source_lines": lines, "publisher_check": check,
            "publisher_readme_sha256": digest, "source_video_id": video, "published_url": "https://youtu.be/" + video}


def extract_edition(ydl, edition, inspect_only):
    video = edition["source_video_id"]
    page = "https://www.youtube.com/watch?v=" + video
    info = ydl.extract_info(page, download=False, process=False)
    if (not isinstance(info, dict) or info.get("id") != video or info.get("extractor_key") != "Youtube"
            or info.get("_type", "video") != "video" or info.get("is_live") or info.get("live_status") in ("is_upcoming", "post_live")):
        _fail("work_mismatch", "实际播放器未返回作者标注的这部完整点播视频。")
    duration = info.get("duration")
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        _fail("unconfirmed_video", "作者发布的视频缺少可核对的片长。")
    info.update(_local_duration_validation="strict_bidirectional", _local_expected_duration=duration,
                _local_duration_tolerance_seconds=2)
    return ydl.process_ie_result(info, download=not inspect_only)
