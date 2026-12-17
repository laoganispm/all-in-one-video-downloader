"""同一数据目录只运行一个界面；再次启动激活已有窗口。"""
import hashlib
from pathlib import Path
from PySide6.QtCore import QLockFile,QThread
from PySide6.QtNetwork import QLocalServer,QLocalSocket

class InstanceGuard:
    def __init__(self,directory):
        self.directory=Path(directory).resolve();self.directory.mkdir(parents=True,exist_ok=True)
        self.name='XuanjiVideoDownloader-'+hashlib.sha256(str(self.directory).casefold().encode('utf-8')).hexdigest()[:20]
        self.lock=QLockFile(str(self.directory/'运行锁.lock'));self.lock.setStaleLockTime(0)
        self.server=None;self.window=None
    def acquire(self):
        return self.lock.tryLock(0)
    def activate_existing(self):
        for _ in range(3):
            socket=QLocalSocket();socket.connectToServer(self.name)
            if socket.waitForConnected(400):
                socket.write(b'activate');socket.waitForBytesWritten(400);socket.disconnectFromServer();return True
            QThread.msleep(150)
        return False
    def bind(self,window):
        self.window=window;QLocalServer.removeServer(self.name);self.server=QLocalServer(window)
        if not self.server.listen(self.name):return False
        self.server.newConnection.connect(self.on_connection);return True
    def on_connection(self):
        while self.server.hasPendingConnections():
            socket=self.server.nextPendingConnection();socket.disconnectFromServer();socket.deleteLater()
        if self.window.isMinimized():self.window.showNormal()
        else:self.window.show()
        self.window.raise_();self.window.activateWindow()
    def close(self):
        if self.server:self.server.close()
        self.lock.unlock()
