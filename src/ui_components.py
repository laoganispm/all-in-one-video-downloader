"""珊瑚界面的可复用展示组件；始终从真实任务记录取值。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QSizePolicy

class ElidedLabel(QLabel):
    """标题保留一行，完整文字可通过提示和可访问名称读取。"""
    def __init__(self,text='',parent=None):
        super().__init__(parent);self._full_text='';self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        self.setTextFormat(Qt.TextFormat.PlainText);self.setText(text)
    def setText(self,text):
        self._full_text=str(text);self.setToolTip(self._full_text);self.setAccessibleName(self._full_text);self._update_text()
    def _update_text(self):
        super().setText(self.fontMetrics().elidedText(self._full_text,Qt.TextElideMode.ElideRight,max(1,self.width())))
    def resizeEvent(self,event):
        super().resizeEvent(event);self._update_text()
    def changeEvent(self,event):
        super().changeEvent(event)
        if hasattr(self,'_full_text'):self._update_text()
