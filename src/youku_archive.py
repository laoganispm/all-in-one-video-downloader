"""用互联网档案馆公开登记的原链接、历史记录和文件摘要核对优酷旧作。"""
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
import math
from pathlib import Path, PurePosixPath
import re
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from common import APP_VERSION, AppError, TaskContext, duration_of, ffmpeg_args, output_path, probe
from publisher_editions import _fail, work_id


BASE = "https://archive.org"
MIB = 1024 * 1024
VIDEO_EXT = {".mp4", ".webm", ".mkv", ".mov", ".avi", ".flv", ".mpg", ".mpeg", ".ogv", ".m4v", ".ts"}


def archive_host(url):
    p = urlsplit(url)
    return p.scheme == "https" and p.netloc == p.hostname and (p.hostname == "archive.org" or p.hostname.endswith(".archive.org"))


class ArchiveRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not archive_host(newurl):
            _fail("publication_unconfirmed", "馆藏请求跳到了档案馆范围以外，无法核对来源。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class SourceLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.works = set()
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script","style"):
            self.hidden = True
        if tag == "a" and not self.hidden:
            ident = work_id(dict(attrs).get("href"))
            if ident:
                self.works.add(ident.rstrip("="))

    def handle_data(self, text):
        if self.hidden:
            return
        for url in re.findall(r"""https?://[^\s<>"'【】（）、。，；]+""", text):
            ident = work_id(url.rstrip(").,;]"))
            if ident:
                self.works.add(ident.rstrip("="))

    def handle_endtag(self, tag):
        if tag in ("script","style"):
            self.hidden = False


def catalog_links(meta):
    found = SourceLinks()
    for field in ("description", "source"):
        values = meta.get(field, "")
        for value in values if isinstance(values, list) else [values]:
            if isinstance(value, str):
                found.feed(value)
    found.close()
    return found.works


def paired_names(media, record, ident):
    stem = PurePosixPath(media["name"]).stem
    return stem.endswith("-" + ident) and record["name"] == stem + ".info.json"


def catalog_identity(meta, ident, media):
    """没有历史提取文件时，只接受明确登记原网址且题名与唯一原件一致的公开条目。"""
    if catalog_links(meta) != {ident}:
        _fail("publication_unconfirmed", "馆藏没有唯一登记这条优酷原链接。")
    title = meta.get("title")
    stem = unicodedata.normalize("NFC", PurePosixPath(media["name"]).stem)
    if not isinstance(title, str) or unicodedata.normalize("NFC", title.strip().removeprefix("Youku: ")) != stem:
        _fail("work_mismatch", "馆藏题名与唯一原视频的文件名不符。")
    for key in ("source", "description"):
        values = meta.get(key, "")
        for value in values if isinstance(values, list) else [values]:
            if not isinstance(value, str):
                continue
            value = value.strip()
            if key == "description":
                value = re.split(r"<br\s*/?>", value, maxsplit=1, flags=re.I)[0].strip()
                value = re.sub(r"^<(b|strong)>(Source|Original (?:URL|video))\s*[:：]</\1>",
                               r"\2: ", value, flags=re.I)
                label = re.match(r"(?:Source|Original (?:URL|video))\s*[:：]\s*", value, re.I)
                if not label:
                    continue
                value = value[label.end():].strip()
            if value.startswith("<"):
                link = re.fullmatch(r"""<a\s+href=(["'])([^"']+)\1(?:\s+rel=(["'])[^"']*\3)?\s*>([^<>]+)</a>""", value, re.I)
                if not link or unescape(link[2]) != unescape(link[4]).strip():
                    continue
                value = unescape(link[2])
            if (work_id(value) or "").rstrip("=") == ident:
                return title.strip().removeprefix("Youku: "), value
    _fail("publication_unconfirmed", "条目提到了这部作品，但没有在来源栏明确登记原视频网址。")


def public_bytes(url, limit, route, ctx):
    handlers = [ArchiveRedirect()]
    if route == "direct":
        handlers.append(ProxyHandler({}))
    req = Request(url, headers={"User-Agent": f"YuhuaiCaotangLaogan-VideoDownloader/{APP_VERSION}", "Accept-Encoding": "identity"})
    ctx.check_cancel()
    try:
        with build_opener(*handlers).open(req, timeout=16) as response:
            data = bytearray()
            while len(data) <= limit:
                ctx.check_cancel()
                chunk = response.read(min(65536, limit + 1 - len(data)))
                if not chunk:
                    return bytes(data)
                data.extend(chunk)
    except HTTPError as exc:
        if exc.code == 404:
            _fail("publication_unavailable", "互联网档案馆没有公开提供这个编号所需的条目或文件。")
        _fail("publication_unavailable", f"互联网档案馆暂未提供公开文件（HTTP {exc.code}）。")
    except (URLError, OSError) as exc:
        _fail("connection_error", "无法连接互联网档案馆，请检查网络后重试。", type(exc).__name__)
    _fail("publication_unconfirmed", "馆藏记录超出可核对的大小。")


def obj(data):
    try:
        value = json.loads(data)
        if isinstance(value, dict):
            return value
    except (ValueError, UnicodeError, RecursionError):
        pass
    _fail("publication_unconfirmed", "馆藏返回的记录格式无法识别。")


def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value > 0 else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def restricted(record):
    return any(str(record.get(k, "")).strip().casefold() not in ("", "false", "0", "none", "no")
               for k in ("is_dark", "private", "access-restricted-item", "nodownload", "stream_only"))


def file_record(row):
    name = row.get("name", "")
    if (not isinstance(name, str) or not name or name.startswith(".") or re.search(r"[/\\\x00-\x1f]", name)
            or restricted(row) or not re.fullmatch(r"[0-9]{1,18}", str(row.get("size", "")))
            or int(row["size"]) <= 0 or not re.fullmatch("[0-9a-f]{40}", str(row.get("sha1", "")))):
        _fail("publication_unconfirmed", "馆藏文件缺少公开的大小或校验值，无法核对录像。")
    return row


def select_records(item, ident):
    meta = item.get("metadata")
    if not meta:
        _fail("publication_unavailable", "按这个优酷编号没有找到公开馆藏，可改用原站或作者提供的链接。")
    if not isinstance(meta, dict) or meta.get("identifier") != "youku-" + ident or meta.get("mediatype") != "movies":
        _fail("work_mismatch", "馆藏编号或资料类型与这条优酷链接不符。")
    if restricted(item) or restricted(meta):
        _fail("access_denied", "此馆藏限制下载，请选择其他公开作品。")
    files = item.get("files")
    if not isinstance(files, list):
        _fail("publication_unconfirmed", "馆藏缺少文件清单。")
    originals = [r for r in files if isinstance(r, dict) and r.get("source") == "original" and isinstance(r.get("name"), str)]
    movies = [r for r in originals if PurePosixPath(r["name"]).suffix.lower() in VIDEO_EXT]
    records = [r for r in originals if r["name"].lower().endswith(".info.json")]
    if len(movies) != 1 or len(records) > 1 or not movies[0]["name"].lower().endswith((".mp4", ".webm", ".flv")):
        _fail("publication_unconfirmed", "馆藏需要能唯一对应作品的 MP4、WebM 或 FLV 原件。")
    media = file_record(movies[0])
    record = file_record(records[0]) if records else None
    if not number(media.get("length")) or (record and int(record["size"]) > MIB):
        _fail("publication_unconfirmed", "馆藏缺少可核对的录像时长或作品记录。")
    if record is None:
        catalog_identity(meta, ident, media)
        return media, None
    links = catalog_links(meta)
    if links != {ident} and (links or not paired_names(media, record, ident)):
        _fail("publication_unconfirmed", "馆藏登记无法唯一对应输入的优酷作品。")
    return media, record


def playback_copy(files, media, base):
    """只选馆方明确登记为同一个原文件衍生版本的单个播放文件。"""
    for ext in (".mp4", ".ogv"):
        matches = [r for r in files if isinstance(r, dict) and r.get("source") == "derivative"
                   and r.get("original") == media["name"] and not restricted(r) and isinstance(r.get("name"), str)
                   and r["name"].lower().endswith(ext) and number(r.get("length"))
                   and abs(number(r["length"]) - number(media["length"])) <= 2
                   and re.fullmatch(r"[1-9][0-9]{0,17}", str(r.get("size",""))) and re.fullmatch(r"[0-9a-f]{40}",str(r.get("sha1","")))
                   and not re.search(r"[/\\\x00-\x1f]", r["name"]) and not r["name"].startswith(".")]
        if len(matches) == 1:
            r, = matches
            return dict(url=base + quote(r["name"],safe=""), name=r["name"], parent=media["name"],
                        sha1=r["sha1"], bytes=int(r["size"]), seconds=number(r["length"]))
        if matches:
            break
    return None


def file_digest(path, ctx):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(MIB), b""):
            ctx.check_cancel()
            digest.update(chunk)
    return digest.hexdigest()


