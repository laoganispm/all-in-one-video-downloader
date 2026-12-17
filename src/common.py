"""任务共用接口：本地处理、文件输出与进程管理。"""
from __future__ import annotations
import os, sys, subprocess, threading, time, queue, json, uuid, tempfile, errno
from pathlib import Path

APP_NAME = '全能视频下载器'
APP_VERSION = '0.7.13'
APP_PUBLISHER = '榆槐草堂老甘'
ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))

class AppError(Exception):
    def __init__(self, message: str, detail: str = ''):
        super().__init__(message)
        self.message, self.detail = message, detail

def filesystem_error(exc,default='无法完成文件操作，请检查文件和保存位置'):
    def error(code,message):
        result=AppError(message,str(exc));result.code=code;return result
    win=getattr(exc,'winerror',None);code=getattr(exc,'errno',None)
    if code==errno.ENOSPC or win in (39,112):
        return error('disk_full','保存位置空间不足，请释放空间或选择其他文件夹。已完成文件会保留。')
    if isinstance(exc,PermissionError) or code in (errno.EACCES,errno.EPERM) or win==5:
        return error('permission_denied','没有文件访问权限，请选择可写的保存位置，或关闭占用该文件的程序。')
    if code in (errno.ENOENT,errno.ENOTDIR) or win in (2,3):
        return error('file_missing','文件或文件夹已移动、删除或不是有效目录，请重新选择。')
    if code==errno.ENAMETOOLONG or win==206:
        return error('path_too_long','文件路径过长，请选择更短的保存位置或缩短文件名。')
    return AppError(default,str(exc))

class Cancelled(AppError):
    def __init__(self, result=None):
        super().__init__('任务已取消'); self.result = result

def tool_path(name: str) -> str:
    p = ROOT / 'tools' / (name + '.exe')
    if p.is_file(): return str(p)
    import shutil
    found = shutil.which(name)
    if found: return found
    raise AppError(f'缺少媒体处理组件：{name}', '请使用完整便携包，或在源码运行环境中安装 FFmpeg。')

def output_path(directory: str | Path, stem: str, suffix: str) -> Path:
    folder = Path(directory).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    clean = ''.join('_' if c in '<>:"/\\|?*' or ord(c)<32 else c for c in stem).strip(' .') or '输出'
    clean = clean[:140]
    import re
    if re.fullmatch(r'(?:CON|PRN|AUX|NUL|CLOCK\$|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])',clean.split('.')[0].rstrip(' .'),re.I):clean='_'+clean
    p = folder / (clean + suffix)
    i = 2
    while p.exists():
        p = folder / f'{clean}_{i}{suffix}'; i += 1
    return p

