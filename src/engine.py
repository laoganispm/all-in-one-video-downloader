"""任务分发及进程内网络审计。仅下载/解析任务允许网络访问。"""
import sys, threading
from contextlib import contextmanager
from urllib.parse import urlsplit
from common import AppError,Cancelled

_state=None
_lock=threading.Lock()
_installed=False

def _audit(event,args):
    state=_state
    if state is None:return
    host=None;port=None
    if event=='socket.getaddrinfo':host,port=args[0:2]
    elif event in ('socket.connect','socket.connect_ex'):
        addr=args[1]
        if isinstance(addr,tuple) and len(addr)>=2:host,port=addr[0:2]
    elif event in ('urllib.Request','video_downloader.request','video_downloader.response'):
        parsed=urlsplit(str(args[0]));host,port=parsed.hostname,parsed.port
    if host is None:return
    host=host.decode('ascii','replace') if isinstance(host,bytes) else str(host)
    item={'event':event,'host':host,'port':port}
    if len(state['events'])<2000 and item not in state['events']:state['events'].append(item)
    if state['offline']:raise AppError('本地任务已阻止意外的网络访问',host)

@contextmanager
def network_scope(offline):
    global _state,_installed
    with _lock:
        if _state is not None:raise AppError('已有任务正在使用处理引擎，请稍后重试')
        if not _installed:sys.addaudithook(_audit);_installed=True
        state={'offline':offline,'events':[]};_state=state
    try:yield state
    finally:
        with _lock:_state=None

def run_job(kind,params,ctx):
    with network_scope(kind not in ('download','inspect')) as net:
        def audit(result):
            result['network_audit']={'python_connections':net['events'],'offline_enforced':net['offline'],
                'boundary':'Python socket/DNS/urllib 与下载器请求/最终响应主机审计；curl 原生内部连接未全量观测。本地 FFmpeg/ffprobe 输入另设协议白名单；未进行操作系统级抓包。'}
        try:
            if kind in ('download','inspect'):
                from downloader import run_download
                result=run_download(params,ctx,kind=='inspect')
            elif kind=='transcribe':
                from transcribe import run_transcribe
                result=run_transcribe(params,ctx)
            else:
                from media import run_media
                result=run_media(kind,params,ctx)
        except Cancelled as exc:
            if exc.result is not None:audit(exc.result)
            raise
        audit(result)
        return result
