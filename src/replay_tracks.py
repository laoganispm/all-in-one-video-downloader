"""用下载的两个原始分轨内的 SIDX 逐段核对，保留各自的终点。"""
from math import isfinite
from pathlib import Path
import struct


def segment_index(path):
    """只接受单个完整平面索引，允许首帧编码延迟，索引必须覆盖到文件最后一字节。"""
    with path.open("rb") as f:
        return _read_index(f,path.stat().st_size)


def _read_index(f,total,*,max_start=.08):
    while f.tell() < min(total,2*1024*1024):
        header=f.read(8)
        if len(header)!=8:
            return None
        size,kind=struct.unpack(">I4s",header)
        if size<8 or size>2*1024*1024 or f.tell()+size-8>total:
            return None
        if kind!=b"sidx":
            if kind not in (b"ftyp",b"moov",b"free",b"skip",b"styp"):
                return None
            f.seek(size-8,1)
            continue
        block=f.read(size-8)
        if len(block)<24 or block[0] not in (0,1):
            return None
        scale=struct.unpack_from(">I",block,8)[0]
        pos=28 if block[0] else 20
        if not scale or len(block)<pos+4:
            return None
        pts,skip=struct.unpack_from(">QQ" if block[0] else ">II",block,12)
        if skip or pts/scale>max_start:
            return None
        count=struct.unpack_from(">H",block,pos+2)[0]
        if not count or len(block)!=pos+4+count*12:
            return None
        start=f.tell()
        ticks=0
        for i in range(count):
            length,duration,_=struct.unpack_from(">III",block,pos+4+12*i)
            if length<8 or length>=2**31 or duration==0 or start+length>total:
                return None
            start+=length
            ticks+=duration
        if start!=total:
            return None
        return dict(seconds=ticks/scale,segments=count,bytes=total,scale=scale,ticks=ticks,start_seconds=pts/scale)



HEAD_BYTES=65536


def _inspect_head(ydl,fmt,ctx):
    """只读公开分轨开头。忽略不支持范围请求、返回被压缩或索引不完整的响应。"""
    import io
    import re
    from urllib.parse import urlsplit
    from yt_dlp.networking import Request
    from yt_dlp.networking.exceptions import RequestError
    from common import AppError,Cancelled
    address=fmt.get("url")
    if not isinstance(address,str) or fmt.get("has_drm") or fmt.get("fragments"):return None
    parsed=urlsplit(address)
    if parsed.scheme!="https" or parsed.hostname!=parsed.netloc or not parsed.netloc.endswith((".bilivideo.com",".yirujs.com",".mountaintoys.cn")):
        return None
    headers={k:v for k,v in (fmt.get("http_headers") or {}).items()
             if k.lower() in ("user-agent","accept","referer","origin")}
    headers.update({"Range":f"bytes=0-{HEAD_BYTES-1}","Accept-Encoding":"identity"})
    ctx.check_cancel()
    try:
        with ydl.urlopen(Request(address,headers=headers)) as res:
            if res.status!=206 or res.headers.get("Content-Encoding","identity").lower()!="identity":return None
            match=re.fullmatch(r"bytes 0-([0-9]{1,5})/([0-9]{1,15})",res.headers.get("Content-Range",""))
            if not match:return None
            count,total=int(match[1])+1,int(match[2])
            if count!=min(HEAD_BYTES,total) or total<=HEAD_BYTES:return None
            if fmt.get("filesize") and int(fmt["filesize"])!=total:return None
            chunk=res.read(count)
            ctx.check_cancel()
            if len(chunk)!=count:return None
            # 预检考虑首帧非零时间戳。最终成片验收沿用原门槛。
            entry=_read_index(io.BytesIO(chunk),total,max_start=1)
            if not entry:return None
            return dict(entry,read_bytes=count,format_id=str(fmt.get("format_id") or ""))
    except Cancelled:raise
    except RequestError as exc:
        if getattr(exc,"status",None) in (401,403,412,429,451):
            code=exc.status
            error=AppError(f"来源未接受录像轨道查询（HTTP {code}），本次已停止。")
            error.code="rate_limited" if code==429 else "access_denied"
            raise error from exc
        return None
    except (OSError,ValueError,struct.error,EOFError):
        return None


