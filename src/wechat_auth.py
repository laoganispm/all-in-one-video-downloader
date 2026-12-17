"""腾讯元宝专用会话。凭据只在当前 Windows 用户的 DPAPI 密文中保存。"""
from __future__ import annotations
import ctypes
from ctypes import wintypes
import json
import os
import time
import uuid
import urllib.request
import urllib.error
from http.cookies import SimpleCookie
from pathlib import Path
from common import AppError
from storage import data_directory

ORIGIN = 'https://yuanbao.tencent.com'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36'
COOKIE_NAMES = {'hy_user', 'hy_token', 'hy_source'}

class AuthRequired(AppError):
    code = 'wechat_auth_required'
    def __init__(self, message='视频号需要先登录腾讯元宝。请点击“登录元宝”完成一次授权。'):
        super().__init__(message, '授权仅用于腾讯元宝的视频号解析接口；本应用不保存账号密码。')

def accepted_cookie(name, domain):
    return name in COOKIE_NAMES and domain.lower().lstrip('.') in ('yuanbao.tencent.com', 'tencent.com')

def _crypt(value: bytes, decrypt=False) -> bytes:
    if os.name != 'nt':
        raise AppError('此授权存储方式仅支持 Windows')
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buf = ctypes.create_string_buffer(value)
    source = Blob(len(value), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    # CRYPTPROTECT_UI_FORBIDDEN；不设置 LOCAL_MACHINE，绑定当前用户。
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise AppError('无法读取本机授权，请重新登录元宝' if decrypt else '无法加密保存授权，请检查 Windows 用户环境')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)

class SessionStore:
    def __init__(self, directory=None):
        self.path = Path(directory or data_directory()) / '元宝授权.bin'

    def exists(self):
        return self.path.is_file()

    def load(self):
        if not self.exists():
            raise AuthRequired()
        try:
            value = json.loads(_crypt(self.path.read_bytes(), True))
            if not isinstance(value,dict) or value.get('version') != 1 or not isinstance(value.get('cookies'), dict):
                raise ValueError()
            if value.get('invalidated_at'):
                raise AuthRequired('元宝已确认授权失效，请点击“重新登录”更新授权。')
            for key in ('hy_user', 'hy_token'):
                item = value['cookies'].get(key, {})
                if not isinstance(item,dict):raise ValueError()
                if not item.get('value') or (item.get('expires', 0) and item['expires'] <= time.time()):
                    raise AuthRequired('元宝授权已过期，请点击“重新登录”更新授权。')
            return value
        except AuthRequired:
            raise
        except (OSError, ValueError, TypeError, AppError):
            raise AuthRequired('无法读取本机授权，请点击“重新登录”更新授权。') from None

    def save(self, cookies, user_id):
        safe = {name: {'value': str(item['value']), 'expires': int(item.get('expires', 0) or 0)}
                for name, item in cookies.items() if name in COOKIE_NAMES and item.get('value')}
        if not all(safe.get(name) for name in ('hy_user', 'hy_token')):
            raise AuthRequired('尚未取得完整登录状态，请在腾讯元宝页面完成登录。')
        value = {'version': 1, 'cookies': safe, 'user_id': str(user_id), 'verified_at': int(time.time())}
        self._write(value)

    def _write(self,value):
        encrypted = _crypt(json.dumps(value, ensure_ascii=False).encode('utf-8'))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
        try:
            temp.write_bytes(encrypted)
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)

    def invalidate(self, expected):
        """只标记本次服务端明确拒绝的授权，保留凭据并保护已更新的会话。"""
        if not self.exists():return False
        current=json.loads(_crypt(self.path.read_bytes(),True))
        if current!=expected:return False
        current['invalidated_at']=int(time.time())
        self._write(current)
        return True

    def forget(self):
        self.path.unlink(missing_ok=True)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AppError('腾讯接口发生了意外跳转，已停止发送授权信息。')

class YuanbaoClient:
    def __init__(self, cookies, network_route='system'):
        self.cookies = {name: dict(item) for name, item in cookies.items() if name in COOKIE_NAMES}
        handlers=[NoRedirect()]
        if network_route=='direct':handlers.insert(0,urllib.request.ProxyHandler({}))
        self.opener = urllib.request.build_opener(*handlers)

    def request(self, path, payload=None):
        if path not in ('/api/getuserinfo', '/api/weixin/get_parse_result'):
            raise AppError('未知的元宝接口')
        headers = {'Accept': 'application/json', 'User-Agent': UA, 'Origin': ORIGIN,
                   'Referer': ORIGIN + '/chat', 'X-Requested-With': 'XMLHttpRequest', 'X-Source': 'web',
                   'Content-Type': 'application/json',
                   'Cookie': '; '.join(name + '=' + item['value'] for name, item in self.cookies.items()
                                      if item.get('value') and '\r' not in item['value'] and '\n' not in item['value'])}
        data = json.dumps(payload).encode('utf-8') if payload is not None else None
        request = urllib.request.Request(ORIGIN + path, data=data, headers=headers)
        try:
            with self.opener.open(request, timeout=25) as response:
                for line in response.headers.get_all('Set-Cookie', []):
                    jar = SimpleCookie()
                    try: jar.load(line)
                    except Exception: continue
                    for name, item in jar.items():
                        if name not in COOKIE_NAMES: continue
                        domain = item['domain'] or 'yuanbao.tencent.com'
                        if not accepted_cookie(name, domain): continue
                        expires = 0
                        try:
                            if item['max-age']: expires = int(time.time()) + int(item['max-age'])
                            elif item['expires']:
                                from email.utils import parsedate_to_datetime
                                expires = int(parsedate_to_datetime(item['expires']).timestamp())
                        except (ValueError, TypeError): pass
                        self.cookies[name] = {'value': item.value, 'expires': expires}
                body = response.read(4 * 1024 * 1024 + 1)
                if len(body) > 4 * 1024 * 1024: raise AppError('元宝返回内容过大，已停止解析')
        except urllib.error.HTTPError as exc:
            if exc.code == 401: raise AuthRequired('元宝授权已失效，请点击“重新登录”更新授权。') from None
            if exc.code == 429: raise AppError('元宝暂时限制了请求频率，请稍后重试；无需重复登录。') from None
            raise AppError(f'元宝请求未成功（HTTP {exc.code}），请稍后重试。', f'接口：{path}；HTTP {exc.code}') from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise AppError('连接腾讯元宝失败，请检查网络后重试；已保存的授权仍保留。') from None
        try: result = json.loads(body)
        except (ValueError, UnicodeError): raise AppError('元宝返回了无法识别的内容，请稍后重试。') from None
        if not isinstance(result, dict): raise AppError('元宝返回的数据格式发生变化，暂时无法解析。')
        if result.get('code') in (401, '401') or result.get('retcode') in (401, '401'):
            raise AuthRequired('元宝授权已失效，请点击“重新登录”更新授权。')
        return result

    def verify(self):
        result = self.request('/api/getuserinfo')
        data = result.get('data', result)
        if isinstance(data, dict):
            user_id = next((data.get(key) for key in ('userId', 'userid', 'user_id', 'id') if data.get(key)), None)
            if user_id: return str(user_id)
        raise AppError('尚未确认元宝登录状态，请完成网页登录后再次检查。', '用户信息接口未返回可确认的用户标识。')
