"""发布源码允许清单；不包含测试素材、运行资料或过程记录。"""
from pathlib import Path
import hashlib,json,re
MODULES=['anonymous_browser', 'app', 'attributed_replay', 'awards_public', 'browser_observation', 'china_playback_069', 'china_public_068', 'china_secondary_069', 'china_streaming_068', 'combined_news', 'common', 'coub_media', 'dawuhan_public', 'diagnostics', 'disney_press', 'disney_video', 'douyin_links', 'douyu_adapter', 'douyu_sign', 'downloader', 'download_integrity', 'download_plan', 'download_policy', 'engine', 'haokan_adapter', 'huajiao_video', 'international_068', 'intl_route', 'ixigua_public_069', 'jiupai_editions', 'kuai_video', 'media', 'media_choices', 'media_dimensions', 'media_preview', 'netflix_public', 'network_config', 'news_adapters', 'news_compat_068', 'output_transaction', 'overseas_public_068', 'overseas_secondary_069', 'prime_public', 'process_scope', 'public_fallback', 'public_navigation', 'public_post_search', 'public_remaining_0610', 'public_routes', 'publisher_editions', 'publisher_files', 'publisher_players', 'replay_compare', 'replay_tracks', 'result_tools', 'rumble_shorts_069', 'single_instance', 'site_adapters', 'site_auth_dialog', 'site_sessions', 'speech_worker', 'storage', 'tencent_news_public', 'test_desktop', 'transcribe', 'transport_compat', 'trek_public', 'ui_components', 'ui_dialogs', 'ui_theme', 'ui_workflows', 'vk_live_clip', 'wechat', 'wechat_auth', 'workspace_ux', 'xhe_audio', 'youku_archive', 'youku_public', 'youku_trailer', 'yuanbao_login']
ROOT_NAMES={'README.md','LICENSE','NOTICE.md','THIRD_PARTY.md','PRIVACY.md','SECURITY.md','CHANGELOG.md','SOURCE_MANIFEST.json','.gitignore','.gitattributes','resources.lock.json'}
def sha(path):
 with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def public_files(root):
 root=Path(root);rows=[]
 for name in ROOT_NAMES:
  if(root/name).is_file():rows.append(root/name)
 for name in MODULES+['build']:
  if(root/'src'/(name+'.py')).is_file():rows.append(root/'src'/(name+'.py'))
 for name in ['version_info.txt','requirements-lock.txt','assets/app.ico','assets/便携包使用说明.txt','fonts/OFL.txt']:
  if(root/'src'/name).is_file():rows.append(root/'src'/name)
 for pattern in ['src/tools/*.cjs','src/licenses/**/*']:
  rows.extend(p for p in root.glob(pattern)if p.is_file()and'__pycache__'not in p.parts)
 for name in ['使用说明.md','开发与构建.md']:
  if(root/'docs'/name).is_file():rows.append(root/'docs'/name)
 for name in ['prepare_runtime.py','fetch_runtime.py','source_policy.py','check_source_release.py']:
  if(root/'scripts'/name).is_file():rows.append(root/'scripts'/name)
 return sorted(set(rows),key=lambda p:p.relative_to(root).as_posix())
def audit(root):
 root=Path(root).resolve();issues=[]
 private=re.compile(r'(?i)[A-Z]:[\\/]+(?:Users[\\/]+(?!Public\b|Default\b)[^\s\"\']+|myproduct[\\/])')
 token=re.compile(r'(?:github_pat_[A-Za-z0-9_]{25,}|gh[pousr]_[A-Za-z0-9]{25,}|AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)')
 for p in public_files(root):
  name=p.relative_to(root).as_posix()
  if p.is_symlink()or not p.resolve().is_relative_to(root):issues.append(name+': 不允许链接或越界文件');continue
  if p.suffix.lower()in('.wav','.mp4','.mp3','.png','.jpg','.sqlite3','.db','.log','.pfx','.p12','.bin'):issues.append(name+': 不允许样本或私有资料')
  if p.suffix.lower()in('.py','.md','.txt','.json','.cjs')or p.name=='LICENSE':
   text=p.read_text('utf8',errors='replace')
   if private.search(text):issues.append(name+': 私人目录')
   if token.search(text):issues.append(name+': 疑似凭据')
  if p.suffix=='.py':
   try:compile(p.read_text('utf8'),name,'exec')
   except SyntaxError:issues.append(name+': 语法错误')
 manifest=root/'SOURCE_MANIFEST.json'
 if manifest.is_file():
  data=json.loads(manifest.read_text('utf8'))['files']
  for name,digest in data.items():
   if not(root/name).is_file()or sha(root/name)!=digest:issues.append(name+': 内容与源码清单不符')
 return issues
