"""核对作者明列的优酷作品和同一 GitHub 项目内提供下载的普通视频文件。"""
from dataclasses import dataclass
import hashlib
import html
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote

from common import AppError, TaskContext, duration_of, ffmpeg_args, output_path, probe
from publisher_editions import MARKDOWN_LINK, REFERENCES, _fail, _parts, project_name, read_public_text, work_id


KNOWN_WORK = "XNDAyNzM5MzM2OA=="
KNOWN_FILE = "oxenoxeno/RL_DuelingDQN_Super_Mario/blob/master/Level_1-1_pass.mp4"


@dataclass(frozen=True)
class RepoFile:
    repo: str
    ref: str
    path: str

    @property
    def address(self):
        return f"https://github.com/{self.repo}/blob/{quote(self.ref)}/{quote(self.path)}"


def file_page(address):
    p = _parts(address)
    if not p or p.scheme != "https" or p.hostname != "github.com" or p.fragment or p.query not in ("", "raw=true", "raw=1"):
        return None
    if re.search(r"%(?:2f|5c|25)|%(?![0-9a-f]{2})", p.path, re.I):
        return None
    parts = unquote(p.path).strip("/").split("/")
    if len(parts) < 5 or parts[2] != "blob" or not re.fullmatch(r"[\w.-]+",parts[3],re.ASCII):
        return None
    if any(not s or s in (".","..") or s.endswith((".", " ")) or not re.fullmatch(r"[\w. ()-]+",s) for s in parts):
        return None
    repo = project_name("https://github.com/" + "/".join(parts[:2]))
    if not repo or Path(parts[-1]).suffix.casefold() not in (".mp4", ".webm"):
        return None
    return RepoFile(repo,parts[3],"/".join(parts[4:]))


def file_pair(document, original, chosen):
    """只接受单个演示小节中相邻的作品行和作者下载行，跨小节复用文件时拒绝混配。"""
    document = re.sub(r"<!--.*?(?:-->|\Z)", lambda m:"\n"*m[0].count("\n"), document, flags=re.S)
    groups = []
    group = None
    fence = ""
    for n,raw in enumerate(document.splitlines(),1):
        line = raw.strip()
        marker = re.match(r"^(~~~+|\x60{3,})", line)
        if marker:
            if not fence:
                fence = marker[0]
            elif marker[0].startswith(fence):
                fence = ""
            group = None
            continue
        if fence or not line:
            continue
        if line.startswith("#"):
            group = None
            if re.fullmatch(r"#{1,6}\s+(?:demo video|演示视频)\s*#*",line,re.I):
                group = [n, []]
                groups.append(group)
            continue
        if group is not None:
            line = html.unescape(MARKDOWN_LINK.sub(r"\1",line))
            group[1].append((n,line))
    matches = []
    for header,rows in groups:
        if len(rows) != 2:
            continue
        pair = []
        for (_,line), label in zip(rows, (r"Demo Video|演示视频|优酷",r"Demo Video Download|演示视频下载|视频文件下载")):
            row = re.fullmatch(r"(?:\d+[.)]\s*|[-*+]\s+)?(?:"+label+r")\s*[:：]\s*<?(https?://[^\s<>;；]+)>?[\s;；]*",line,re.I)
            if row:
                pair.append(row[1])
        if len(pair)==2:
            origin, resource = work_id(pair[0]), file_page(pair[1])
            if origin and resource:
                matches.append((origin,resource,[header,rows[0][0],rows[1][0]]))
    relevant = [(w,f,lines) for w,f,lines in matches if w==original or f==chosen]
    if not relevant or any(w!=original or f!=chosen for w,f,_ in relevant):
        _fail("publication_unconfirmed","作者说明没有把这条优酷作品与所选视频文件唯一对应。")
    return sorted({n for _,_,lines in relevant for n in lines})


def file_revision(document, chosen):
    tag = re.search(r'<script\b[^>]*\bdata-target="react-app\.embeddedData"[^>]*>(.*?)</script>',document,re.S)
    try:
        data = json.loads(tag[1])["payload"]
        route, layout = data["codeViewBlobLayoutRoute"], data["codeViewLayoutRoute"]
        repo, blob, ref = layout["repo"], route["blob"], route["refInfo"]
        commit = ref["currentOid"]
        short = blob["headerInfo"]["shortPath"]
        if (layout["path"] == route["path"] == chosen.path and ref["name"] == chosen.ref
            and f'{repo["ownerLogin"]}/{repo["name"]}'.casefold() == chosen.repo.casefold()
            and blob["headerInfo"]["isGitLfs"] is False and re.fullmatch(r"[0-9a-f]{40}",commit)
            and re.fullmatch(r"[0-9a-f]{7,40}",short) and blob["displayName"] == chosen.path.rsplit("/",1)[-1]):
            return commit, short
    except (ValueError,TypeError,KeyError):
        pass
    _fail("publication_unconfirmed","无法核实作者项目里的普通视频文件及其版本，请检查文件页面。")


