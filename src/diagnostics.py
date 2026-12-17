"""公开反馈使用白名单诊断；不收集链接、标题、日志、路径、设置或会话。"""
from pathlib import Path
import datetime
import importlib.metadata
import json
import os
import platform
import sqlite3
import tempfile
from contextlib import closing
from common import APP_NAME, APP_VERSION, ROOT, AppError, filesystem_error

def console_text(value):
    import sys
    data=(str(value)+'\n').encode('utf-8')
    stream=getattr(sys.stdout,'buffer',None)
    if stream is not None:stream.write(data);stream.flush()
    elif sys.stdout is not None:sys.stdout.write(data.decode('utf-8'));sys.stdout.flush()
    elif os.name=='nt':
        # PyInstaller windowed 模式即使重定向也可能没有 sys.stdout。
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.GetStdHandle.argtypes=[wintypes.DWORD];kernel.GetStdHandle.restype=wintypes.HANDLE
        kernel.WriteFile.argtypes=[wintypes.HANDLE,wintypes.LPCVOID,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD),wintypes.LPVOID]
        handle=kernel.GetStdHandle(-11 & 0xffffffff)
        if handle and handle!=ctypes.c_void_p(-1).value:
            count=wintypes.DWORD();kernel.WriteFile(handle,data,len(data),ctypes.byref(count),None)

KINDS = frozenset(('download','inspect','convert','edit','merge','transcribe','checksum','remux_hash'))
STATES = frozenset(('queued','running','done','partial','failed','cancelled','interrupted'))
PACKAGES = ('PySide6','yt-dlp','curl-cffi','faster-whisper','ctranslate2','av')
RESOURCES = {
    '媒体处理': ('tools/ffmpeg.exe','tools/ffprobe.exe'),
    '网页辅助': ('tools/node.exe','tools/playwright-core/package.json'),
    '本地语音模型': ('models/faster-whisper-tiny/model.bin','models/faster-whisper-tiny/config.json','models/faster-whisper-tiny/tokenizer.json','models/faster-whisper-tiny/vocabulary.txt'),
    '辅助音频解码': ('tools/xaacdec.exe',),
}

def build_report(directory=None, root=None):
    root = Path(root) if root else ROOT
    packages = {}
    try:
        inventory=json.loads((root/'licenses/dependency-inventory.json').read_text('utf-8'))
        versions={str(x.get('name','')).casefold().replace('_','-'):str(x.get('version','')) for x in inventory if isinstance(x,dict)}
    except (OSError,ValueError,TypeError): versions={}
    for name in PACKAGES:
        try: version=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            version=versions.get(name.casefold().replace('_','-'),'未提供')
        packages[name]=version
    tasks={'可读取':True,'数量':[]}
    if directory is None:
        from storage import data_directory
        directory=data_directory()
    db=Path(directory)/'任务记录.sqlite3'
    if db.is_file():
        try:
            # mode=ro 不创建数据库，不改变正在运行的任务或个人设置。
            with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as connection:
                rows=connection.execute('SELECT kind,state,COUNT(*) FROM jobs GROUP BY kind,state').fetchall()
            grouped={}
            for kind,state,count in rows:
                key=(kind if kind in KINDS else '其他',state if state in STATES else '其他')
                grouped[key]=grouped.get(key,0)+int(count)
            tasks['数量']=[{'类型':k,'状态':s,'数量':n}for(k,s),n in sorted(grouped.items())]
        except sqlite3.Error:
            tasks={'可读取':False,'数量':[],'说明':'任务统计暂不可读取，未包含数据库原始错误'}
    return {
        '报告格式':1,'应用':APP_NAME,'版本':APP_VERSION,
        '生成时间UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
        '系统':{'名称':platform.system(),'版本':platform.release(),'架构':platform.machine(),'Python':platform.python_version()},
        '组件版本':packages,
        '随包资源':{name:all((root/p).is_file()for p in files)for name,files in RESOURCES.items()},
        '任务统计':tasks,
        '隐私说明':'仅包含白名单环境信息和任务分类数量；不读取任务链接、文件名、标题、日志、设置、Cookie、账号或机器标识。'
    }

def write_report(path, directory=None, overwrite=False):
    path=Path(path)
    data=build_report(directory)
    temporary=None
    try:
        if overwrite:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix='.诊断-',suffix='.tmp',delete=False)as f:
                temporary=Path(f.name);json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
            os.replace(temporary,path);temporary=None
        else:
            # CLI 明确拒绝覆盖；先在内存完成序列化，避免留下半份报告。
            payload=json.dumps(data,ensure_ascii=False,indent=2)
            identity=None
            try:
                with path.open('x',encoding='utf-8')as f:
                    stat=os.fstat(f.fileno());identity=(stat.st_dev,stat.st_ino)
                    f.write(payload);f.flush();os.fsync(f.fileno())
            except BaseException:
                if identity is not None:
                    try:
                        stat=path.stat()
                        if (stat.st_dev,stat.st_ino)==identity:path.unlink()
                    except OSError:pass
                raise
        return path
    except FileExistsError as exc:
        raise AppError('诊断文件已存在，请更换文件名。')from exc
    except OSError as exc:
        raise filesystem_error(exc,'无法保存诊断报告，请选择可写的文件夹。')from exc
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)

def command_line(argv):
    try:
        if argv in (['--help'],['-h']):
            console_text('全能视频下载器\n--version：显示版本，不打开窗口\n--diagnostics 文件.json：导出白名单诊断，不打开窗口\n--help：显示帮助')
            return 0
        if argv==['--version']:console_text(APP_VERSION);return 0
        if len(argv)!=2 or argv[0]!='--diagnostics':
            console_text('参数不正确，请使用 --help 查看中文帮助。');return 2
        write_report(argv[1])
        console_text('诊断报告已保存；未包含个人链接、日志或授权。')
        return 0
    except AppError as exc:
        console_text(exc.message)
        return 1
