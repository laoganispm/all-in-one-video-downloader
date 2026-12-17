"""本地媒体处理：新实现，仅调用随包 FFmpeg 与 Pillow。"""
from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from datetime import datetime
from pathlib import Path

from common import AppError, TaskContext, duration_of, ffmpeg_args as _base_ffmpeg_args, output_path, probe

IMAGE_FORMATS = {'png': 'PNG', 'jpeg': 'JPEG', 'webp': 'WEBP'}
VIDEO_FORMATS = {'mp4', 'mkv', 'webm'}
AUDIO_FORMATS = {'mp3', 'wav', 'flac', 'm4a'}


def ffmpeg_args(args: list[str]) -> list[str]:
    """媒体任务仅允许本地文件和管道，拒绝播放列表内嵌远程 URL。"""
    local_args = []
    for arg in args:
        if arg == '-i':
            local_args += ['-protocol_whitelist', 'file,pipe']
        local_args.append(arg)
    return _base_ffmpeg_args(local_args)


def _number(params: dict, key: str, default: float, low: float, high: float) -> float:
    try:
        value = float(params.get(key, default))
    except (TypeError, ValueError) as exc:
        raise AppError('参数必须是有效数字', key) from exc
    if not math.isfinite(value) or not low <= value <= high:
        raise AppError('参数超出允许范围', f'{key}: {low} 至 {high}')
    return value


def _file(value) -> Path:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise AppError('请选择输入文件')
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise AppError('找不到输入文件', str(path))
    return path


def _files(params: dict) -> list[Path]:
    values = params.get('files', [])
    if not isinstance(values, list) or not values:
        raise AppError('请至少选择一个输入文件')
    files = [_file(value) for value in values]
    if len(set(files)) != len(files):
        raise AppError('输入文件列表包含重复文件')
    return files


def _streams(info: dict, kind: str) -> list[dict]:
    return [stream for stream in info.get('streams', [])
            if stream.get('codec_type') == kind
            and not (kind == 'video' and stream.get('disposition', {}).get('attached_pic'))]


def _video_codec(fmt: str) -> list[str]:
    if fmt == 'webm':
        return ['-c:v', 'libvpx-vp9', '-crf', '32', '-b:v', '0', '-deadline', 'good', '-cpu-used', '4',
                '-pix_fmt', 'yuv420p', '-c:a', 'libopus', '-b:a', '160k']
    return ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21', '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', '-b:a', '192k']


def _audio_codec(fmt: str) -> list[str]:
    return {
        'mp3': ['-c:a', 'libmp3lame', '-q:a', '2'],
        'wav': ['-c:a', 'pcm_s16le'],
        'flac': ['-c:a', 'flac'],
        'm4a': ['-c:a', 'aac', '-b:a', '192k'],
    }[fmt]


def _image_convert(source: Path, destination: Path, fmt: str, ctx: TaskContext):
    from PIL import Image, ImageOps, UnidentifiedImageError
    ctx.check_cancel()
    try:
        with Image.open(source) as opened:
            if getattr(opened, 'n_frames', 1) > 1:
                raise AppError('当前图片转换仅支持静态图片，请先选择单帧图片', str(source))
            picture = ImageOps.exif_transpose(opened)
            if fmt == 'jpeg':
                rgba = picture.convert('RGBA')
                background = Image.new('RGB', rgba.size, 'white')
                background.paste(rgba, mask=rgba.getchannel('A'))
                picture = background
            elif picture.mode not in ('RGB', 'RGBA', 'L', 'LA'):
                picture = picture.convert('RGBA')
            kwargs = {'quality': 94} if fmt in ('jpeg', 'webp') else {}
            picture.save(destination, format=IMAGE_FORMATS[fmt], **kwargs)
        ctx.check_cancel()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        if isinstance(exc,OSError) and not isinstance(exc,UnidentifiedImageError):
            from common import filesystem_error
            raise filesystem_error(exc,'无法转换图片，请检查图片格式及输出位置') from exc
        raise AppError('无法转换图片，请检查图片格式及输出位置', str(exc)) from exc


