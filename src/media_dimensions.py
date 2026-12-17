"""公开 MP4 的有限读取和尺寸核对。只读取容器头，不执行远端文件。"""
import re
from urllib.parse import urlsplit
from common import AppError,Cancelled

HEAD=256*1024
LIMIT=2*1024*1024
def problem(code,message):
    exc=AppError(message);exc.code=code;raise exc

def _box(buf,offset):
    if offset<0 or offset+8>len(buf):return None
    length=int.from_bytes(buf[offset:offset+4],'big')
    typ=buf[offset+4:offset+8];hlen=8
    if length==1:
        if offset+16>len(buf):return None
        length=int.from_bytes(buf[offset+8:offset+16],'big');hlen=16
    if length<hlen:return None
    return typ,offset+hlen,offset+length

def children(buf,kind):
    pos=0
    for _ in range(2048):
        box=_box(buf,pos)
        if not box:return
        typ,start,end=box
        if end>len(buf):return
        if typ==kind:yield buf[start:end]
        pos=end

def _only(buf,kind):
    return next(children(buf,kind),b'')

def dimensions(moov):
    """读取视频轨对应的标准可视样本描述。最终成片仍用 ffprobe 核验。"""
    sizes=[]
    for track in children(moov,b'trak'):
        media=_only(track,b'mdia')
        if _only(media,b'hdlr')[8:12]!=b'vide':continue
        table=_only(_only(media,b'minf'),b'stbl')
        desc=_only(table,b'stsd')
        if len(desc)<8 or int.from_bytes(desc[4:8],'big')!=1:return None
        box=_box(desc,8)
        if not box:return None
        kind,start,end=box
        if kind==b'encv':problem('protected_media','该视频轨道带有加密保护，已停止处理。')
        if kind not in (b'avc1',b'avc3',b'hev1',b'hvc1',b'av01',b'vp09',b'mp4v') or end>len(desc) or end-start<78:return None
        width=int.from_bytes(desc[start+24:start+26],'big')
        height=int.from_bytes(desc[start+26:start+28],'big')
        if not (0<width<=65535 and 0<height<=65535):return None
        sizes.append((width,height))
    return sizes[0] if len(sizes)==1 else None

def _fetch(request,offset,length,ctx):
    ctx.check_cancel()
    with request(offset,offset+length-1) as response:
        status=getattr(response,'status',None)
        if status==206:
            match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+|\*)',response.headers.get('Content-Range',''),re.I)
            if not match or int(match[1])!=offset or int(match[2])<offset:return b'',False,0
            total=int(match[3])if match[3]!='*'else 0
        elif status==200 and not offset:
            total=int(response.headers.get('Content-Length','0') or '0')
            # 无 Range 的小文件最多读取 2 MiB，绝不为查看信息下载大文件。
            length=min(LIMIT,total)if 0<total<=LIMIT else length
        else:return b'',False,0
        if response.headers.get('Content-Encoding','identity').lower() not in ('identity',''):return b'',False,0
        raw=bytearray()
        while len(raw)<length:
            ctx.check_cancel()
            chunk=response.read(min(65536,length-len(raw)))
            if not chunk:break
            raw.extend(chunk)
        return bytes(raw),status==206,total

def read_size(request,ctx):
    """从首部找到 moov 或按 mdat 大小直接定位尾部，最多两个请求。"""
    buf,ranges,total=_fetch(request,0,HEAD,ctx)
    offset=0;pos=0
    for i in range(64):
        box=_box(buf,pos)
        if not box:return None
        kind,start,end=box
        if i==0 and kind not in (b'ftyp',b'free',b'mdat',b'wide',b'moov'):return None
        if total and offset+end>total:return None
        if kind==b'moov' and end<=len(buf):return dimensions(buf[start:end])
        if end+8<=len(buf):pos=end;continue
        if offset or not ranges:return None
        jump=pos if kind==b'moov' else end
        if not jump or not total or jump+8>total:return None
        buf,_,size2=_fetch(request,jump,min(LIMIT,total-jump),ctx)
        if size2!=total:return None
        pos=0;offset=jump
    return None

def fill_missing(info,ydl,ctx,*,inspect,cap,direct):
    if not (inspect or cap) or info.get('is_live') or info.get('has_drm'):return
    if str(info.get('extractor_key','')).lower() not in ('generic','publicpage',''):return
    from yt_dlp.networking.common import Request
    from public_routes import safe_target
    source=info.get('webpage_url') or info.get('original_url') or ''
    tries=0
    for fmt in (info.get('formats') or [info]):
        if tries>=4:break
        url=fmt.get('url','')
        if fmt.get('height') or fmt.get('has_drm') or fmt.get('vcodec')=='none' or fmt.get('fragments') or fmt.get('manifest_url'):continue
        if urlsplit(url).scheme not in ('https','http'):continue
        if not (urlsplit(url).path.lower().endswith(('.mp4','.m4v','.mov')) or fmt.get('ext')=='mp4'):continue
        if not direct and not safe_target(source,url):continue
        tries+=1
        def request(start,end):
            headers={**(info.get('http_headers')or {}),**(fmt.get('http_headers')or {})}
            headers.update({'Range':f'bytes={start}-{end}','Accept-Encoding':'identity'})
            response=ydl.urlopen(Request(url,headers=headers))
            if not direct and not safe_target(source,response.url):
                response.close();problem('invalid_media_url','无法确认媒体地址，已停止读取。')
            return response
        try:
            size=read_size(request,ctx)
        except (Cancelled,AppError):raise
        except Exception as exc:
            ctx.check_cancel()
            if getattr(exc,'status',None)in (401,403,429,451):raise
            ctx.diagnostics.append('未能读取媒体尺寸，仍按原有上限筛选。')
            continue
        if size:
            fmt.update(width=size[0],height=size[1])
            info['_local_measured']=True
            ctx.diagnostics.append(f'从 MP4 容器确认尺寸 {size[0]} × {size[1]}。')

def list_heights(info,vertical=False):
    result=set()
    for fmt in info.get('formats')or[info]:
        if fmt.get('vcodec')=='none'or fmt.get('has_drm')or fmt.get('ext')in ('mhtml','jpg','png','webp'):continue
        try:
            h=int(fmt.get('height') or 0);w=int(fmt.get('width') or 0)
        except (ValueError,TypeError):continue
        if h>0:result.add(min(w,h) if vertical and w>0 else h)
    return sorted(result,reverse=True)

def real_size(media,limit=None,vertical=False):
    streams=[s for s in media.get('streams',[])if s.get('codec_type')=='video' and not (s.get('disposition')or{}).get('attached_pic')]
    sizes=[(int(s.get('width')or 0),int(s.get('height')or 0)) for s in streams]
    if not sizes or any(w<1 or h<1 for w,h in sizes):
        problem('unknown_resolution','无法确认有效视频轨道和画面尺寸，未保存为视频。')
    width,height=max(sizes,key=lambda x:x[0]*x[1])
    actual=max(min(w,h) if vertical else h for w,h in sizes)
    if limit and actual>int(limit):
        problem('quality_exceeded',f'视频实际为 {actual}p，超过所选的 {limit}p 上限。请选择更高的档位或“最佳可用清晰度”。')
    return width,height
