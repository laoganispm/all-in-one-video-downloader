"""完全使用本地模型转录媒体；模型下载仅发生在独立构建脚本中。"""
from __future__ import annotations
import json
import tempfile
from pathlib import Path
from common import AppError, Cancelled, ROOT, TaskContext, ffmpeg_args, output_path, probe, duration_of

DEFAULT_MODEL = ROOT / 'models' / 'faster-whisper-tiny'
MODEL_FILES = ('model.bin', 'config.json', 'tokenizer.json')

def validate_model(path):
    """UI 与处理引擎共用的本地结构校验；不把文件检查称为加载成功。"""
    folder = _local_path(path or DEFAULT_MODEL, '模型目录')
    missing = [name for name in MODEL_FILES if not (folder / name).is_file()]
    if not any((folder / name).is_file() for name in ('vocabulary.txt', 'vocabulary.json')):
        missing.append('vocabulary.txt 或 vocabulary.json')
    if missing:
        raise AppError('语音模型不完整：缺少 ' + '、'.join(missing), str(folder))
    try:
        for name in ('config.json', 'tokenizer.json'):
            if not isinstance(json.loads((folder/name).read_text('utf-8')), dict):
                raise ValueError(name + ' 不是有效对象')
        if (folder/'model.bin').stat().st_size < 1024:
            raise ValueError('model.bin 内容过小')
    except (OSError, ValueError) as exc:
        raise AppError('语音模型文件损坏或格式不兼容，请重新选择完整模型', str(exc)) from exc
    return folder


def _local_path(value: str | Path, label: str) -> Path:
    text = str(value).strip()
    if not text or '://' in text or text.startswith(('\\\\', '//')):
        raise AppError(f'{label}必须是本机文件路径，不能使用网址或网络共享')
    return Path(text).expanduser().resolve()


def subtitle_time(seconds: float, separator: str = ',') -> str:
    total = max(0, round(seconds * 1000))
    hours, remainder = divmod(total, 3600000)
    minutes, remainder = divmod(remainder, 60000)
    secs, millis = divmod(remainder, 1000)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}'


def _write_outputs(stem: str, segments: list[dict], metadata: dict, ctx: TaskContext) -> list[str]:
    # 每种格式分别使用唯一文件名，保留已有输出。
    paths = {}
    text = '\n'.join(row['text'] for row in segments)
    srt = '\n\n'.join(f"{i}\n{subtitle_time(row['start'])} --> {subtitle_time(row['end'])}\n{row['text']}"
                       for i, row in enumerate(segments, 1))
    vtt = 'WEBVTT\n\n' + '\n\n'.join(f"{subtitle_time(row['start'], '.')} --> {subtitle_time(row['end'], '.')}\n{row['text']}"
                                    for row in segments)
    contents = {'txt': text + '\n', 'srt': srt + '\n', 'vtt': vtt + '\n',
                'json': json.dumps({'metadata': metadata, 'segments': segments}, ensure_ascii=False, indent=2)}
    try:
        for ext, content in contents.items():
            ctx.check_cancel()
            # 独占创建，避免检查文件名后被其他进程抢先写入而覆盖。
            for attempt in range(25):
                path = output_path(ctx.output_dir, stem + '_转录', '.' + ext)
                try:
                    stream = path.open('x', encoding='utf-8', newline='\n')
                    break
                except FileExistsError:
                    continue
            else:
                raise AppError('输出目录正在被同时修改，请稍后重试或选择其他文件夹')
            paths[ext] = path
            with stream:
                stream.write(content)
        ctx.check_cancel()
    except BaseException:
        # 仅回滚本次独占创建的文件，保留既有结果和原始输入。
        for path in paths.values():
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                ctx.diagnostics.append('未能清理本次未完成转录文件：' + str(path) + '；' + str(exc))
        raise
    return [str(path) for path in paths.values()]


def run_transcribe(params: dict, ctx: TaskContext) -> dict:
    ctx.check_cancel()
    file = _local_path(params.get('file', ''), '输入文件')
    if not file.is_file():
        raise AppError('找不到需要转录的音频或视频文件', str(file))
    model_path = validate_model(params.get('model_path'))
    language = params.get('language') or 'zh'
    if language not in ('zh', 'auto', 'en'):
        raise AppError('请选择中文、英语或自动识别语言')
    info = probe(file, ctx)
    if not any(s.get('codec_type') == 'audio' for s in info.get('streams', [])):
        raise AppError('输入文件不包含可转录的音轨')
    duration = duration_of(info)
    ctx.progress(2, '正在准备本地音频')
    from speech_worker import run_inference
    try:
        with tempfile.TemporaryDirectory(prefix='local-transcribe-') as temp:
            wav = Path(temp) / 'audio.wav'
            ctx.run(ffmpeg_args(['-i', str(file), '-map', '0:a:0', '-vn', '-ac', '1', '-ar', '16000',
                                '-c:a', 'pcm_s16le', str(wav)]))
            data = run_inference(wav, model_path, language, duration, ctx)
            ctx.check_cancel()
            segments = data['segments']
            metadata = {
                '输入文件': str(file), '模型目录': str(model_path), '处理设备': 'CPU',
                '计算精度': data['compute_type'], '推理线程': 1, '解码温度': 0.0,
                '固定逻辑处理器': data['processor'], '推理进程': data['pid'],
                '识别语言': data['language'], '语言置信度': data['confidence'],
                '媒体时长秒': duration, '段落数量': len(segments), '运行时需要联网': False,
                '推理网络审计': data['network_audit'],
                '提示': '自动转录需要人工校对；随包 tiny 模型在中文、口音、背景噪声场景可能有较多错误。',
            }
            outputs = _write_outputs(file.stem, segments, metadata, ctx)
    except (AppError, Cancelled):
        raise
    except Exception as exc:
        if isinstance(exc, OSError):
            from common import filesystem_error
            raise filesystem_error(exc, '本地转录无法写入结果，请检查保存位置。') from exc
        raise AppError('本地语音转录失败，请检查音频、模型文件和可用内存', str(exc)) from exc
    ctx.progress(100, '本地转录完成，已生成文本和字幕')
    return {'outputs': outputs, 'summary': f'本地转录完成，共 {len(segments)} 段，已导出文本、字幕和时间轴数据。', 'metadata': metadata}