def _convert(params: dict, ctx: TaskContext, created: list[Path]) -> dict:
    files = _files(params)
    fmt = str(params.get('format', '')).lower()
    if fmt == 'jpg':
        fmt = 'jpeg'
    if fmt not in set(IMAGE_FORMATS) | VIDEO_FORMATS | AUDIO_FORMATS:
        raise AppError('不支持的输出格式', fmt)
    for index, source in enumerate(files):
        ctx.check_cancel()
        ctx.progress(index / len(files) * 100, f'正在转换：{source.name}')
        suffix = '.jpg' if fmt == 'jpeg' else '.' + fmt
        destination = output_path(ctx.output_dir, source.stem + '_转换', suffix)
        created.append(destination)
        if fmt in IMAGE_FORMATS:
            _image_convert(source, destination, fmt, ctx)
            continue
        info = probe(source, ctx)
        args = ['-i', str(source)]
        if fmt in VIDEO_FORMATS:
            video = _streams(info, 'video')
            if not video:
                raise AppError('该文件没有可转换的视频画面', str(source))
            args += ['-map', f'0:{video[0]["index"]}', '-map', '0:a:0?', '-sn', '-dn',
                     '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2'] + _video_codec(fmt)
            if fmt == 'mp4':
                args += ['-movflags', '+faststart']
        else:
            if not _streams(info, 'audio'):
                raise AppError('该文件没有音轨，无法导出音频', str(source))
            args += ['-map', '0:a:0', '-vn'] + _audio_codec(fmt)
        ctx.run(ffmpeg_args(args + [str(destination)]), duration=duration_of(info))
    return {'outputs': [str(p) for p in created], 'summary': f'已转换 {len(created)} 个文件',
            'metadata': {'输出格式': fmt, '说明': '视频转换保留主画面和第一条音轨；不保留原字幕。'}}


def _retained_intervals(source: Path, start: float, span: float,
                        silence_seconds: float, ctx: TaskContext) -> list[tuple[float, float]]:
    ctx.progress(0, '正在检测静音区间')
    log = ctx.run(ffmpeg_args(['-ss', str(start), '-t', str(span), '-i', str(source),
                              '-map', '0:a:0', '-vn', '-af',
                              f'asetpts=PTS-STARTPTS,silencedetect=noise=-35dB:d={silence_seconds}',
                              '-f', 'null', '-']), duration=span)
    silence = []
    silence_start = None
    for line in log.splitlines():
        match = re.search(r'silence_start:\s*(-?[\d.]+)', line)
        if match:
            silence_start = max(0.0, float(match.group(1)))
        match = re.search(r'silence_end:\s*(-?[\d.]+)', line)
        if match:
            silence_end = min(span, float(match.group(1)))
            silence.append((silence_start if silence_start is not None else 0.0, silence_end))
            silence_start = None
    if silence_start is not None:
        silence.append((silence_start, span))
    intervals, cursor = [], 0.0
    for begin, end in silence:
        if begin > cursor + 0.025:
            intervals.append((cursor, begin))
        cursor = max(cursor, end)
    if span > cursor + 0.025:
        intervals.append((cursor, span))
    if not intervals:
        raise AppError('检测到整个片段均为静音，没有可保留的内容')
    if len(intervals) > 250:
        raise AppError('静音片段过多，请增大最短静音时长或分段处理')
    return intervals


def _tempo(speed: float) -> str:
    factors = []
    while speed < .5:
        factors.append(.5)
        speed /= .5
    while speed > 2:
        factors.append(2)
        speed /= 2
    factors.append(speed)
    return ','.join(f'atempo={factor:.8g}' for factor in factors)


def _filter_filename(path: Path) -> str:
    # Filtergraph escaping is separate from subprocess argument quoting.
    return "'" + path.as_posix().replace('\\', '\\\\').replace(':', '\\:').replace("'", "'\\\\\\''") + "'"


