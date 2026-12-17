"""将 Coub 的循环视频与完整音轨无损组合；所有验证完成后才替换原文件。"""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import uuid

from common import AppError, ffmpeg_args, probe, tool_path


def _number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _digest(path, ctx):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block := stream.read(1024 * 1024):
            ctx.check_cancel()
            result.update(block)
    return result.hexdigest()


def _packets(path, selector, destination, ctx):
    # 写入自有临时文件，避免 TaskContext.run 的日志行数上限截断包证据。
    ctx.run([tool_path('ffprobe'), '-v', 'error', '-protocol_whitelist', 'file,pipe,crypto,data',
             '-select_streams', selector, '-show_packets', '-show_data_hash', 'sha256',
             '-show_entries', 'packet=pts_time,dts_time,duration_time,data_hash',
             '-of', 'compact', '-o', str(destination), str(path)], timeout=180)
    packets = []
    with destination.open('r', encoding='utf-8') as stream:
        for line in stream:
            ctx.check_cancel()
            if not line.startswith('packet|'):
                continue
            fields = dict(part.split('=', 1) for part in line.rstrip().split('|')[1:] if '=' in part)
            if not fields.get('data_hash', '').startswith('SHA256:'):
                raise AppError('无法验证循环短片的数据完整性，原文件已保留', '媒体包缺少 SHA-256。')
            packets.append(fields)
            if len(packets) > 500_000:
                raise AppError('循环短片超过本地完整性检查的处理范围，原文件已保留')
    if not packets:
        raise AppError('循环短片没有可验证的媒体数据，原文件已保留')
    return packets


def _frame_count(path, ctx):
    text = ctx.run([tool_path('ffprobe'), '-v', 'error', '-protocol_whitelist', 'file,pipe,crypto,data',
                    '-select_streams', 'v:0', '-count_frames', '-show_entries', 'stream=nb_read_frames',
                    '-of', 'csv=p=0', str(path)], timeout=600, stdout_only=True)
    try:
        return int(text.strip())
    except ValueError as exc:
        raise AppError('无法核实循环短片的完整画面数量，原文件已保留', text[-2000:]) from exc


def _audio_pcm_hash(path, destination, ctx):
    ctx.run(ffmpeg_args(['-v', 'error', '-xerror', '-i', str(path), '-map', '0:a:0',
                         '-vn', '-c:a', 'pcm_s32le', '-f', 'hash', '-hash', 'sha256', str(destination)]),
            timeout=600)
    value = destination.read_text('utf-8').strip()
    if not value.startswith('SHA256='):
        raise AppError('无法核实循环短片的完整音频，原文件已保留', value[:500])
    return value.split('=', 1)[1]


def _video_timeline(packets, until=None):
    points = sorted(_number(p.get('pts_time')) for p in packets if _number(p.get('pts_time')) is not None)
    if len(points) != len(packets) or len(points) < 2:
        raise AppError('循环短片缺少可靠的画面时间信息，原文件已保留')
    if until is not None:
        points = [p for p in points if p < until]
    gaps = [b - a for a, b in zip(points, points[1:])]
    if any(gap <= 0 for gap in gaps):
        raise AppError('循环短片的画面时间信息不连续，原文件已保留')
    return max(gaps)


def _required_video_packets(packets, period, audio_duration, ctx):
    """B 帧按解码顺序储存，不能用 -t 按 DTS 截掉尚未展示的画面。"""
    pts = [_number(p.get('pts_time')) for p in packets]
    first = min(pts)
    count = len(pts)
    if math.ceil(audio_duration / period) * count > 500_000:
        raise AppError('展开后的循环短片超过本地完整性检查范围，原文件已保留')
    required = 0
    for cycle in range(math.ceil(audio_duration / period)):
        ctx.check_cancel()
        for index, point in enumerate(pts):
            if point - first + cycle * period < audio_duration - 0.000001:
                required = max(required, cycle * count + index + 1)
    if required > 500_000:
        raise AppError('展开后的循环短片超过本地完整性检查范围，原文件已保留')
    return required