def flv_as_mp4(file, details, ctx):
    from download_integrity import verify_downloaded_video
    video = next(s for s in details["streams"] if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic"))
    audio = next((s for s in details["streams"] if s.get("codec_type") == "audio"), None)
    seconds = duration_of(details)
    output = output_path(file.parent, "转换后的馆藏原件", ".mp4")
    args = ["-v", "error", "-xerror", "-i", str(file), "-map", f"0:{video['index']}"]
    if video.get("codec_name") == "h264" and video.get("pix_fmt") in ("yuv420p", "yuvj420p"):
        args += ["-c:v", "copy"]
    else:
        args += ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "18"]
    if audio:
        args += ["-map", f"0:{audio['index']}"]
        args += ["-c:a", "copy"] if audio.get("codec_name") == "aac" else ["-c:a", "aac", "-b:a", "160k"]
    ctx.progress(80, "正在将已核对的 FLV 录像保存为 MP4")
    ctx.run(ffmpeg_args(args + ["-movflags", "+faststart", str(output)]), duration=seconds)
    ready = probe(output, ctx)
    v = next((s for s in ready["streams"] if s.get("codec_type") == "video"), {})
    audios = [s.get("codec_name") for s in ready["streams"] if s.get("codec_type") == "audio"]
    if (v.get("codec_name") != "h264" or audios != (["aac"] if audio else []) or abs(duration_of(ready)-seconds) > 2
            or any(not 0 <= video[dim] - v[dim] <= 1 for dim in ("width", "height"))):
        _fail("work_mismatch", "保存为 MP4 后的轨道、画面尺寸或时长与馆藏原件不符。")
    checked = verify_downloaded_video(output, ctx)
    return output, dict(integrity=checked, width=v["width"], height=v["height"], duration=duration_of(ready),
                        archive_saved_variant="馆藏 FLV 转为 MP4", saved_file_sha256=file_digest(output, ctx))


