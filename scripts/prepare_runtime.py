"""只恢复资源清单中的已锁定文件；不执行导入包里的程序。"""
from pathlib import Path,PurePosixPath
import hashlib,json,os,shutil,tempfile,zipfile
import argparse
def digest(path):
    with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load_manifest(path):
    data=json.loads(Path(path).read_text('utf-8'))
    if data.get('schema')!=1 or not isinstance(data.get('files'),dict)or not data['files']:raise ValueError('资源清单格式无效')
    for name,item in data['files'].items():
        p=PurePosixPath(name)
        if not p.parts or '\\'in name or ':'in name or p.is_absolute()or'..'in p.parts or p.parts[0]not in ('tools','models','fonts'):raise ValueError('资源清单包含越界路径')
        if not isinstance(item.get('bytes'),int)or item['bytes']<0 or len(item.get('sha256',''))!=64:raise ValueError('资源校验信息无效')
    return data
def destination(root,name):
    root=Path(root).resolve();target=root/'src'/name
    if not target.resolve().is_relative_to(root/'src'):raise ValueError('资源目录包含指向项目外的链接')
    return target
def verify(root,manifest=None):
    root=Path(root).resolve();data=load_manifest(manifest or root/'resources.lock.json');bad=[]
    for name,item in data['files'].items():
        path=destination(root,name)
        if not path.is_file()or path.stat().st_size!=item['bytes']or digest(path)!=item['sha256']:bad.append(name)
    if bad:raise ValueError('运行资源缺失或校验不一致：'+', '.join(bad[:12]))
    return len(data['files'])
def prepare(root,package,manifest=None):
    root=Path(root).resolve();data=load_manifest(manifest or root/'resources.lock.json');package=Path(package).resolve()
    archive=None;base=None;prefix=None
    if package.is_dir():
        for candidate in (package/'_internal',package/'全能视频下载器/_internal',package/'runtime',package):
            if all((candidate/n).is_file()for n in data['files']):base=candidate;break
        if base is None:raise ValueError('所选目录缺少完整运行资源')
    else:
        archive=zipfile.ZipFile(package)
        try:
            entries=archive.infolist();names=[x.filename for x in entries]
            if len(names)!=len(set(names)):raise ValueError('资源包中存在重名文件')
            for item in entries:
                p=PurePosixPath(item.filename)
                raw=item.orig_filename
                if p.is_absolute()or'..'in p.parts or'\\'in raw or':'in raw or(item.external_attr>>16)&0o170000==0o120000:raise ValueError('资源包含不安全的路径或链接')
            names=set(names)
            for candidate in ('runtime/','全能视频下载器/_internal/','_internal/',''):
                if all(candidate+n in names for n in data['files']):prefix=candidate;break
            if prefix is None:raise ValueError('资源包不包含本版本完整资源')
        except BaseException:archive.close();raise
    root.mkdir(parents=True,exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='.runtime-',dir=root)as temporary:
            stage=Path(temporary)
            # 校验全部输入后才替换；每个目标都限定在项目 src 下。
            for name,item in data['files'].items():
                destination(root,name)
                target=stage/name;target.parent.mkdir(parents=True,exist_ok=True)
                if archive:
                    info=archive.getinfo(prefix+name)
                    if info.file_size!=item['bytes']:raise ValueError('资源大小不匹配：'+name)
                    with archive.open(info)as source,target.open('wb')as output:shutil.copyfileobj(source,output,1024*1024)
                else:
                    source=base/name
                    if source.stat().st_size!=item['bytes']:raise ValueError('资源大小不匹配：'+name)
                    shutil.copyfile(source,target)
                if digest(target)!=item['sha256']:raise ValueError('资源哈希不匹配：'+name)
            for name in data['files']:
                target=destination(root,name);target.parent.mkdir(parents=True,exist_ok=True)
                # 再核对一次，避免目录在准备期间被改成项目外链接。
                target=destination(root,name);os.replace(stage/name,target)
    finally:
        if archive:archive.close()
    return verify(root,manifest)
def main():
    parser=argparse.ArgumentParser(description='准备或校验锁定运行资源，不执行资源包内程序')
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    option=parser.add_mutually_exclusive_group(required=True)
    option.add_argument('--from-package',type=Path);option.add_argument('--verify',action='store_true')
    args=parser.parse_args()
    try:
        count=verify(args.root)if args.verify else prepare(args.root,args.from_package)
        print('运行资源校验通过：'+str(count)+' 个文件');return 0
    except (OSError,ValueError,zipfile.BadZipFile)as exc:print('资源准备失败：'+str(exc));return 1
if __name__=='__main__':raise SystemExit(main())