def select_replay(ydl,formats,selected,choose,expected,ctx,edition):
    """只对明确短缺的公开视频轨改选同一作品，用原选择器保留用户的清晰度上限。"""
    import json
    from common import AppError
    if type(expected) not in (int,float) or not isfinite(expected) or expected<=5:return selected
    checked={}
    rejected=set()
    evidence=[]
    attempt=selected
    def header(fmt):
        key=fmt.get("url")
        if key not in checked:checked[key]=_inspect_head(ydl,fmt,ctx)
        return checked[key]
    for _ in range(4):
        if len(attempt)!=1:break
        tracks=attempt[0].get("requested_formats") or []
        if len(tracks)!=2:break
        video=[v for v in tracks if v.get("acodec")=="none" and v.get("vcodec") not in ("none",None)]
        audio=[a for a in tracks if a.get("vcodec")=="none" and a.get("acodec") not in ("none",None)]
        if len(video)!=1 or len(audio)!=1:break
        v,a=video[0],audio[0]
        if not v.get("url") or not a.get("url") or v["url"] in rejected:break
        ctx.progress(0,"正在核对录像的音画时长")
        vi=header(v)
        if not vi:
            if not rejected:return selected
            break
        if abs(vi["seconds"]-expected)<=2:
            if rejected:
                edition["replay_track_check"]["alternative"]=vi
                ctx.diagnostics.append("原画质的视频轨与节目时长不符，已选择清晰度上限内的另一条公开轨道。")
            else:
                edition["replay_track_check"]=dict(video=vi,expected=expected)
            return attempt
        ai=header(a)
        if not ai or abs(ai["seconds"]-expected)>.08 or ai["seconds"]-vi["seconds"]-vi["start_seconds"]<=5:
            if not rejected:return selected
            break
        evidence.append(dict(video=vi,audio=ai,gap=ai["seconds"]-vi["seconds"],
                             minimum_gap=ai["seconds"]-vi["seconds"]-vi["start_seconds"]))
        edition["replay_track_check"]=dict(rejected=evidence,expected=expected)
        rejected.add(v["url"])
        attempt=choose([f for f in formats if f.get("url") not in rejected])
    if not evidence:return selected
    delta=min(t["gap"] for t in evidence)
    message=(f"已检查的 {len(evidence)} 条视频轨比音频短约 {delta:.1f} 秒，未找到符合当前画质要求的完整替代轨道。"
             "已在整片下载前停止。可改选其他分段，或只保存音频。")
    err=AppError(message,json.dumps(edition["replay_track_check"],ensure_ascii=False))
    err.code="source_track_mismatch"
    raise err


def source_indexes(info,folder):
    """在 FFmpeg 合并前读取当前任务下载的分轨。无法验证时维持原检查。"""
    if info.get("extractor_key")!="BiliBili" or not info.get("_local_check_replay_tracks"):
        return None
    formats=info.get("requested_formats") or []
    files=info.get("__files_to_merge") or []
    if len(formats)!=2 or len(files)!=2:
        return None
    try:
        out={}
        for fmt,name in zip(formats,files):
            path=Path(name)
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(Path(folder).resolve()):
                return None
            if Path(fmt.get("filepath") or "").resolve()!=path.resolve():
                return None
            codecs=[kind for kind in ("video","audio") if fmt.get(kind[0]+"codec") not in ("none",None,"")]
            if len(codecs)!=1 or codecs[0] in out:
                return None
            idx=segment_index(path)
            if not idx:
                return None
            out[codecs[0]]=idx
        return out
    except (OSError, ValueError, TypeError, struct.error):
        return None


def match_tail(info,actual_seconds,video_times,streams):
    """只在节目结尾为短音频尾段且轨道与完整分片索引吻合时，按各自原轨核对。"""
    data=info.get("_local_replay_indexes")
    if not data or not info.get("_local_check_replay_tracks") or info.get("extractor_key")!="BiliBili":
        return None
    try:
        expected=float(info["_local_expected_duration"])
        limit=float(info["_local_duration_tolerance_seconds"])
        video=float(data["video"]["seconds"])
        audio=float(data["audio"]["seconds"])
        video_out,=map(float,video_times)
        audio_out,=(float(s["duration"]) for s in streams if s.get("codec_type")=="audio")
        container=float(actual_seconds)
        if not all(isfinite(v) and v>0 for v in (expected,limit,video,audio,video_out,audio_out,container)):
            return None
        if not (0<limit<=2 and abs(expected-video_out)>limit and 0<audio-video<=min(5,expected*.005)):
            return None
        if max(abs(audio-expected),abs(container-expected),abs(audio_out-audio),abs(video_out-video))>.08:
            return None
        return dict(passed=True,method="source_track_indexes",expected_seconds=expected,
                    actual_seconds=container,difference_seconds=abs(container-expected),
                    tolerance_seconds=.08,video_track_seconds=[video_out],audio_track_seconds=[audio_out],
                    source_indexes=data,audio_tail_seconds=audio-video)
    except (KeyError,TypeError,ValueError,OverflowError):
        return None
