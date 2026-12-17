"""校验下载文件；只整理已确认的 H.264 末尾独立 SEI 包，不删画面或音频。"""
from pathlib import Path
import hashlib,json,uuid
from fractions import Fraction
from common import AppError,ffmpeg_args,probe,duration_of


def _strict_decode(path, ctx):
    """总时长不限；只有连续五分钟没有有效解码进展时才停止。"""
    seconds = duration_of(probe(path, ctx))
    return ctx.run(ffmpeg_args(['-v','error','-xerror','-i',str(path),'-map','0:v:0','-map','0:a?','-f','null','-']),
                   duration=seconds, timeout=0, idle_timeout=300)


def _verification_error(error, message):
    if getattr(error, 'code', None) in ('process_stalled', 'process_timeout'):
        failure = AppError('文件已保存，但完整性检查长时间没有进展，尚未确认校验通过。请稍后重试；这不代表已确认文件损坏。', error.detail)
        failure.code = 'media_validation_stalled'
    else:
        failure = AppError(message, error.detail)
        failure.code = 'media_integrity_error'
    return failure

def nal_types(data,length_size):
    if length_size not in (1,2,3,4):return None
    offset=0;types=[]
    while offset<len(data):
        if offset+length_size>len(data):return None
        size=int.from_bytes(data[offset:offset+length_size],'big');offset+=length_size
        if not size or offset+size>len(data):return None
        types.append(data[offset]&31);offset+=size
    return types or None

def _scan(path,ctx):
    import av
    final_picture_pts = None
    hashes={};counts={};times={};tail=[];video_index=None;extra=None
    with av.open(str(path)) as media:
        if len(media.streams.video)!=1:return None
        stream=media.streams.video[0]
        if stream.codec_context.name!='h264':return None
        extra=stream.codec_context.extradata
        if not extra or len(extra)<5 or extra[0]!=1:return None
        video_index=stream.index;length_size=(extra[4]&3)+1
        for packet in media.demux():
            ctx.check_cancel()
            if not packet.size:continue
            index=packet.stream.index;raw=bytes(packet)
            hashes.setdefault(index,hashlib.sha256()).update(raw);counts[index]=counts.get(index,0)+1
            types=nal_types(raw,length_size) if index==video_index else None
            if index!=video_index or types!=[6]:
                stamp=[str(t*packet.time_base) if t is not None else None for t in (packet.pts,packet.dts)]
                times.setdefault(index,hashlib.sha256()).update(json.dumps(stamp).encode('ascii'))
            if index==video_index:
                if types and any(t in (1,2,3,4,5) for t in types) and packet.pts is not None:
                    if final_picture_pts is None or packet.pts > final_picture_pts:
                        final_picture_pts = packet.pts
                tail.append({'number':counts[index],'pts':packet.pts,'dts':packet.dts,'duration':packet.duration,
                             'time_base':str(packet.time_base),'types':types,
                             'raw':raw if len(raw)<8*1024*1024 else None})
                tail=tail[-2:]
    return {'hashes':{str(k):v.hexdigest() for k,v in hashes.items()},'timestamps':{str(k):v.hexdigest() for k,v in times.items()},'counts':{str(k):v for k,v in counts.items()},
            'video_index':video_index,'tail':tail,'extradata':extra,'final_picture_pts':final_picture_pts}

