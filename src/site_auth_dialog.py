"""用户主动保存站点会话的界面；不读取已安装浏览器的资料。"""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QFileDialog, QMessageBox
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from common import AppError
from site_sessions import SITES, SiteSessions, domain_allowed
from ui_theme import button
from ui_dialogs import AdaptiveDialog as QDialog,AdaptiveMessageBox as QMessageBox,ActionRow,scroll_body

class SitePage(QWebEnginePage):
    def __init__(self, profile, site, parent):
        super().__init__(profile, parent); self.site = site
    def javaScriptConsoleMessage(self, *args): pass
    def createWindow(self, kind): return self
    def acceptNavigationRequest(self, url, kind, main):
        if not main: return True
        # 登录服务允许在页面内跳转，但地址始终显示；只收集选中站点 Cookie。
        return url.scheme() == 'https' or url.toString() == 'about:blank'

class SiteLogin(QDialog):
    def __init__(self, site, store, parent=None):
        super().__init__(parent); self.site = site; self.store = store; self.cookies = {}
        self.setWindowTitle(SITES[site][0] + ' · 保存本机会话'); self.preferred=(1060,760);self.dialog_minimum=(640,480)
        layout = QVBoxLayout(self)
        note = QLabel('在来源站点网页中完成访问或登录，再点击“保存本站会话”。本应用只保存所选站点的 Cookie。\n保存不代表登录已验证或所有视频都能下载；下载时仍按站点实际权限处理。')
        note.setWordWrap(True); layout.addWidget(note)
        self.address = QLabel(SITES[site][1]); self.address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); layout.addWidget(self.address)
        self.profile = QWebEngineProfile(self)
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        self.profile.setHttpAcceptLanguage('zh-CN,zh;q=0.9')
        self.profile.downloadRequested.connect(lambda item: item.cancel())
        self.view = QWebEngineView(self); self.page = SitePage(self.profile, site, self.view); self.view.setPage(self.page)
        self.page.permissionRequested.connect(lambda item: item.deny())
        self.view.urlChanged.connect(lambda u: self.address.setText('当前页面：' + u.scheme() + '://' + u.host()))
        self.profile.cookieStore().cookieAdded.connect(self.add_cookie)
        self.profile.cookieStore().cookieRemoved.connect(self.remove_cookie)
        layout.addWidget(self.view, 1); self.status = QLabel('等待访问站点；如网页不兼容，可关闭后导入本站 Cookie 文件。'); self.status.setWordWrap(True); layout.addWidget(self.status)
        row = ActionRow(); row.addWidget(button('重新加载', self.view.reload)); row.addWidget(button('取消', self.reject)); row.addWidget(button('保存本站会话', self.save, True)); layout.addWidget(row)
        self.view.setUrl(QUrl(SITES[site][1]))
    def key(self, cookie): return (cookie.domain(), cookie.path(), bytes(cookie.name()))
    def add_cookie(self, cookie):
        if not domain_allowed(cookie.domain(), self.site): return
        self.cookies[self.key(cookie)] = {'domain': cookie.domain(), 'path': cookie.path() or '/',
             'name': bytes(cookie.name()).decode('utf-8', 'replace'), 'value': bytes(cookie.value()).decode('utf-8', 'replace'),
             'secure': cookie.isSecure(), 'expires': 0 if cookie.isSessionCookie() else cookie.expirationDate().toSecsSinceEpoch(),
             'domain_initial_dot': cookie.domain().startswith('.'), 'domain_specified': cookie.domain().startswith('.')}
    def remove_cookie(self, cookie): self.cookies.pop(self.key(cookie), None)
    def save(self):
        try: self.store.save(self.site, list(self.cookies.values()))
        except (AppError, OSError) as exc: self.status.setText(str(exc)); return
        self.accept()
    def dispose(self):
        self.view.stop(); self.cookies.clear()
        from shiboken6 import delete
        delete(self.view); delete(self.profile)

class SiteAuthDialog(QDialog):
    def __init__(self, directory=None, parent=None):
        super().__init__(parent); self.store = SiteSessions(directory)
        self.setWindowTitle('站点授权与会话'); self.preferred=(820,386);self.dialog_minimum=(500,360)
        root,layout=scroll_body(self)
        self.choice = QComboBox(); self.choice.setAccessibleName('授权站点')
        for key, site in SITES.items(): self.choice.addItem(site[0], key)
        layout.addWidget(QLabel('选择需要保存会话的来源站点')); layout.addWidget(self.choice)
        note = QLabel('公开视频优先尝试直接下载。站点要求登录或访问验证时，可在独立窗口操作，或导入自己导出的 Netscape 格式 Cookie 文件。\n会话按当前 Windows 用户加密保存，只发送给匹配的站点；过期或被撤销后需要更新。不会自动读取浏览器资料。')
        note.setWordWrap(True); layout.addWidget(note)
        self.status = QLabel(); self.status.setWordWrap(True); layout.addWidget(self.status)
        row = ActionRow(); row.addWidget(button('打开站点并保存会话', self.login, True)); row.addWidget(button('导入 Cookie 文件', self.import_file)); row.addWidget(button('清除本站会话', self.forget, ghost=True)); layout.addWidget(row)
        layout.addStretch();root.addWidget(button('完成',self.accept))
        self.choice.currentIndexChanged.connect(self.refresh); self.refresh()
    def refresh(self):
        try:
            count = len(self.store.load(self.choice.currentData()))
            self.status.setText(f'已保存 {count} 项有效期内的 Cookie，下载时检查实际访问权限。' if count else '尚未保存会话，或保存的 Cookie 已过期。')
        except AppError as exc: self.status.setText(exc.message)
    def login(self):
        dialog = SiteLogin(self.choice.currentData(), self.store, self)
        try: dialog.exec()
        finally: dialog.dispose(); dialog.deleteLater()
        self.refresh()
    def import_file(self):
        from app import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, '选择本站 Cookie 文件', '', 'Cookie 文件 (*.txt);;所有文件 (*)')
        if not path: return
        try: self.store.import_file(self.choice.currentData(), path)
        except (AppError, OSError) as exc: self.status.setText(str(exc)); return
        self.refresh()
    def forget(self):
        box = QMessageBox(self); box.setWindowTitle('清除本站会话'); box.setText('清除后，下次需要身份验证时须重新保存会话。不会删除账号或下载文件。')
        yes = box.addButton('清除', QMessageBox.ButtonRole.DestructiveRole); no = box.addButton('保留', QMessageBox.ButtonRole.RejectRole); box.setDefaultButton(no); box.exec()
        if box.clickedButton() == yes:
            try: self.store.forget(self.choice.currentData())
            except OSError: self.status.setText('清除失败，请检查本机数据目录权限。'); return
        self.refresh()