def _append_segments(main: Path, source_name: str, intro: Path | None, outro: Path | None,
                     mute: bool, ctx: TaskContext, created: list[Path]) -> Path:
    from fractions import Fraction
    segments = ([intro] if intro else []) + [main] + ([outro] if outro else [])
    infos = [probe(path, ctx) for path in segments]
    main_info = infos[1 if intro else 0]
    main_video = _streams(main_info, 'video')[0]
    width, height = main_video['width'], main_video['height']
    try:
        rate = min(60, max(1, float(Fraction(main_video.get('avg_frame_rate', '25')))))
    except (ValueError, ZeroDivisionError):
        rate = 25
    audio_needed = not mute and any(_streams(info, 'audio') for info in infos)
    graph, args = [], []
    total = 0.0
    for index, (source, info) in enumerate(zip(segments, infos)):
        video = _streams(info, 'video')
        duration = duration_of(info)
        if not video or duration <= 0:
            raise AppError('片头和片尾必须是有有效时长的视频文件', str(source))
        total += duration
        args += ['-i', str(source)]
        graph.append(f'[{index}:{video[0]["index"]}]scale={width}:{height}:force_original_aspect_ratio=decrease,'
                     f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={rate:.8g},'
                     f'trim=duration={duration},setpts=PTS-STARTPTS[v{index}]')
        if audio_needed:
            if _streams(info, 'audio'):
                graph.append(f'[{index}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,'
                             f'apad,atrim=duration={duration},asetpts=PTS-STARTPTS[a{index}]')
            else:
                graph.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={duration},'
                             f'asetpts=PTS-STARTPTS[a{index}]')
    joined = ''.join(f'[v{i}]' + (f'[a{i}]' if audio_needed else '') for i in range(len(segments)))
    graph.append(joined + f'concat=n={len(segments)}:v=1:a={int(audio_needed)}[vout]' +
                 ('[aout]' if audio_needed else ''))
    destination = output_path(ctx.output_dir, source_name + '_编辑', '.mp4')
    created.append(destination)
    args += ['-filter_complex', ';'.join(graph), '-map', '[vout]']
    if audio_needed:
        args += ['-map', '[aout]']
    else:
        args += ['-an']
    args += _video_codec('mp4') + ['-movflags', '+faststart', '-t', str(total), str(destination)]
    ctx.progress(0, '正在拼接片头和片尾')
    ctx.run(ffmpeg_args(args), duration=total)
    main.unlink()
    created.remove(main)
    return destination