def repair_terminal_sei(path,ctx,*,public_hls=False):
    """保留完整码流。优酷公开 HLS 的末尾还可能存在 B 帧重排与一个时钟刻度的舍入。"""
    import av
    path=Path(path)
    if path.suffix.lower()!='.mp4':return None
    before=_scan(path,ctx)
    if not before or len(before['tail'])!=2:return None
    previous,last=before['tail']
    if (last['types']!=[6] or not previous['types'] or not any(t in (1,2,3,4,5) for t in previous['types'])
        or previous['pts'] is None or last['pts'] is None or previous['raw'] is None or last['raw'] is None):return None
    if previous['pts'] != last['pts']:
        # 仅限 90 kHz 时钟。按解码顺序尾部是 B 帧时，展示顺序的最后一帧可能更早入队。
        if (not public_hls or last['time_base'] != '1/90000' or previous['dts'] is None
                or last['dts'] != previous['dts'] + previous['duration']
                or abs(last['pts'] - before['final_picture_pts']) > 1):
            return None
    temporary=path.with_name('.校验-'+uuid.uuid4().hex+'.mp4');video_index=before['video_index'];seen=0
    ctx.progress(0,'正在整理视频末尾封装，保留全部画面、声音和附加数据')
    try:
        with av.open(str(path)) as source,av.open(str(temporary),'w') as dest:
            dest.metadata.update(source.metadata)
            mapping={s.index:dest.add_stream_from_template(s) for s in source.streams}
            for stream in source.streams:mapping[stream.index].metadata.update(stream.metadata)
            for packet in source.demux():
                ctx.check_cancel()
                if not packet.size:continue
                index=packet.stream.index
                if index==video_index:
                    seen+=1
                    if seen==last['number']:continue
                    if seen==previous['number']:
                        joined=av.Packet(previous['raw']+last['raw'])
                        joined.pts=packet.pts;joined.dts=packet.dts;joined.duration=packet.duration;joined.time_base=packet.time_base
                        joined.is_keyframe=packet.is_keyframe
                        for side in packet.iter_sidedata():joined.set_sidedata(side)
                        packet=joined
                packet.stream=mapping[index];dest.mux(packet)
        after=_scan(temporary,ctx)
        expected=dict(before['counts']);expected[str(video_index)]-=1
        if not after or before['hashes']!=after['hashes'] or before['timestamps']!=after['timestamps'] or expected!=after['counts'] or before['extradata']!=after['extradata']:
            raise AppError('视频封装整理后的压缩数据不一致，已停止处理并保留原文件')
        if after['tail'][-1]['pts']*Fraction(after['tail'][-1]['time_base'])!=previous['pts']*Fraction(previous['time_base']):
            raise AppError('视频封装整理后的结束时间不一致，已保留原文件')
        # 严格解码，不使用忽略错误或丢弃损坏帧的选项。
        ctx.progress(0,'正在校验下载视频（本地处理）')
        _strict_decode(temporary, ctx)
        ctx.check_cancel();temporary.replace(path)
        record={'operation':'将末尾独立 SEI 并入码流末包，保留全部压缩数据和音画时间戳',
                'last_picture_pts':before['final_picture_pts'],'sei_pts':last['pts'],'time_base':last['time_base'],
                'compressed_stream_sha256_before':before['hashes'],'compressed_stream_sha256_after':after['hashes'],
                'media_timestamps_sha256_before':before['timestamps'],'media_timestamps_sha256_after':after['timestamps'],
                'packet_counts_before':before['counts'],'packet_counts_after':after['counts'],
                'joined_sei_bytes':len(last['raw']),'full_decode_passed':True}
        ctx.diagnostics.append('末尾封装整理：'+json.dumps(record,ensure_ascii=False))
        return record
    finally:temporary.unlink(missing_ok=True)

def verify_youku_file(path,ctx,*,public_hls=False):
    try:
        repaired=repair_terminal_sei(path,ctx,public_hls=public_hls)
        if repaired:return repaired
        ctx.progress(0,'正在校验下载视频（本地处理）')
        _strict_decode(path, ctx)
    except AppError as error:
        from common import Cancelled
        if isinstance(error,Cancelled):raise
        raise _verification_error(error, '下载文件未通过完整性检查，未计为成功。请稍后重试或更换来源。') from error
    return {'full_decode_passed':True,'operation':'未发现需要整理的末尾包，原文件保持不变'}

