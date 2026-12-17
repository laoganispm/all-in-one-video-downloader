"""独立的腾讯官方登录窗口；网页缓存与未验证凭据不落盘。"""
import hashlib
from PySide6.QtCore import Qt, QUrl, QThread, Signal, QTimer
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,QApplication
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from wechat_auth import SessionStore, YuanbaoClient, accepted_cookie, ORIGIN, UA
from common import AppError
from ui_theme import button
from ui_dialogs import AdaptiveDialog as QDialog,ActionRow

class AuthCheck(QThread):
    completed = Signal(bool, str)
    def __init__(self, cookies, store, parent=None):
        super().__init__(parent)
        self.cookies, self.store = cookies, store
        self.verified_session = None
    def run(self):
        try:
            client = YuanbaoClient(self.cookies)
            user_id = client.verify()
            self.verified_session = (client.cookies, user_id)
            self.completed.emit(True, '授权已验证并加密保存在本机。')
        except AppError as exc:
            self.completed.emit(False, exc.message)
        except Exception:
            self.completed.emit(False, '保存授权失败，请检查本机数据目录后重试。')

class OfficialPage(QWebEnginePage):
    blocked = Signal(str)
    def acceptNavigationRequest(self, url, kind, is_main_frame):
        host = url.host().lower()
        official = any(host == domain or host.endswith('.' + domain)
                       for domain in ('tencent.com', 'qq.com', 'weixin.com'))
        if is_main_frame and (url.scheme() != 'https' or not official):
            if url.toString() != 'about:blank': self.blocked.emit('请在此窗口使用腾讯官方网页完成登录。')
            return url.toString() == 'about:blank'
        return True
    def createWindow(self, window_type):
        return self
    def javaScriptConsoleMessage(self, level, message, line, source):
        # 网页控制台可能含会话信息，不转储到应用诊断。
        pass

class YuanbaoLogin(QDialog):
    def __init__(self, directory=None, parent=None, initial_url=ORIGIN + '/'):
        super().__init__(parent)
        self.setWindowTitle('视频号授权 · 登录腾讯元宝')
        self.preferred=(1060,760);self.dialog_minimum=(680,480)
        self.store = SessionStore(directory); self.cookies = {}; self.worker = None
        self.checked = ''; self.closing = False; self.validated = False
        layout = QVBoxLayout(self); layout.setContentsMargins(18, 16, 18, 14); layout.setSpacing(10)
        note = QLabel('请在腾讯官方页面登录一次。授权只在本机加密保存，有效期内自动复用；失效时再登录。\n本应用不读取或保存账号密码，也不会连接付费解析服务。')
        note.setWordWrap(True); layout.addWidget(note)
        self.address = QLabel('官方登录页面：' + ORIGIN); self.address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); layout.addWidget(self.address)
        self.profile = QWebEngineProfile(self)
        self.profile.setHttpUserAgent(UA); self.profile.setHttpAcceptLanguage('zh-CN,zh;q=0.9')
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        self.profile.downloadRequested.connect(lambda download: download.cancel())
        self.view = QWebEngineView(self); self.page = OfficialPage(self.profile, self.view)
        self.view.setPage(self.page); self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, False)
        self.page.permissionRequested.connect(lambda permission: permission.deny())
        layout.addWidget(self.view, 1)
        self.status = QLabel('请点击网页中的“登录”，然后使用你自己的账号完成验证。'); self.status.setWordWrap(True); layout.addWidget(self.status)
        row = QHBoxLayout(); self.reload_button = button('重新加载页面',self.view.reload,symbol='refresh'); row.addWidget(self.reload_button); row.addStretch()
        self.cancel_button = button('暂不授权',self.reject); row.addWidget(self.cancel_button)
        self.check_button = button('已登录，检查授权',lambda: self.check(True),True); row.addWidget(self.check_button); layout.addLayout(row)
        self.timer = QTimer(self); self.timer.setSingleShot(True); self.timer.setInterval(1500); self.timer.timeout.connect(self.check)
        self.profile.cookieStore().cookieAdded.connect(self.cookie_added)
        self.profile.cookieStore().cookieRemoved.connect(self.cookie_removed)
        self.page.blocked.connect(self.status.setText)
        self.view.urlChanged.connect(lambda url: self.address.setText('当前官方页面：' + url.scheme() + '://' + url.host()))
        self.view.loadFinished.connect(self.loaded)
        self.view.setUrl(QUrl(initial_url))

    def loaded(self, ok):
        if not ok: self.status.setText('官方登录页面未加载完成，请检查网络后点击“重新加载页面”。')

    def cookie_added(self, cookie):
        name = bytes(cookie.name()).decode('ascii', 'ignore')
        if not accepted_cookie(name, cookie.domain()): return
        value = bytes(cookie.value()).decode('ascii', 'ignore')
        expires = cookie.expirationDate().toSecsSinceEpoch() if not cookie.isSessionCookie() else 0
        self.cookies[name] = {'value': value, 'expires': expires}
        if all(self.cookies.get(key, {}).get('value') for key in ('hy_user', 'hy_token')): self.timer.start()

    def cookie_removed(self, cookie):
        name = bytes(cookie.name()).decode('ascii', 'ignore')
        if accepted_cookie(name, cookie.domain()): self.cookies.pop(name, None)

    def check(self, force=False):
        if self.worker or self.closing: return
        if not all(self.cookies.get(key, {}).get('value') for key in ('hy_user', 'hy_token')):
            if force: self.status.setText('尚未检测到完整授权，请先在上方网页中登录腾讯元宝。')
            return
        fingerprint = hashlib.sha256(repr(self.cookies).encode()).hexdigest()
        if not force and fingerprint == self.checked: return
        self.checked = fingerprint; self.check_button.setEnabled(False); self.status.setText('正在向腾讯元宝验证授权，请稍候…')
        self.worker = AuthCheck({k: dict(v) for k,v in self.cookies.items()}, self.store, self)
        self.worker.completed.connect(self.checked_result); self.worker.finished.connect(self.check_finished); self.worker.start()

    def checked_result(self, ok, message):
        if self.closing:
            self.validated = False
            return
        if ok:
            try:self.store.save(*self.worker.verified_session)
            except (AppError,OSError):ok=False;message='无法保存授权，请检查本机数据目录后重试。'
        self.status.setText(message); self.validated = ok

    def check_finished(self):
        old = self.worker; self.worker = None
        if old: old.deleteLater()
        self.check_button.setEnabled(True)
        if self.validated: self.accept()
        elif self.closing: super().reject()

    def reject(self):
        self.timer.stop()
        if self.worker:
            self.closing = True; self.status.setText('正在结束本次授权检查，请稍候…'); return
        super().reject()

    def closeEvent(self, event):
        if self.worker: self.reject(); event.ignore()
        else: self.timer.stop(); event.accept()

    def dispose(self):
        # page 必须先于 profile 销毁。调用者仅在 exec 返回后调用。
        self.view.stop(); self.cookies.clear(); self.profile.cookieStore().deleteAllCookies()
        from shiboken6 import delete
        delete(self.view)
        delete(self.profile)
