"""构建 Windows 便携包；输入只读，拒绝覆盖，构建缓存相互隔离。"""
from pathlib import Path
import json, sys, os, importlib.metadata, shutil, tempfile

def collect_licenses(root):
    folder = root / 'licenses' / 'python-packages'
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for dist in importlib.metadata.distributions():
        name = dist.metadata.get('Name', 'unknown')
        version = dist.version
        copied = []
        for file in dist.files or []:
            is_text_license = file.name.lower().startswith(('license', 'copying', 'notice', 'copyright', 'authors')) or (any((part.lower().endswith('.dist-info') for part in file.parts)) and 'licenses' in file.parts)
            if is_text_license and '__pycache__' not in file.parts and (file.suffix.lower() not in ('.pyc', '.pyo')):
                source = Path(dist.locate_file(file))
                if source.is_file() and source.stat().st_size < 2000000:
                    target = folder / name / Path(str(file).replace('..', '_'))
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
                    copied.append(str(target.relative_to(root)))
        rows.append({'name': name, 'version': version, 'license': dist.metadata.get('License-Expression') or dist.metadata.get('License'), 'files': copied})
    (root / 'licenses/dependency-inventory.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    if python_license.is_file():
        shutil.copy2(python_license, root / 'licenses/Python-LICENSE.txt')

def validate_destination(parent, destination):
    parent = parent.resolve()
    destination = destination.resolve()
    if not destination.is_relative_to(parent) or destination == parent:
        raise ValueError('构建输出必须位于项目目录的子目录')
    protected = {'src', 'tests', 'scripts', 'docs', '.git', '.github', 'vendor', 'analysis', 'previous', 'opensource'}
    relative = destination.relative_to(parent)
    if relative.parts[0].casefold() in protected:
        raise ValueError('不能把源码、文档、测试或分析目录作为构建输出')
    package = destination / '全能视频下载器'
    if package.exists():
        raise ValueError('输出中已有程序，拒绝覆盖。请使用新的构建目录。')
    return destination

def clean_production_bundle(package):
    """清理本锁定版本中未使用的示例及调试资源，保留正式运行文件。"""
    package = Path(package).resolve(strict=True)
    internal = package / '_internal'
    if not internal.resolve().is_relative_to(package):
        raise ValueError('运行目录指向程序包以外，已停止清理')
    def remove(path):
        if not path.exists() and not path.is_symlink():
            return
        if path.is_symlink() or not path.resolve().is_relative_to(package):
            raise ValueError('清理目标包含链接或越界路径')
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    remove(internal / 'onnxruntime/datasets')
    for name in ('qtwebengine_devtools_resources.debug.pak', 'qtwebengine_resources.debug.pak', 'qtwebengine_resources_100p.debug.pak', 'qtwebengine_resources_200p.debug.pak', 'v8_context_snapshot.debug.bin'):
        remove(internal / 'PySide6/resources' / name)
    # 这些安装环境包未进入本版本冻结运行代码，其许可证不冒充运行依赖。
    unused = {'comtypes', 'hypothesis', 'iniconfig', 'pip', 'pluggy', 'protobuf', 'pyinstaller-hooks-contrib', 'pytest', 'pytest-html', 'pytest-metadata', 'pywinauto', 'robotframework', 'six', 'sortedcontainers'}
    for name in unused:
        remove(internal / 'licenses/python-packages' / name)
    inventory = internal / 'licenses/dependency-inventory.json'
    if inventory.is_file():
        if inventory.is_symlink() or not inventory.resolve().is_relative_to(package):
            raise ValueError('依赖清单包含链接或越界路径')
        rows = json.loads(inventory.read_text('utf-8'))
        rows = [row for row in rows if row['name'].lower().replace('_', '-') not in unused]
        inventory.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')

def main():
    root = Path(__file__).resolve().parent
    parent = root.parent
    import argparse
    parser = argparse.ArgumentParser(description='构建全能视频下载器 Windows 便携包')
    parser.add_argument('--output-dir', type=Path, default=parent / 'dist')
    options = parser.parse_args()
    destination = validate_destination(parent, options.output_dir)
    if os.name != 'nt':
        raise ValueError('Windows 便携包请在 Windows x64 上构建')
    manifest = parent / 'resources.lock.json'
    if manifest.is_file():
        sys.path.insert(0, str(parent / 'scripts'))
        from prepare_runtime import verify
        verify(parent, manifest)
    required = ['tools/ffmpeg.exe', 'tools/ffprobe.exe', 'tools/node.exe', 'tools/xaacdec.exe', 'tools/playwright-core/package.json', 'models/faster-whisper-tiny/model.bin', 'fonts/NotoSansSC.ttf', 'assets/app.ico', 'licenses/Node/LICENSE']
    missing = [p for p in required if not (root / p).is_file()]
    if missing:
        raise ValueError('缺少运行资源，请先执行 scripts/prepare_runtime.py --from-package：' + ', '.join(missing))
    sys.dont_write_bytecode = True
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    windows = Path(os.environ.get('SystemRoot', 'C:/Windows'))
    os.environ['PATH'] = os.pathsep.join(map(str, [Path(sys.executable).parent, Path(sys.base_prefix), windows / 'System32', windows]))
    from PyInstaller.__main__ import run
    with tempfile.TemporaryDirectory(prefix='build-', dir=parent) as staging:
        stage = Path(staging)
        os.environ['PYINSTALLER_CONFIG_DIR'] = str(stage / 'cache')
        shutil.copytree(root / 'licenses', stage / 'licenses')
        collect_licenses(stage)
        args = [str(root / 'app.py'), '--name', '全能视频下载器', '--onedir', '--windowed', '--noconfirm', '--clean', '--version-file', str(root / 'version_info.txt'), '--icon', str(root / 'assets/app.ico'), '--distpath', str(destination), '--workpath', str(stage / 'work'), '--specpath', str(stage / 'spec'), '--paths', str(root), '--collect-all', 'yt_dlp', '--collect-all', 'yt_dlp_ejs', '--collect-all', 'curl_cffi', '--hidden-import', '_cffi_backend', '--collect-all', 'faster_whisper', '--collect-all', 'ctranslate2', '--collect-all', 'av', '--collect-all', 'tokenizers', '--collect-all', 'onnxruntime', '--collect-all', 'websockets', '--hidden-import', 'media', '--hidden-import', 'engine', '--hidden-import', 'transcribe', '--hidden-import', 'downloader', '--hidden-import', 'PySide6.QtTest', '--hidden-import', 'yuanbao_login', '--exclude-module', 'PySide6.QtPdf', '--exclude-module', 'PySide6.QtQml', '--exclude-module', 'PySide6.QtQuick', '--exclude-module', 'pytest', '--exclude-module', '_pytest', '--exclude-module', 'hypothesis', '--exclude-module', 'pywinauto', '--exclude-module', 'robot', '--exclude-module', 'tkinter', '--exclude-module', 'matplotlib', '--exclude-module', 'torch']
        for directory in ['tools', 'models', 'fonts', 'assets']:
            args.extend(['--add-data', str(root / directory) + ':' + directory])
        args.extend(['--add-data', str(stage / 'licenses') + ':licenses'])
        run(args)
    package = destination / '全能视频下载器'
    clean_production_bundle(package)
    for path in package.rglob('*'):
        if path.is_file() and ('__pycache__' in path.parts or path.suffix.lower() in ('.pyc', '.pyo')):
            if any(('license' in part.lower() for part in path.parts)) and path.resolve().is_relative_to(package.resolve()):
                path.unlink()
    shutil.copy2(root / 'assets/便携包使用说明.txt', package / '使用说明.txt')
    for name in ('LICENSE', 'NOTICE.md', 'THIRD_PARTY.md', 'resources.lock.json'):
        if (parent / name).is_file():
            shutil.copy2(parent / name, package / name)
    print('构建完成：' + str(package / '全能视频下载器.exe'))
if __name__ == '__main__':
    main()