def ensure_coub_loop(path, ctx, *, extractor=''):
    """仅处理 Coub 单视频/单音频文件；成功返回证据，失败不替换原文件。

    返回 applied=False 代表不需要处理。需要处理但无法证明无损时抛出
    AppError（取消仍为 Cancelled），调用者不得将该文件报告为完成。
    """
    if str(extractor).casefold() != 'coub':
        return {'applied': False, 'reason': '非 Coub 来源，不调整媒体轨道'}
    path = Path(path).resolve()
    ctx.check_cancel()
    source_info = probe(path, ctx)
    videos = [s for s in source_info['streams'] if s.get('codec_type') == 'video']
    audios = [s for s in source_info['streams'] if s.get('codec_type') == 'audio']
    if not videos or not audios:
        return {'applied': False, 'reason': '没有需要配合循环的音视频轨道'}
    video_duration = _number(videos[0].get('duration'))
    audio_duration = _number(audios[0].get('duration'))
    if not video_duration or not audio_duration or video_duration <= 0 or audio_duration <= 0:
        raise AppError('无法核实循环短片的轨道时长，原文件已保留')
    if audio_duration - video_duration <= max(0.15, video_duration * 0.01):
        return {'applied': False, 'reason': '视频已覆盖音轨，不需要展开循环'}
    if len(videos) != 1 or len(audios) != 1 or len(source_info['streams']) != 2:
        raise AppError('此循环短片包含额外轨道，暂不自动调整，原文件已保留')
    if path.suffix.lower() not in ('.mp4', '.m4v', '.mov'):
        raise AppError('此循环短片的容器暂不支持严格无损调整，原文件已保留')
    if videos[0].get('codec_name') not in ('h264', 'hevc'):
        raise AppError('此循环短片的视频编码暂不支持严格无损调整，原文件已保留')
    initial_digest = _digest(path, ctx)
    work = path.parent / ('.coub-loop-' + uuid.uuid4().hex)
    work.mkdir()
    owned = []

    def temporary(name):
        item = work / name
        owned.append(item)
        return item

    try:
        ctx.progress(99, '正在还原循环短片，保留完整音频')
        before_v = _packets(path, 'v:0', temporary('before-video.txt'), ctx)
        before_a = _packets(path, 'a:0', temporary('before-audio.txt'), ctx)
        frame_gap = _video_timeline(before_v)
        if abs(min(_number(p.get('pts_time')) for p in before_v)) > 0.002:
            raise AppError('此循环短片存在起始画面偏移，暂不自动调整，原文件已保留')
        original_frames = _frame_count(path, ctx)
        if original_frames != len(before_v):
            raise AppError('无法逐帧验证此循环短片，原文件已保留', '原文件的压缩包数与解码帧数不一致。')

        # 原容器时长由长音轨决定，直接循环它会在两轮画面之间留下空隙。
        pure_video = temporary('video-only.mp4')
        ctx.run(ffmpeg_args(['-v', 'error', '-xerror', '-i', str(path), '-map', '0:v:0',
                             '-an', '-sn', '-dn', '-c:v', 'copy', str(pure_video)]), timeout=180)
        looped_video = temporary('video-looped.mp4')
        loops = math.ceil(audio_duration / video_duration) + 1
        required_packets = _required_video_packets(before_v, video_duration, audio_duration, ctx)
        ctx.run(ffmpeg_args(['-v', 'error', '-xerror', '-stream_loop', str(loops - 1),
                             '-i', str(pure_video), '-frames:v', str(required_packets), '-map', '0:v:0',
                             '-an', '-sn', '-dn', '-c:v', 'copy', str(looped_video)]), timeout=300)
        candidate = temporary('candidate' + path.suffix.lower())
        # 前一阶段只限制视频包数量。此处不使用 -shortest/-t，不截断音轨。
        ctx.run(ffmpeg_args(['-v', 'error', '-xerror', '-i', str(looped_video), '-i', str(path),
                             '-map', '0:v:0', '-map', '1:a:0', '-map_metadata', '1', '-c', 'copy',
                             '-movflags', '+faststart', str(candidate)]), timeout=300)
        after_info = probe(candidate, ctx)
        final_v = next(s for s in after_info['streams'] if s.get('codec_type') == 'video')
        final_a = next(s for s in after_info['streams'] if s.get('codec_type') == 'audio')
        final_v_duration = _number(final_v.get('duration'))
        final_a_duration = _number(final_a.get('duration'))
        if final_v_duration is None or final_a_duration is None:
            raise AppError('无法核实循环处理后的轨道时长，原文件已保留')
        if abs(final_a_duration - audio_duration) > 0.002:
            raise AppError('循环处理后的音频时长发生变化，原文件已保留')
        # 编码依赖帧可位于音轨末尾之后；保留它们才能保持无损及完整画面。
        pts = [_number(p.get('pts_time')) for p in before_v]
        first_pts = min(pts)
        reorder_margin = max(p - first_pts - i * frame_gap for i, p in enumerate(pts))
        tail_limit = max(frame_gap * 3, reorder_margin + frame_gap * 2) + 0.01
        if not (-frame_gap - 0.002 <= final_v_duration - final_a_duration <= tail_limit):
            raise AppError('循环画面没有完整覆盖音轨，原文件已保留')
        for original, result, keys in ((videos[0], final_v, ('codec_name', 'width', 'height', 'pix_fmt')),
                                       (audios[0], final_a, ('codec_name', 'sample_rate', 'channels'))):
            if any(original.get(k) != result.get(k) for k in keys):
                raise AppError('循环处理后的媒体编码属性发生变化，原文件已保留')
        after_v = _packets(candidate, 'v:0', temporary('after-video.txt'), ctx)
        after_a = _packets(candidate, 'a:0', temporary('after-audio.txt'), ctx)
        if [p['data_hash'] for p in before_a] != [p['data_hash'] for p in after_a]:
            raise AppError('循环处理后的压缩音频数据不一致，原文件已保留')
        if any(packet['data_hash'] != before_v[i % len(before_v)]['data_hash'] for i, packet in enumerate(after_v)):
            raise AppError('循环处理后的画面顺序或压缩数据不一致，原文件已保留')
        if _video_timeline(after_v, final_a_duration) > frame_gap + 0.003:
            raise AppError('循环处理后出现画面时间间隙，原文件已保留')
        presentation_pts = [_number(p.get('pts_time')) for p in after_v]
        if abs(min(presentation_pts)) > 0.002 or max(p for p in presentation_pts if p < final_a_duration) + frame_gap < final_a_duration - 0.002:
            raise AppError('循环画面未连续覆盖完整音轨，原文件已保留')
        final_frames = _frame_count(candidate, ctx)
        if final_frames != len(after_v) or final_frames != required_packets or final_frames <= original_frames:
            raise AppError('循环处理后的完整画面数量不一致，原文件已保留')
        original_pcm = _audio_pcm_hash(path, temporary('original-audio.sha256'), ctx)
        final_pcm = _audio_pcm_hash(candidate, temporary('final-audio.sha256'), ctx)
        if original_pcm != final_pcm:
            raise AppError('循环处理后的音频采样不一致，原文件已保留')
        ctx.run(ffmpeg_args(['-v', 'error', '-xerror', '-i', str(candidate), '-map', '0:v:0',
                             '-map', '0:a:0', '-f', 'null', '-']), timeout=600)
        final_digest = _digest(candidate, ctx)
        if _digest(path, ctx) != initial_digest:
            raise AppError('原文件在验证期间发生变化，未替换文件')
        ctx.check_cancel()
        os.replace(candidate, path)
        return {'applied': True, 'operation': '已无损展开循环视频，完整音轨保持不变',
                'filepath': str(path), 'sha256': final_digest, 'source_sha256': initial_digest,
                'video_duration_before': video_duration, 'video_duration_after': final_v_duration,
                'audio_duration_before': audio_duration, 'audio_duration_after': final_a_duration,
                'video_codec': final_v['codec_name'], 'audio_codec': final_a['codec_name'],
                'video_frames_before': original_frames, 'video_frames_after': final_frames,
                'audio_packets': len(after_a), 'compressed_audio_packets_identical': True,
                'decoded_audio_sha256': final_pcm, 'decoded_audio_samples_identical': True,
                'video_packets_repeat_original_sequence': True,
                'maximum_frame_gap_during_audio_seconds': _video_timeline(after_v, final_a_duration),
                'trailing_video_seconds': round(final_v_duration - final_a_duration, 6),
                'allowed_frame_boundary_tail_seconds': round(tail_limit, 6),
                'full_decode_passed': True}
    except OSError as exc:
        raise AppError('无法完成循环短片整理，原文件已保留', str(exc)) from exc
    finally:
        # 只删除本函数按固定名称创建的文件，不递归删除目录。
        for item in owned:
            try:
                item.unlink(missing_ok=True)
            except OSError as exc:
                if hasattr(ctx, 'diagnostics'):
                    ctx.diagnostics.append('循环短片临时文件清理失败：' + str(exc))
        try:
            work.rmdir()
        except OSError as exc:
            if hasattr(ctx, 'diagnostics'):
                ctx.diagnostics.append('循环短片临时目录清理失败：' + str(exc))