def _edit(params: dict, ctx: TaskContext, created: list[Path]) -> dict:
    files = _files(params)
    intro = _file(params['intro']) if params.get('intro') else None
    outro = _file(params['outro']) if params.get('outro') else None
    lut = _file(params['lut_path']) if params.get('lut_path') else None
    if lut and lut.suffix.lower() != '.cube':
        raise AppError('本地颜色滤镜目前仅支持 .cube 文件')
    start = _number(params, 'trim_start', 0, 0, 864000)
    end = _number(params, 'trim_end', 0, 0, 864000)
    speed = _number(params, 'speed', 1, .25, 4)
    brightness = _number(params, 'brightness', 0, -1, 1)
    width = _number(params, 'width', 0, 0, 8192)
    height = _number(params, 'height', 0, 0, 8192)
    if any(value != int(value) or value % 2 for value in (width, height)):
        raise AppError('输出宽度和高度必须为偶数；填 0 表示自动计算')
    width, height = int(width), int(height)
    mute = bool(params.get('mute', False))
    mirror = bool(params.get('mirror', False))
    remove_silence = bool(params.get('remove_silence', False))
    silence_seconds = _number(params, 'silence_seconds', 1, .1, 60)
    opacity = _number(params, 'watermark_opacity', .7, 0, 1)
    watermark = _file(params['watermark']) if params.get('watermark') else None
    details = []
    for source in files:
        ctx.check_cancel()
        info = probe(source, ctx)
        video, audio = _streams(info, 'video'), _streams(info, 'audio')
        if not video and not audio:
            raise AppError('输入文件不包含可处理的音视频', str(source))
        if not video and (mute or mirror or width or height or brightness or watermark or lut or intro or outro):
            raise AppError('所选画面操作需要视频文件；纯音频不支持静音输出或画面编辑', str(source))
        total = duration_of(info)
        span = total - start - end
        if span <= .05:
            raise AppError('修剪后没有足够的内容，请减小开头或结尾修剪时长', str(source))
        if remove_silence and not audio:
            raise AppError('去静音需要输入文件包含音轨', str(source))
        intervals = (_retained_intervals(source, start, span, silence_seconds, ctx)
                     if remove_silence else [(0.0, span)])
        retained = sum(b - a for a, b in intervals)
        args = ['-ss', str(start), '-t', str(span), '-i', str(source)]
        if watermark:
            args += ['-loop', '1', '-i', str(watermark)]
        graph = []
        has_video, has_audio = bool(video), bool(audio) and not mute
        streams = [('v', f'0:{video[0]["index"]}')] if has_video else []
        if has_audio:
            streams.append(('a', '0:a:0'))
        count = len(intervals)
        for kind, source_stream in streams:
            reset = 'setpts' if kind == 'v' else 'asetpts'
            split = 'split' if kind == 'v' else 'asplit'
            trim = 'trim' if kind == 'v' else 'atrim'
            if count > 1:
                graph.append(f'[{source_stream}]{reset}=PTS-STARTPTS,{split}={count}' +
                             ''.join(f'[{kind}s{i}]' for i in range(count)))
            for index, (begin, finish) in enumerate(intervals):
                label = f'{kind}s{index}' if count > 1 else source_stream
                initial_reset = '' if count > 1 else f'{reset}=PTS-STARTPTS,'
                graph.append(f'[{label}]{initial_reset}{trim}=start={begin}:end={finish},'
                             f'{reset}=PTS-STARTPTS[{kind}{index}]')
        if count > 1:
            inputs = ''.join(''.join(f'[{kind}{index}]' for kind, _ in streams)
                             for index in range(count))
            graph.append(inputs + f'concat=n={count}:v={int(has_video)}:a={int(has_audio)}' +
                         ''.join(f'[{kind}join]' for kind, _ in streams))
        vlabel = 'vjoin' if count > 1 else 'v0'
        alabel = 'ajoin' if count > 1 else 'a0'
        if has_video:
            vf = [f'setpts=PTS/{speed:.8g}']
            if mirror:
                vf.append('hflip')
            if width or height:
                vf.append(f'scale={width or -2}:{height or -2}')
            else:
                vf.append('scale=trunc(iw/2)*2:trunc(ih/2)*2')
            if brightness:
                vf.append(f'eq=brightness={brightness}')
            if lut:
                vf.append(f'lut3d=file={_filter_filename(lut)}')
            graph.append(f'[{vlabel}]' + ','.join(vf) + '[vedit]')
            vlabel = 'vedit'
            if watermark:
                display_width = width or (int(video[0].get('width', 640)) * height //
                                          int(video[0].get('height', 360)) if height else
                                          int(video[0].get('width', 640)))
                watermark_width = max(16, display_width // 4)
                graph.append(f'[1:v:0]scale={watermark_width}:-1,format=rgba,'
                             f'colorchannelmixer=aa={opacity}[mark]')
                graph.append(r'[vedit][mark]overlay=x=max(0\,main_w-overlay_w-10):'
                             r'y=max(0\,main_h-overlay_h-10):shortest=1[vout]')
                vlabel = 'vout'
        if has_audio:
            graph.append(f'[{alabel}]' + _tempo(speed) + '[aout]')
            alabel = 'aout'
        destination = output_path(ctx.output_dir, source.stem + ('_主体编辑' if intro or outro else '_编辑'),
                                  '.mp4' if has_video else '.m4a')
        created.append(destination)
        args += ['-filter_complex', ';'.join(graph)]
        if has_video:
            args += ['-map', f'[{vlabel}]'] + _video_codec('mp4') + ['-movflags', '+faststart']
        else:
            args += _audio_codec('m4a')
        if has_audio:
            args += ['-map', f'[{alabel}]']
        else:
            args += ['-an']
        args += ['-sn', '-map_metadata', '-1', '-t', str(retained / speed), str(destination)]
        ctx.progress(0, f'正在编辑：{source.name}')
        ctx.run(ffmpeg_args(args), duration=retained / speed)
        if intro or outro:
            destination = _append_segments(destination, source.stem, intro, outro, mute, ctx, created)
        details.append({'输入': str(source), '原时长秒': total, '修剪后时长秒': span,
                        '保留区间秒': intervals, '主体预计输出时长秒': retained / speed,
                        '静音判定': '-35 dB，按第一条音轨检测' if remove_silence else '未启用',
                        '片头': str(intro) if intro else None, '片尾': str(outro) if outro else None,
                        '本地颜色滤镜': str(lut) if lut else None})
    return {'outputs': [str(p) for p in created], 'summary': f'已编辑 {len(created)} 个文件',
            'metadata': {'处理记录': details,
                         '说明': '保留主画面和第一条音轨，不保留原字幕。修剪、变速、画面处理仅作用于主体；'
                                 '片头片尾随后拼接，统一尺寸和帧率、必要时补静音，静音选项作用于最终全片。'}}


def _merge(params: dict, ctx: TaskContext, created: list[Path]) -> dict:
    video = _file(params.get('video'))
    audio_values, subtitle_values = params.get('audios', []), params.get('subtitles', [])
    if not isinstance(audio_values, list) or not isinstance(subtitle_values, list):
        raise AppError('附加音轨和字幕必须是文件列表')
    audios = [_file(value) for value in audio_values]
    subtitles = [_file(value) for value in subtitle_values]
    fmt = str(params.get('format', 'mkv')).lower()
    if fmt not in ('mkv', 'mp4'):
        raise AppError('封装格式仅支持 MKV 或 MP4')
    if not audios and not subtitles:
        raise AppError('请至少添加一条音轨或字幕')
    info = probe(video, ctx)
    streams = _streams(info, 'video')
    if not streams:
        raise AppError('主文件不包含视频画面', str(video))
    for audio in audios:
        if not _streams(probe(audio, ctx), 'audio'):
            raise AppError('附加音轨文件不包含音频', str(audio))
    for subtitle in subtitles:
        if not _streams(probe(subtitle, ctx), 'subtitle'):
            raise AppError('无法识别字幕文件', str(subtitle))
    args = ['-i', str(video)]
    for source in audios + subtitles:
        args += ['-i', str(source)]
    args += ['-map', f'0:{streams[0]["index"]}']
    if params.get('keep_audio', True):
        args += ['-map', '0:a?']
    for index in range(len(audios)):
        args += ['-map', f'{index + 1}:a:0']
    for index in range(len(subtitles)):
        args += ['-map', f'{len(audios) + index + 1}:s:0',
                 f'-metadata:s:s:{index}', f'title=字幕 {index + 1}']
    # MKV preserves codecs. MP4 converts audio/subtitles to container-compatible formats.
    args += ['-c:v', 'copy', '-c:a', 'copy' if fmt == 'mkv' else 'aac',
             '-c:s', 'copy' if fmt == 'mkv' else 'mov_text']
    if fmt == 'mp4':
        args += ['-movflags', '+faststart']
    destination = output_path(ctx.output_dir, video.stem + '_封装', '.' + fmt)
    created.append(destination)
    ctx.run(ffmpeg_args(args + [str(destination)]), duration=duration_of(info))
    return {'outputs': [str(destination)], 'summary': f'已封装 {len(audios)} 条附加音轨、{len(subtitles)} 条字幕',
            'metadata': {'说明': '保留主视频画面；附加轨道从时间零开始，不自动对齐；字幕可切换，不烧录到画面。'}}


def _checksum(params: dict, ctx: TaskContext, created: list[Path]) -> dict:
    files = _files(params)
    records = []
    size_total = sum(path.stat().st_size for path in files)
    processed = 0
    for path in files:
        ctx.check_cancel()
        before = path.stat()
        md5, sha256 = hashlib.md5(), hashlib.sha256()
        with path.open('rb') as handle:
            while data := handle.read(1024 * 1024):
                ctx.check_cancel()
                md5.update(data)
                sha256.update(data)
                processed += len(data)
                ctx.progress(processed / max(size_total, 1) * 100, f'正在校验：{path.name}')
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise AppError('计算期间文件发生变化，请关闭其他写入程序后重试', str(path))
        records.append({'文件': str(path), '字节数': before.st_size,
                        'MD5': md5.hexdigest(), 'SHA256': sha256.hexdigest()})
    destination = output_path(ctx.output_dir, '文件校验清单', '.json')
    created.append(destination)
    destination.write_text(json.dumps({'生成时间': datetime.now().isoformat(timespec='seconds'),
                                       '说明': '仅计算文件校验值，不修改原文件。', '文件': records},
                                      ensure_ascii=False, indent=2), encoding='utf-8')
    return {'outputs': [str(destination)], 'summary': f'已生成 {len(records)} 个文件的 MD5 与 SHA256 校验清单',
            'metadata': {'校验记录': records}}


def _hash_file(path: Path, ctx: TaskContext) -> dict:
    before = path.stat()
    md5, sha256 = hashlib.md5(), hashlib.sha256()
    processed = 0
    with path.open('rb') as handle:
        while data := handle.read(1024 * 1024):
            ctx.check_cancel()
            md5.update(data)
            sha256.update(data)
            processed += len(data)
            ctx.progress(processed / max(before.st_size, 1) * 100, f'正在校验：{path.name}')
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise AppError('计算期间文件发生变化，请关闭其他写入程序后重试', str(path))
    return {'文件': str(path), '字节数': before.st_size,
            'MD5': md5.hexdigest(), 'SHA256': sha256.hexdigest()}


def _remux_hash(params: dict, ctx: TaskContext, created: list[Path]) -> dict:
    files = _files(params)
    records = []
    for source in files:
        ctx.check_cancel()
        suffix = source.suffix.lower()
        if suffix not in ('.mp4', '.mkv'):
            raise AppError('另存封装副本仅支持 MP4 和 MKV 文件，不支持直接修改其他文件的校验值', str(source))
        info = probe(source, ctx)
        formats = set(info.get('format', {}).get('format_name', '').split(','))
        if not ({'mp4'} if suffix == '.mp4' else {'matroska'}) & formats:
            raise AppError('文件内容与扩展名不一致，无法安全另存封装副本', str(source))
        if not any(stream.get('codec_type') in ('video', 'audio') for stream in info.get('streams', [])):
            raise AppError('输入容器没有音视频轨道', str(source))
        original = _hash_file(source, ctx)
        before = source.stat()
        marker = uuid.uuid4().hex
        destination = output_path(ctx.output_dir, source.stem + '_封装副本', suffix)
        created.append(destination)
        args = ['-i', str(source), '-map', '0', '-c', 'copy', '-map_metadata', '0',
                '-map_chapters', '0', '-metadata', 'local_copy_id=' + marker]
        if suffix == '.mp4':
            args += ['-movflags', '+use_metadata_tags+faststart']
        ctx.progress(0, f'正在另存封装副本：{source.name}')
        ctx.run(ffmpeg_args(args + [str(destination)]), duration=duration_of(info))
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise AppError('处理期间原文件发生变化，请关闭其他写入程序后重试', str(source))
        copied_info = probe(destination, ctx)
        stream_signature = lambda media: [(stream.get('codec_type'), stream.get('codec_name'))
                                           for stream in media.get('streams', [])]
        if stream_signature(info) != stream_signature(copied_info):
            raise AppError('副本轨道检查不一致，已取消本次输出', str(destination))
        copied = _hash_file(destination, ctx)
        if original['MD5'] == copied['MD5'] or original['SHA256'] == copied['SHA256']:
            raise AppError('副本校验值未发生变化，已取消本次输出', str(destination))
        records.append({'原文件': original, '封装副本': copied, '本地副本标记': marker,
                        '轨道数量': len(info['streams']),
                        '处理方式': '全部轨道直接复制，不重新编码；在新容器中写入随机本地元数据。'})
    manifest = output_path(ctx.output_dir, '封装副本校验清单', '.json')
    created.append(manifest)
    manifest.write_text(json.dumps({'生成时间': datetime.now().isoformat(timespec='seconds'),
                                    '说明': '原文件保持不变。副本因容器重新封装和本地元数据而改变文件校验值；'
                                            '不向文件末尾任意追加数据，不进行音视频重编码。',
                                    '文件': records}, ensure_ascii=False, indent=2), encoding='utf-8')
    return {'outputs': [str(path) for path in created],
            'summary': f'已另存 {len(files)} 个封装副本并生成原文件与副本的校验清单，原文件保持不变',
            'metadata': {'校验记录': records,
                         '说明': '仅支持 MP4/MKV 容器；使用全部轨道直接复制，保留轨道数量和编解码器。'
                                 '容器布局和部分封装元数据可能变化，不代表视频画面或声音发生变化。'}}


def run_media(kind: str, params: dict, ctx: TaskContext) -> dict:
    """输出使用独立文件名；失败或取消时仅清理本次创建的输出。"""
    actions = {'convert': _convert, 'edit': _edit, 'merge': _merge, 'checksum': _checksum,
               'remux_hash': _remux_hash}
    if kind not in actions:
        raise AppError('不支持的媒体任务', kind)
    if not isinstance(params, dict):
        raise AppError('任务参数格式不正确')
    files = params.get('files', [])
    if kind in ('convert', 'edit', 'remux_hash') and len(files) > 1:
        # 文件是独立的提交单元；后续失败/取消不能撤销已完成的文件。
        from common import Cancelled
        outputs, items, errors = [], [], []
        def partial(cancelled=False):
            return {'outputs': outputs, 'partial': bool(errors) or cancelled,
                    'cancelled': cancelled,
                    'summary': (f'已取消；保留 {len(items)} 项已处理结果' if cancelled else
                                f'批量处理完成：{len(items)-len(errors)} 项成功，{len(errors)} 项失败'),
                    'metadata': {'items': items, 'errors': errors,
                                 'pending_files': files[len(items):] if cancelled else []}}
        for index, source in enumerate(files):
            try:
                ctx.check_cancel()
                child = TaskContext(ctx.output_dir,
                    lambda p, message, i=index: ctx.progress((i + min(p, 99)/100)/len(files)*100,
                        f'第 {i+1}/{len(files)} 项 · {Path(files[i]).name} · {message}'), ctx.cancel_event)
                result = run_media(kind, dict(params, files=[source]), child)
                outputs.extend(result.get('outputs', []))
                items.append({'title': Path(source).name, 'source': source, 'state': 'done',
                              'outputs': result.get('outputs', []), 'message': result.get('summary', '已完成')})
                ctx.diagnostics.extend(child.diagnostics[-2:])
            except Cancelled:
                raise Cancelled(partial(True))
            except AppError as exc:
                error = {'index': index+1, 'source': source, 'message': exc.message, 'detail': exc.detail}
                errors.append(error); items.append(dict(error, title=Path(source).name, state='failed'))
            ctx.progress((index+1)/len(files)*100, f'已处理 {index+1}/{len(files)} 项')
        if errors and not outputs:
            raise AppError('本批文件均未处理成功，请查看各项原因', json.dumps(errors, ensure_ascii=False))
        return partial()
    from output_transaction import OutputTransaction
    try:
        transaction = OutputTransaction(ctx)
        with transaction as staged:
            ctx.check_cancel()
            result = actions[kind](params, staged, [])
            result = transaction.commit(result, kind, params)
        ctx.progress(100, '处理完成')
        return result
    except Exception as exc:
        if isinstance(exc,OSError):
            from common import filesystem_error
            raise filesystem_error(exc) from exc
        if isinstance(exc, (ValueError, TypeError)):
            raise AppError('无法完成媒体任务，请检查文件、参数和输出位置', str(exc)) from exc
        raise