def resolve_file(original, chosen, route, ctx):
    if original in REFERENCES and REFERENCES[original].repo.casefold()!=chosen.repo.casefold():
        _fail("publication_changed","该项目与这部作品已核对的作者不一致。")
    if original == KNOWN_WORK and chosen.repo.casefold() != KNOWN_FILE.split("/blob/")[0].casefold():
        _fail("publication_changed","该项目与演示作者不一致。")
    ctx.progress(0,"正在核对作者的视频文件和发布说明")
    page,_ = read_public_text(chosen.address,route,ctx,2*1024*1024)
    commit, prefix = file_revision(page,chosen)
    base = f"https://raw.githubusercontent.com/{chosen.repo}/{commit}/"
    document,digest = read_public_text(base+"README.md",route,ctx)
    lines = file_pair(document,original,chosen)
    return dict(input_work_url=f"https://v.youku.com/v_show/id_{original}.html",
                publisher_project="https://github.com/"+chosen.repo, publisher_source_lines=lines,
                publisher_readme_sha256=digest, publisher_check="固定提交中的作者下载说明",
                publisher_file_page=chosen.address,publisher_commit=commit,publisher_blob_prefix=prefix,
                source_video_id=original.rstrip("="),published_url=base+quote(chosen.path))


def save_file_edition(edition, folder, params, ctx, inspect_only):
    from download_integrity import verify_downloaded_video
    from download_policy import format_selector
    from downloader import _direct
    name = Path(unquote(edition["published_url"].rsplit("/",1)[-1]))
    archive = bool(edition.get("archive_identifier"))
    title = edition["archive_title"] if archive else name.stem
    info = dict(title=title, url=edition["published_url"], extractor="InternetArchive" if archive else "GitHub",
                public_route="youku_public_archive" if archive else "publisher_edition", **edition)
    if archive:
        info["duration"] = edition["archive_duration"]
    if inspect_only:
        return info,None
    quality = params.get("quality","best")
    format_selector(quality)
    audio = params.get("mode","video")=="audio"
    if archive and not audio and quality != "best" and edition["archive_height"] > int(quality):
        _fail("no_downloadable_format","馆藏原片超过所选清晰度上限，请提高上限或选择最佳可用。")
    with TemporaryDirectory(prefix="视频原件-",dir=folder) as tmp:
        temp = Path(tmp)
        transfer = TaskContext(temp,lambda p,m:ctx.progress(p*.8,m),ctx.cancel_event)
        file = Path(_direct(edition["published_url"],temp,transfer,0,1,params.get("network_route","system")))
        size = file.stat().st_size
        identity = hashlib.sha1() if archive else hashlib.sha1(f"blob {size}\0".encode("ascii"))
        digest = hashlib.sha256()
        with file.open("rb") as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b""):
                ctx.check_cancel()
                identity.update(chunk)
                digest.update(chunk)
        if archive:
            if size != edition["archive_bytes"] or identity.hexdigest() != edition["archive_sha1"]:
                _fail("work_mismatch","实际下载的录像与馆藏原件的大小或校验值不符。")
            info["source_file_sha1"] = identity.hexdigest()
        elif not identity.hexdigest().startswith(edition["publisher_blob_prefix"]):
            _fail("work_mismatch","实际下载的文件与作者项目登记的文件标识不一致。")
        else:
            info["source_blob_sha1"] = identity.hexdigest()
        details = probe(file,ctx)
        video = next((s for s in details.get("streams",[]) if s.get("codec_type")=="video" and not s.get("disposition",{}).get("attached_pic")),None)
        if not video or not duration_of(details):
            _fail("no_media","视频原文件没有可核实的画面和片长。")
        if archive and abs(duration_of(details) - edition["archive_duration"]) > 2:
            _fail("work_mismatch","实际成片的时长与馆藏登记不一致。")
        if not audio and quality!="best" and not 0<int(video.get("height") or 0)<=int(quality):
            _fail("no_downloadable_format","视频原文件超出当前清晰度上限，请选择最佳可用或提高上限。")
        info.update(duration=duration_of(details),height=video["height"],width=video["width"],format_id="source",
                    source_file_sha256=digest.hexdigest())
        if audio:
            if not any(s.get("codec_type")=="audio" for s in details.get("streams",[])):
                _fail("no_media","视频原文件没有音轨。")
            output = temp/"音轨.mp3"
            ctx.run(ffmpeg_args(["-v","error","-xerror","-i",str(file),"-map","0:a:0","-c:a","libmp3lame","-b:a","192k",str(output)]),duration=info["duration"])
            if not any(s.get("codec_type")=="audio" for s in probe(output,ctx).get("streams",[])):
                raise AppError("未生成有效的音频文件。")
        else:
            output = file
            try:
                info["integrity"] = verify_downloaded_video(output,ctx)
            except AppError as exc:
                if getattr(exc,"code",None) != "media_integrity_error":
                    raise
                if not (archive and edition.get("archive_playback")):
                    _fail("media_integrity_error","视频原文件未通过完整解码，临时文件已清理。",exc.detail)
                from youku_archive import recover_playback
                output, recovered = recover_playback(edition,temp,params,ctx,video)
                info.update(recovered)
            if archive and "archive_saved_variant" not in info:
                info["actual_source_url"] = edition["published_url"]
                if details["format"].get("format_name") == "flv":
                    from youku_archive import flv_as_mp4
                    output, converted = flv_as_mp4(file, details, ctx)
                    info.update(converted)
                else:
                    info.update(archive_saved_variant="馆藏原文件",saved_file_sha256=digest.hexdigest())
        ctx.check_cancel()
        ext = output.suffix
        if archive and not audio and info.get("archive_saved_variant")=="馆藏原文件" and details["format"].get("format_name")=="mpegts":
            ext = ".ts"
        target = output_path(folder,f'{title} [{edition["source_video_id"]}]',ext)
        output.replace(target)
        if not audio:
            info["integrity"].update(filepath=str(target),sha256=info.get("saved_file_sha256",digest.hexdigest()))
    return info,str(target)