def recover_playback(edition, temp, params, ctx, original_video):
    """独立校验馆方播放副本，输出兼容 Windows 的 MP4，并返回实际输出摘要。"""
    from downloader import _direct
    from download_integrity import verify_downloaded_video
    copy = edition["archive_playback"]
    ctx.progress(0, "馆藏原文件未通过完整解码，正在核对馆方为同一原件制作的播放副本")
    transfer = TaskContext(temp, lambda p,m:ctx.progress(p*.6,m), ctx.cancel_event)
    file = Path(_direct(copy["url"], temp, transfer, 0, 1, params.get("network_route","system")))
    ctx.check_cancel()
    check = hashlib.sha1()
    with file.open("rb") as stream:
        for chunk in iter(lambda:stream.read(MIB), b""):
            ctx.check_cancel()
            check.update(chunk)
    if file.stat().st_size != copy["bytes"] or check.hexdigest() != copy["sha1"]:
        _fail("work_mismatch", "馆方播放副本的文件校验值不符，临时文件已清理。")
    details = probe(file, ctx)
    video = next((v for v in details["streams"] if v.get("codec_type")=="video" and not v.get("disposition",{}).get("attached_pic")), {})
    if not video or not any(v.get("codec_type")=="audio" for v in details["streams"]) or abs(duration_of(details)-copy["seconds"])>2:
        _fail("work_mismatch", "播放副本的音画轨道或时长与馆藏记录不符。")
    height = min(int(original_video["height"]),int(video["height"]))
    height -= height % 2
    if height < 2:
        _fail("unconfirmed_video","馆藏播放副本没有可用的画面尺寸。")
    out = output_path(temp,"已核对的播放副本",".mp4")
    ctx.progress(65, "正在将馆方播放副本保存为 MP4")
    ctx.run(ffmpeg_args(["-nostdin","-v","error","-xerror","-i",str(file),"-map","0:v:0","-map","0:a:0",
                         "-vf",f"scale=-2:{height}","-c:v","libx264","-preset","veryfast","-crf","18","-pix_fmt","yuv420p",
                         "-c:a","aac","-b:a","160k","-movflags","+faststart",str(out)]), duration=copy["seconds"])
    ready = probe(out, ctx)
    if abs(duration_of(ready)-edition["archive_duration"])>2:
        _fail("work_mismatch", "输出成片与馆藏原录像的时长不符。")
    try:
        checked = verify_downloaded_video(out,ctx)
    except AppError as exc:
        if getattr(exc,"code",None) != "media_integrity_error":
            raise
        _fail("media_integrity_error","馆藏原件与播放副本均未通过完整解码，临时文件已清理。",exc.detail)
    final_video = next(s for s in ready["streams"] if s["codec_type"]=="video")
    return out, dict(integrity=checked,width=final_video["width"],height=final_video["height"],duration=duration_of(ready),
                     archive_saved_variant="馆方播放副本",archive_playback_file_sha1=check.hexdigest(),
                     saved_file_sha256=file_digest(out,ctx),actual_source_url=copy["url"])