def video_track_seconds(path, streams, ctx):
    """轨道头缺少时长时，按该轨道实际视频包的显示时间计算，不借用音轨或容器片长。"""
    import av
    import math
    tracks = [stream for stream in streams if stream.get('codec_type') == 'video']
    durations = {}
    for stream in tracks:
        try:
            value = float(stream.get('duration'))
        except (ValueError, TypeError):
            continue
        if math.isfinite(value) and value > 0:
            durations[stream['index']] = value
    missing = {s['index'] for s in tracks} - durations.keys()
    if missing:
        ctx.check_cancel()
        try:
            with av.open(str(path), options={'protocol_whitelist':'file,pipe,crypto,data'}) as container:
                selected = [s for s in container.streams.video if s.index in missing]
                if not selected:
                    raise ValueError('没有找到目标视频轨道')
                bounds = {}
                for packet in container.demux(*selected):
                    ctx.check_cancel()
                    if packet.pts is None or not packet.size or not packet.time_base:
                        continue
                    start = packet.pts * packet.time_base
                    end = start + max(packet.duration or 0, 0) * packet.time_base
                    idx = packet.stream.index
                    low, high = bounds.get(idx, (start, end))
                    bounds[idx] = min(low, start), max(high, end)
                durations.update({i:float(high-low) for i,(low,high) in bounds.items() if high > low})
        except (av.error.FFmpegError, OSError, ValueError) as exc:
            raise AppError('无法从文件读取视频轨道的实际片长。', type(exc).__name__) from exc
    return [durations.get(s['index']) for s in tracks]


def verify_declared_duration(info, actual_seconds, video_durations=None):
    """对已明确核实单位的适配器做双向时长检查，发现错片而非仅检查截短。"""
    if info.get('_local_duration_validation') != 'strict_bidirectional':return None
    import math
    try:
        expected=float(info['_local_expected_duration']);tolerance=float(info['_local_duration_tolerance_seconds']);actual=float(actual_seconds)
    except (KeyError,TypeError,ValueError) as exc:
        raise AppError('来源视频时长信息无效，无法确认下载内容是否完整。') from exc
    if not all(math.isfinite(n) for n in (expected,tolerance,actual)) or expected<=0 or actual<=0 or not 0<=tolerance<=5:
        raise AppError('来源视频时长信息无效，无法确认下载内容是否完整。')
    tracks=[]
    if video_durations is not None:
        try:tracks=[float(value) for value in video_durations]
        except (TypeError,ValueError) as exc:raise AppError('视频轨道缺少有效时长，无法确认画面是否完整。') from exc
        if not tracks or not all(math.isfinite(value) and value>0 for value in tracks):raise AppError('视频轨道缺少有效时长，无法确认画面是否完整。')
    record={'expected_seconds':expected,'actual_seconds':actual,'video_track_seconds':tracks,'tolerance_seconds':tolerance,'difference_seconds':abs(actual-expected),'passed':abs(actual-expected)<=tolerance and all(abs(value-expected)<=tolerance for value in tracks)}
    if not record['passed']:
        failure=AppError('下载文件与来源声明的时长不一致，无法确认是完整的目标作品，未计为成功。',f'来源：{expected:.3f} 秒；文件：{actual:.3f} 秒；视频轨道：{tracks} 秒；允许差异：{tolerance:.3f} 秒。文件保留供排查。')
        failure.code='media_duration_mismatch';raise failure
    return record

def verify_downloaded_video(path,ctx):
    """普通视频完成前严格解码；不改文件、不隐藏坏帧，不把 ffprobe 成功当作完整。"""
    from common import Cancelled
    ctx.progress(0,'正在检查下载文件的可播放性（本地处理，可取消）')
    try:
        _strict_decode(path, ctx)
    except Cancelled:raise
    except AppError as error:
        raise _verification_error(error, '文件已保存，但未通过完整解码检查，未计为成功。请查看任务详情。') from error
    return {'full_decode_passed':True,'operation':'严格解码检查通过，原文件保持不变'}
