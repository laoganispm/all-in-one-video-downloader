"""用户主动选择的国际版专用连接。只复用 Clash Verge 此刻的海外出口，不写入其配置。"""
from __future__ import annotations
import glob, http.client, io, json, os, re, socket, ssl, subprocess, tempfile, time
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import urlsplit
from common import AppError, Cancelled
from process_scope import ProcessScope

_ALLOWED = ('www.bilibili.tv','bilibili.tv','api.bilibili.tv','upos-bstar1-mirrorakam.akamaized.net',
            'upos-sz-mirrorcosbstar1.bilivideo.com')
_REFERENCE = 'www.youtube.com'

def is_international(url):
    try:
        parsed=urlsplit(url)
        return (parsed.scheme in ('https','http') and parsed.netloc.lower() in ('bilibili.tv','www.bilibili.tv')
                and bool(re.fullmatch(r'/(?:[a-zA-Z]{2}/)?video/[0-9]{1,20}/?',parsed.path)))
    except (ValueError,TypeError):
        return False

def route_error(message):
    exc=AppError(message)
    exc.code='intl_proxy_unavailable'
    return exc

def _loopback():
    from urllib.request import getproxies
    raw=getproxies().get('https','')
    p=urlsplit(raw if '://' in raw else 'http://'+raw)
    if p.scheme!='http' or p.hostname not in ('127.0.0.1','localhost') or not p.port or p.username is not None or p.password is not None:
        raise route_error('请启动 Clash Verge 并启用本机 HTTP 系统代理，或取消勾选国际版专用连接。')
    return p.port

def _selected(port):
    paths=glob.glob(r'\\.\pipe\verge-mihomo-production-*')
    if len(paths)!=1:
        raise route_error('未找到唯一的 Clash Verge 控制管道。请检查客户端是否正在运行。')
    conn=http.client.HTTPSConnection('127.0.0.1',port,timeout=8,context=ssl.create_default_context())
    try:
        # 仅做 TLS 握手来确认规则选择，不发送网页请求或读取账号信息。
        conn.set_tunnel(_REFERENCE,443)
        conn.connect()
        local=conn.sock.getsockname()[1]
        with open(paths[0],'r+b',buffering=0) as stream:
            class Pipe:
                def makefile(self,*args,**kwargs):
                    return io.BufferedReader(stream)
            stream.write(b'GET /connections HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
            response=http.client.HTTPResponse(Pipe())
            response.begin()
            if response.status!=200:
                raise route_error('无法核对 Clash Verge 出口，已停止专用连接。')
            for entry in json.loads(response.read(8*1024*1024)).get('connections',[]):
                md=entry.get('metadata') or {}
                if (md.get('host')!=_REFERENCE or md.get('sourceIP')!='127.0.0.1' or
                    str(md.get('sourcePort'))!=str(local) or str(md.get('destinationPort'))!='443'):
                    continue
                hops=entry.get('chains') or []
                if hops and not {'DIRECT','REJECT','PASS','REJECT-DROP'}.intersection(hops):
                    return hops[0]
    finally:
        conn.close()
    raise route_error('未能确认当前海外出口，已停止专用连接。请检查 Clash Verge 的分流选择。')

def _current_node(name):
    import yaml
    file=Path(os.environ['APPDATA'])/'io.github.clash-verge-rev.clash-verge-rev'/'clash-verge.yaml'
    if not file.is_file() or file.stat().st_size>8*1024*1024:
        raise route_error('本机 Clash Verge 运行配置不可用。可取消勾选专用连接，使用自己的分流规则。')
    data=yaml.safe_load(file.read_text(encoding='utf-8-sig'))
    selected=[item for item in data.get('proxies',[]) if item.get('name')==name]
    protocols=('ss','ssr','vmess','vless','trojan','socks5','http','hysteria','hysteria2','tuic','anytls','snell')
    if (len(selected)!=1 or not selected[0].get('server') or not selected[0].get('port')
            or selected[0].get('dialer-proxy') or selected[0].get('type') not in protocols):
        raise route_error('当前出口不适合单独使用。专用连接暂不支持链式代理和独立订阅提供器。')
    return dict(selected[0],name='active-outbound')

def _config(port,node):
    return {'port':port,'bind-address':'127.0.0.1','allow-lan':False,'mode':'rule','ipv6':False,
            'log-level':'silent','profile':{'store-selected':False},'dns':{'enable':False},'proxies':[node],
            'rules':['DOMAIN,'+h+',active-outbound' for h in _ALLOWED]+['MATCH,REJECT']}

@contextmanager
def dedicated(ctx):
    """把单节点参数通过匿名管道交给已安装的内核。任务结束时回收进程和空目录。"""
    exe=Path('C:/Program Files/Clash Verge/verge-mihomo.exe')
    if os.name!='nt' or not exe.is_file() or exe.resolve()!=exe:
        raise route_error('未找到默认位置的 Clash Verge 正式内核。请取消勾选专用连接，使用系统分流。')
    child=scope=directory=None
    try:
        try:
            ctx.check_cancel()
            node=_current_node(_selected(_loopback()))
            ctx.check_cancel()
            with socket.socket() as s:
                s.bind(('127.0.0.1',0))
                port=s.getsockname()[1]
            directory=tempfile.TemporaryDirectory(prefix='xj-intl-')
            env={k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP','USERPROFILE','PROGRAMDATA')}
            child=subprocess.Popen([str(exe),'-d',directory.name,'-f','-'],stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,cwd=directory.name,
                creationflags=subprocess.CREATE_NO_WINDOW)
            with child.stdin:
                scope=ProcessScope(child)
                child.stdin.write(json.dumps(_config(port,node),ensure_ascii=False).encode('utf-8'))
            del node
            for _ in range(60):
                ctx.check_cancel()
                if child.poll() is not None:
                    raise route_error('专用连接未能启动，已停止。本次任务不会改走直连。')
                try:
                    with socket.create_connection(('127.0.0.1',port),timeout=.2):
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise route_error('国际版专用连接启动超时。请检查 Clash Verge。')
        except (Cancelled,AppError):
            raise
        except Exception:
            # YAML 错误、驱动返回值等可能带有本机配置。不要写入任务记录或诊断信息。
            raise route_error('未能复用 Clash Verge 的当前海外出口。请检查系统代理与网络连接，本次没有改走直连。') from None
        ctx.diagnostics.append('哔哩哔哩国际版使用 Clash Verge 当前海外出口，仅转发国际站网页、接口和已核对的媒体主机。')
        yield 'http://127.0.0.1:'+str(port)
    finally:
        if scope is not None:
            scope.close()
        if child is not None:
            try:child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=4)
        if directory is not None:
            directory.cleanup()
