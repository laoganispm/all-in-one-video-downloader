"""将公开未加密的 xHE-AAC 转为便携播放器可解码的 AAC。"""
from pathlib import Path
import json,os,struct,tempfile,wave
from common import AppError,probe,tool_path,ffmpeg_args,duration_of


def require_clear_mp4(path):
    size=Path(path).stat().st_size;found=False
    with Path(path).open('rb') as stream:
        while stream.tell()+8<=size:
            start=stream.tell();length,kind=struct.unpack('>I4s',stream.read(8));header=8
            if length==1:
                extra=stream.read(8)
                if len(extra)!=8:break
                length=struct.unpack('>Q',extra)[0];header=16
            elif length==0:length=size-start
            if length<header or start+length>size:break
            if kind==b'pssh':raise AppError('音轨包含 DRM 保护信息，不能按普通音频处理。')
            if kind==b'moov':
                if length>32*1024*1024:raise AppError('音频容器索引过大，未执行兼容转换。')
                data=stream.read(length-header)
                if any(marker in data for marker in (b'encv',b'enca',b'pssh',b'tenc')):raise AppError('媒体含加密轨道或 DRM 信息，不执行音频兼容转换。')
                found=True
            stream.seek(start+length)
    if found:return
    raise AppError('无法确认普通 MP4 轨道信息，未执行音频兼容转换。')


def make_compatible(path,ctx):
    path=Path(path);info=probe(path,ctx);audio=[s for s in info.get('streams',[]) if s.get('codec_type')=='audio']
    if not any(s.get('profile')=='xHE-AAC' for s in audio):return None
    if len(audio)!=1:raise AppError('当前 xHE-AAC 兼容处理仅支持单条音轨。')
    require_clear_mp4(path);decoder=tool_path('xaacdec')
    stream=json.loads(ctx.run([tool_path('ffprobe'),'-v','error','-protocol_whitelist','file,pipe,data','-select_streams','a:0','-show_streams','-show_data','-of','json',str(path)],timeout=40,stdout_only=True))['streams'][0]
    packets=json.loads(ctx.run([tool_path('ffprobe'),'-v','error','-protocol_whitelist','file,pipe,data','-select_streams','a:0','-show_packets','-show_entries','packet=pos,size,duration','-of','json',str(path)],timeout=60,stdout_only=True))['packets']
    config=bytes.fromhex(''.join(line.split(':',1)[1].strip().split('  ')[0].replace(' ','') for line in stream.get('extradata','').splitlines() if ':' in line))
    if not config or len(config)>65536 or not packets:raise AppError('xHE-AAC 轨道缺少配置或完整音频帧，未执行转换。')
    duration=duration_of(info);rate=int(stream['sample_rate']);ctx.progress(95,'正在兼容处理公开音轨')
    with tempfile.TemporaryDirectory(prefix='xuanji-xaac-') as temporary:
        temp=Path(temporary)
        with (temp/'audio.raw').open('wb') as output,path.open('rb') as source:
            output.write(config)
            for packet in packets:
                ctx.check_cancel();position=int(packet['pos']);size=int(packet['size'])
                if position<0 or not 0<size<=16*1024*1024:raise AppError('音轨帧索引无效，已停止转换。')
                source.seek(position);data=source.read(size)
                if len(data)!=size:raise AppError('音轨数据不完整，已停止转换。')
                output.write(data)
        meta=[f'-dec_info_init:{len(config)}','-g_track_count:1',f'-movie_time_scale:{rate}',f'-media_time_scale:{rate}',
              f'-ia_mp4_stsz_entries:{len(packets)}',f'-playTimeInSamples:{round(duration*rate)}','-startOffsetInSamples:0','-useEditlist:0']
        meta += [f"-ia_mp4_stsz_size:{p['size']}" for p in packets]
        (temp/'audio.txt').write_text('\n'.join(meta)+'\n','ascii')
        # 使用相对ASCII文件名，兼容辅助工具的窄字符入口；用户中文路径由Python处理。
        ctx.run([decoder,'-ifile:audio.raw','-imeta:audio.txt','-ofile:audio.wav','-mp4:1','-pcmsz:16'],timeout=max(120,min(duration*2,1800)),cwd=str(temp))
        with wave.open(str(temp/'audio.wav'),'rb') as wav:
            actual=wav.getnframes()/wav.getframerate();channels=wav.getnchannels()
        if channels!=int(stream['channels']) or abs(actual-duration)>max(1,duration*.005):raise AppError('音轨兼容转换的时长或声道数不符，未替换原文件。')
        converted=temp/'converted.mp4'
        ctx.run(ffmpeg_args(['-i',str(path),'-i',str(temp/'audio.wav'),'-map','0:v:0?','-map','1:a:0','-c:v','copy','-c:a','aac','-b:a','192k','-movflags','+faststart',str(converted)]),duration=duration,timeout=max(120,min(duration*2,1800)))
        ctx.run([tool_path('ffmpeg'),'-hide_banner','-nostdin','-v','error','-xerror','-err_detect','explode','-protocol_whitelist','file,pipe,data','-i',str(converted),'-map','0','-f','null','-'],timeout=max(120,min(duration*2,1800)))
        # 临时目录可能位于其他磁盘；先复制到同目录再作原子替换。
        import shutil
        replacement=path.with_name(path.name+'.audio-compatible')
        try:shutil.copyfile(converted,replacement);os.replace(replacement,path)
        finally:replacement.unlink(missing_ok=True)
    ctx.diagnostics.append('公开 xHE-AAC 音轨已由 libxaac 本地解码并转为 AAC，视频未重新编码；完整解码通过。')
    return {'from':'xHE-AAC','to':'AAC','full_decode_passed':True,'duration':actual}