class TaskContext:
    def __init__(self, output_dir: str | Path, progress=None, cancel_event=None):
        self.output_dir = Path(output_dir)
        self._progress = progress or (lambda percent, message: None)
        self._percent = 0
        self._progress_lock = threading.RLock()
        self.cancel_event = cancel_event or threading.Event()
        self.diagnostics: list[str] = []

    def progress(self, percent, message):
        # 分片可并行完成；串行发布进度，避免百分比倒退或回调同时改写任务记录。
        with self._progress_lock:
            self._percent = max(self._percent, min(100, max(0, percent)))
            self._progress(self._percent, message)

    def check_cancel(self):
        if self.cancel_event.is_set(): raise Cancelled()

    def run(self, argv: list[str], duration: float = 0, timeout: float = 0, stdout_only: bool = False, cwd=None, *, idle_timeout: float = 0) -> str:
        """执行本应用选择的媒体工具，捕获日志，取消时终止本次子进程。"""
        self.check_cancel()
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        # ffprobe 的 JSON 与诊断不能合流；临时文件承接 stderr，避免双管道填满而阻塞。
        error_stream = tempfile.TemporaryFile() if stdout_only else None
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=error_stream or subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, text=True, encoding='utf-8',
                                    errors='replace', creationflags=flags, bufsize=1, cwd=cwd)
        except OSError as exc:
            if error_stream: error_stream.close()
            raise AppError('无法启动媒体处理组件', str(exc)) from exc
        lines: list[str] = []; messages = queue.Queue(); started = time.monotonic()
        last_advance = started; counters = {}; completed = False
        managed_progress = any(a == '-progress' and i+1 < len(argv) and argv[i+1] == 'pipe:1'
                               for i, a in enumerate(argv))
        def reader():
            try:
                for line in proc.stdout: messages.put(line)
            finally: messages.put(None)
        thread = threading.Thread(target=reader, daemon=True); thread.start(); ended = False
        try:
            while not ended or proc.poll() is None:
                self.check_cancel()
                tick = time.monotonic()
                if timeout and tick-started>timeout:
                    error = AppError('处理超过允许的时间，请稍后重试'); error.code = 'process_timeout'; raise error
                if idle_timeout and tick-last_advance>idle_timeout:
                    error = AppError('媒体处理长时间没有进展，已停止本次检查', f'连续 {idle_timeout:g} 秒未观察到有效处理进展。')
                    error.code = 'process_stalled'; raise error
                try: line=messages.get(timeout=.1)
                except queue.Empty: continue
                if line is None: ended=True;continue
                lines.append(line)
                key, sep, raw = line.strip().partition('=')
                if key == 'progress' and raw == 'end': completed = True
                if sep and key in ('out_time_us', 'frame', 'total_size'):
                    try:
                        value = int(raw)
                        if value > counters.get(key, 0):
                            counters[key] = value; last_advance = time.monotonic()
                    except ValueError: pass
                if not stdout_only and len(lines)>6000: lines=lines[-4000:]
                if duration and line.startswith('out_time_us='):
                    try: self.progress(min(99, float(line.split('=',1)[1])/1e6/duration*100), '正在处理媒体')
                    except ValueError: pass
            output=''.join(lines)
            diagnostic=output
            if error_stream:
                error_stream.seek(0,2);error_stream.seek(max(0,error_stream.tell()-12000))
                diagnostic+='\n'+error_stream.read().decode('utf-8',errors='replace')
            self.diagnostics.append(diagnostic[-12000:])
            if proc.returncode:
                if any(t in diagnostic.lower() for t in ('no space left on device','disk quota exceeded','not enough space on the disk')):
                    raise filesystem_error(OSError(errno.ENOSPC,diagnostic[-12000:]))
                raise AppError('媒体处理失败，请检查文件格式、参数或可用空间', diagnostic[-12000:])
            if managed_progress and not completed:
                error = AppError('媒体工具没有确认处理完成，未计为成功。请查看任务详情。', diagnostic[-12000:])
                error.code = 'process_incomplete'; raise error
            return output
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=3)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            thread.join(timeout=2)
            if proc.stdout: proc.stdout.close()
            if error_stream: error_stream.close()

def ffmpeg_args(args: list[str]) -> list[str]:
    return [tool_path('ffmpeg'), '-hide_banner', '-nostdin', '-n', '-protocol_whitelist', 'file,pipe,crypto,data', '-progress', 'pipe:1', '-nostats'] + args

def probe(path: str | Path, ctx: TaskContext | None = None) -> dict:
    file=Path(path)
    if not file.is_file(): raise AppError('找不到输入文件', str(file))
    context=ctx or TaskContext(file.parent)
    result=context.run([tool_path('ffprobe'), '-v','error','-protocol_whitelist','file,pipe,crypto,data','-show_format','-show_streams','-of','json',str(file)], timeout=40, stdout_only=True)
    try:return json.loads(result)
    except json.JSONDecodeError as exc:raise AppError('无法读取媒体信息', result[-2000:]) from exc

def duration_of(info: dict) -> float:
    try:return float(info.get('format',{}).get('duration',0))
    except (ValueError,TypeError):return 0
