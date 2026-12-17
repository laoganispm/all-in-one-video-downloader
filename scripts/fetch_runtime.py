from pathlib import Path
from urllib.parse import urlsplit
import urllib.request,tempfile,os,argparse
def fetch(url,target):
    p=urlsplit(url)
    if p.scheme!='https'or p.hostname!='github.com'or'/releases/download/'not in p.path or p.username or p.password:raise ValueError('请使用 GitHub Release 的 HTTPS 资源地址')
    target=Path(target)
    if target.exists():raise ValueError('下载目标已存在，请使用新文件名')
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent,prefix='.runtime-download-',delete=False)as out:
            temporary=Path(out.name)
            with urllib.request.urlopen(url,timeout=60)as source:
                total=0
                while block:=source.read(1024*1024):
                    total+=len(block)
                    if total>1024*1024*1024:raise ValueError('运行资源下载超过 1 GiB 限制')
                    out.write(block)
        # 资源内容校验由 prepare_runtime 执行；下载不会执行任何 EXE。
        with temporary.open('rb')as source,target.open('xb')as destination:
            import shutil
            shutil.copyfileobj(source,destination)
    finally:
        if temporary:temporary.unlink(missing_ok=True)
if __name__=='__main__':
    p=argparse.ArgumentParser(description='下载维护者指定的公开 GitHub 运行资源')
    p.add_argument('--url',required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    try:fetch(a.url,a.output)
    except Exception as e:print('资源下载失败：'+str(e));raise SystemExit(1)
