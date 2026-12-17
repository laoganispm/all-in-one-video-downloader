"""受控自动化的独立桌面入口，普通启动不启用。"""
import os
import sys
import json
import ctypes
import time
import uuid
from ctypes import wintypes as wt
from pathlib import Path

_context=None
_handle=None
_receiver=None

def prepare():
    global _context,_handle
    expected=os.environ.get('DOWNLOADER_TEST_DESKTOP')
    if not expected:return
    if _context:
        current=ctypes.WinDLL('kernel32').GetCurrentThreadId()
        if current!=_context['preparation_thread'] or expected.rsplit('\\',1)[-1]!=_context['desktop']:
            raise RuntimeError('测试桌面入口不能从其他线程重复初始化')
        return
    if os.name!='nt':raise RuntimeError('独立桌面自动化只支持 Windows')
    station,name=expected.rsplit('\\',1)
    if station.casefold()!='winsta0' or not name.startswith(('CodexDownloaderQuiet_','CodexDownloader079_')):
        raise RuntimeError('测试桌面名称无效')
    directory=Path(os.environ['LOCAL_MEDIA_DATA']).resolve()
    proof=Path(os.environ['DOWNLOADER_TEST_PROOF']).resolve()
    if proof.parent!=directory or proof.name!='自动化桌面.json':
        raise RuntimeError('测试证明文件不在隔离资料目录中')
    directory.mkdir(parents=True,exist_ok=True)
    u=ctypes.WinDLL('user32',use_last_error=True);k=ctypes.WinDLL('kernel32',use_last_error=True)
    u.OpenDesktopW.argtypes=[wt.LPCWSTR,wt.DWORD,wt.BOOL,wt.DWORD];u.OpenDesktopW.restype=wt.HANDLE
    u.OpenInputDesktop.argtypes=[wt.DWORD,wt.BOOL,wt.DWORD];u.OpenInputDesktop.restype=wt.HANDLE
    u.CloseDesktop.argtypes=[wt.HANDLE];u.CloseDesktop.restype=wt.BOOL
    u.SetThreadDesktop.argtypes=[wt.HANDLE];u.SetThreadDesktop.restype=wt.BOOL
    u.GetUserObjectInformationW.argtypes=[wt.HANDLE,ctypes.c_int,wt.LPVOID,wt.DWORD,ctypes.POINTER(wt.DWORD)]
    u.GetUserObjectInformationW.restype=wt.BOOL
    u.GetThreadDesktop.argtypes=[wt.DWORD];u.GetThreadDesktop.restype=wt.HANDLE
    k.GetCurrentThreadId.restype=wt.DWORD
    def obj(handle):
        if not handle:raise ctypes.WinError(ctypes.get_last_error())
        size=wt.DWORD();u.GetUserObjectInformationW(handle,2,None,0,ctypes.byref(size))
        text=ctypes.create_unicode_buffer(size.value//2+1)
        if not u.GetUserObjectInformationW(handle,2,text,ctypes.sizeof(text),ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return text.value
    active=u.OpenInputDesktop(0,False,1)
    try:input_name=obj(active)
    finally:
        if active:u.CloseDesktop(active)
    if name.casefold()==input_name.casefold():raise RuntimeError('测试桌面不能是用户输入桌面')
    _handle=u.OpenDesktopW(name,0,False,0xff)
    if not _handle or not u.SetThreadDesktop(_handle):raise ctypes.WinError(ctypes.get_last_error())
    current=obj(u.GetThreadDesktop(k.GetCurrentThreadId()))
    if current!=name:raise RuntimeError('测试线程没有绑定到独立桌面')
    _context=dict(pid=os.getpid(),desktop=current,input_desktop=input_name,proof=str(proof),preparation_thread=k.GetCurrentThreadId(),file_urls=[],ready=False)
    _write()

def _write():
    if _context:
        path=Path(_context['proof'])
        temp=path.with_name(path.stem+'.'+str(os.getpid())+'.'+uuid.uuid4().hex+'.tmp')
        try:
            temp.write_text(json.dumps(_context,ensure_ascii=False,indent=2),'utf8')
            for attempt in range(21):
                try:
                    temp.replace(path)
                    break
                except OSError as exc:
                    if getattr(exc,'winerror',None) not in (5,32) or attempt==20:
                        raise
                    time.sleep(.05)
        finally:
            temp.unlink(missing_ok=True)

def install_url_capture(app):
    """系统默认应用的路由在测试中记录并核对，避免打开用户桌面程序。"""
    global _receiver
    if not _context:return
    from PySide6.QtCore import QObject,Slot,QUrl
    from PySide6.QtGui import QDesktopServices
    class Receiver(QObject):
        @Slot(QUrl)
        def receive(self,url):
            _context['file_urls'].append(url.toLocalFile());_write()
    _receiver=Receiver(app)
    QDesktopServices.setUrlHandler('file',_receiver,'receive')

def confirm_window(window):
    if not _context:return
    u=ctypes.WinDLL('user32',use_last_error=True)
    u.GetWindowThreadProcessId.argtypes=[wt.HWND,ctypes.POINTER(wt.DWORD)]
    u.GetWindowThreadProcessId.restype=wt.DWORD
    pid=wt.DWORD();thread=u.GetWindowThreadProcessId(wt.HWND(int(window.winId())),ctypes.byref(pid))
    if pid.value!=os.getpid():raise RuntimeError('主窗口不属于本次测试进程')
    _context.update(ready=True,hwnd=int(window.winId()),thread=thread)
    _write()