def record_identity(entry, ident, catalog, media, record):
    length = number(media["length"])
    if set(entry) == {ident} and isinstance(entry[ident], dict):
        old = entry[ident]
        title, source = old.get("title"), old.get("origurl")
        catalog_title = catalog.get("title")
        if (not paired_names(media, record, ident) or old.get("vidid") != ident
                or (work_id(source) or "").rstrip("=") != ident
                or not isinstance(title, str) or not title.strip() or not isinstance(catalog_title, str)
                or unicodedata.normalize("NFC", title.strip()) != unicodedata.normalize("NFC", catalog_title.strip())
                or not isinstance(old.get("uploader"), str) or not old["uploader"].strip()
                or ("duration" in old and (not number(old["duration"]) or abs(number(old["duration"]) - length) > 2))):
            _fail("work_mismatch", "旧版登记的优酷编号、原网址、题名或录像文件名不一致。")
        return title.strip(), source, "编号式历史记录", "历史记录与馆藏" if "duration" in old else "馆藏文件登记"
    expected = number(entry.get("duration"))
    source, title = entry.get("webpage_url"), entry.get("title")
    if (catalog_links(catalog) != {ident} or entry.get("extractor_key") != "Youku" or entry.get("id") != ident
            or (work_id(source) or "").rstrip("=") != ident or not isinstance(title, str) or not title.strip()
            or not expected or abs(expected - length) > 2):
        _fail("work_mismatch", "历史记录的原作品编号、原网址或片长与公开馆藏不符。")
    return title.strip(), source, "提取器历史记录", "历史记录与馆藏"


def resolve_archive(original_url, route, ctx):
    original = work_id(original_url)
    if not original:
        _fail("invalid_media_url", "请单独粘贴一条含作品编号的优酷网址。")
    ident = original.rstrip("=")
    catalog = "youku-" + ident
    ctx.progress(0, "正在按优酷作品编号核对互联网档案馆的公开记录")
    raw = public_bytes(f"{BASE}/metadata/{catalog}", 3 * MIB, route, ctx)
    catalog_record = obj(raw)
    media, record = select_records(catalog_record, ident)
    base = f"{BASE}/download/{catalog}/"
    record_hash = None
    if record:
        metadata = public_bytes(base + quote(record["name"], safe=""), int(record["size"]), route, ctx)
        if len(metadata) != int(record["size"]) or hashlib.sha1(metadata).hexdigest() != record["sha1"]:
            _fail("work_mismatch", "历史作品记录与馆藏校验值不一致。")
        title, source, kind, length_source = record_identity(obj(metadata), ident, catalog_record["metadata"], media, record)
        record_hash = hashlib.sha256(metadata).hexdigest()
    else:
        title, source = catalog_identity(catalog_record["metadata"], ident, media)
        kind, length_source = "馆藏来源栏与同名原件", "馆藏文件登记，原站片长未知"
    return dict(input_work_url=original_url, source_video_id=ident, archive_identifier=catalog,
                archive_item_url=f"{BASE}/details/{catalog}", archive_title=title,
                archive_record_kind=kind, archive_duration_source=length_source,
                archive_duration=number(media["length"]), archive_source_url=source,
                archive_sha1=media["sha1"], archive_bytes=int(media["size"]), archive_height=int(number(media.get("height"))),
                archive_record_sha256=record_hash, archive_catalog_sha256=hashlib.sha256(raw).hexdigest(),
                archive_playback=playback_copy(catalog_record["files"],media,base), published_url=base + quote(media["name"], safe=""))
