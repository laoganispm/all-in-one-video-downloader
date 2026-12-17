"""在任务私有目录处理，确认成品后以不覆盖方式提交；不清理外部文件。"""
from pathlib import Path
import json
import math
import os
import tempfile

from common import AppError, filesystem_error, output_path, probe, duration_of


def replace_paths(value, mapping):
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, list):
        return [replace_paths(item, mapping) for item in value]
    if isinstance(value, dict):
        return {key: replace_paths(item, mapping) for key, item in value.items()}
    return value


def move_without_overwrite(source, target):
    # Windows rename 在目标已存在时失败，不使用会覆盖目标的 replace。
    if os.name == 'nt':
        os.rename(source, target)
    else:
        # 同一输出文件系统；link 的创建同样具有排他性。
        os.link(source, target)
        source.unlink()


class StagedContext:
    def __init__(self, parent, directory):
        self.parent = parent
        self.output_dir = directory

    def __getattr__(self, name):
        return getattr(self.parent, name)


class OutputTransaction:
    def __init__(self, context):
        self.context = context
        self.folder = Path(context.output_dir).expanduser().resolve()
        self.folder.mkdir(parents=True, exist_ok=True)

    def __enter__(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='.媒体处理-', dir=self.folder)
        self.stage = Path(self.temporary.name).resolve()
        if not self.stage.is_relative_to(self.folder):
            raise AppError('无法创建安全的临时处理目录')
        return StagedContext(self.context, self.stage)

    def __exit__(self, *args):
        # 只删除 mkdtemp 为本任务创建的目录，从不删除最终输出路径。
        self.temporary.cleanup()

    def validate(self, path, kind, params):
        self.context.check_cancel()
        if path.is_symlink() or not path.resolve().is_relative_to(self.stage) or not path.is_file() or path.stat().st_size <= 0:
            raise AppError('没有生成有效的处理结果，未计为成功。')
        suffix = path.suffix.lower()
        if suffix == '.json':
            json.loads(path.read_text('utf8'))
        elif suffix in ('.png', '.jpg', '.jpeg', '.webp'):
            from PIL import Image
            with Image.open(path) as image:
                image.verify()
        else:
            info = probe(path, self.context)
            types = {s.get('codec_type') for s in info.get('streams', [])}
            seconds = duration_of(info)
            expected = ('video' if kind == 'merge' or kind == 'convert' and params.get('format') in ('mp4', 'mkv', 'webm')
                        else 'audio' if kind == 'convert' and params.get('format') in ('mp3', 'wav', 'flac', 'm4a') else None)
            if not types.intersection({'video', 'audio'}) or expected and expected not in types or not math.isfinite(seconds) or seconds <= 0:
                raise AppError('处理结果没有有效的音视频轨道或时长，未计为成功。')

    def commit(self, result, kind, params):
        paths = [Path(value) for value in result.get('outputs', [])]
        if not paths or len(set(paths)) != len(paths):
            raise AppError('没有生成有效的处理结果，未计为成功。')
        for path in paths:
            self.validate(path, kind, params)
        self.context.check_cancel()
        mapping = {}; saved = []
        # 完整成品先提交，随后写入包含最终路径的校验清单。
        ordered = sorted(paths, key=lambda path: path.suffix.lower() == '.json')
        try:
            for path in ordered:
                if path.suffix.lower() == '.json':
                    data = replace_paths(json.loads(path.read_text('utf8')), mapping)
                    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), 'utf8')
                for attempt in range(1000):
                    target = output_path(self.folder, path.stem, path.suffix)
                    try:
                        move_without_overwrite(path, target)
                        break
                    except FileExistsError:
                        continue
                else:
                    raise AppError('保存位置不断出现同名文件，请稍后重试或更换保存位置。')
                mapping[str(path)] = str(target); saved.append(str(target))
        except (OSError, AppError) as exc:
            error = filesystem_error(exc) if isinstance(exc, OSError) else exc
            if not saved:
                if error is exc:
                    raise
                raise error from exc
            # 已提交成品保持原位；后续保存失败不能撤销已完成的输出。
            partial = replace_paths(result, mapping)
            partial.update(outputs=saved, partial=True,
                           summary=f'已保存 {len(saved)} 个结果，部分结果未能保存。请查看任务详情。')
            partial.setdefault('metadata', {})['保存问题'] = {'说明': error.message, '详情': error.detail}
            return partial
        committed = replace_paths(result, mapping)
        committed['outputs'] = [mapping[str(path)] for path in paths]
        return committed
