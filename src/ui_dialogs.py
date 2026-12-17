"""桌面弹窗：按内容和所在屏幕适配，正文滚动、操作按钮可达。"""
from PySide6.QtCore import Qt,QSize,QTimer
from PySide6.QtWidgets import (QApplication,QDialog,QMessageBox,QWidget,QGridLayout,
    QVBoxLayout,QScrollArea,QSizePolicy)

def fit_dialog(dialog,preferred=(780,540),minimum=(480,280)):
    dialog.ensurePolished()
    parent=dialog.parentWidget()
    if parent is not None:parent=parent.window()
    screen=(parent.screen()if parent else dialog.screen())or QApplication.primaryScreen()
    area=screen.availableGeometry().adjusted(12,12,-12,-12)
    factor=max(1,min(1.6,dialog.fontMetrics().height()/18))
    mw=min(area.width(),int(minimum[0]*factor));mh=min(area.height(),int(minimum[1]*factor))
    dialog.setMinimumSize(max(1,mw),max(1,mh))
    hint=dialog.minimumSizeHint()
    width=min(area.width(),max(mw,int(preferred[0]*factor),hint.width()))
    height=min(area.height(),max(mh,int(preferred[1]*factor),hint.height()))
    dialog.resize(width,height)
    center=parent.frameGeometry().center()if parent else area.center()
    dialog.move(max(area.left(),min(center.x()-width//2,area.right()-width+1)),
                max(area.top(),min(center.y()-height//2,area.bottom()-height+1)))

class AdaptiveDialog(QDialog):
    def __init__(self,parent=None,preferred=(780,540),minimum=(480,280)):
        super().__init__(parent);self.preferred=preferred;self.dialog_minimum=minimum
        self.setSizeGripEnabled(True)
    def showEvent(self,event):
        fit_dialog(self,self.preferred,self.dialog_minimum)
        super().showEvent(event)

class AdaptiveMessageBox(QMessageBox):
    def showEvent(self,event):
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        super().showEvent(event)
        # 确认框按实际正文留白；不把短确认框放大到结果窗口尺寸。
        hint=self.sizeHint()
        fit_dialog(self,(max(440,hint.width()),max(180,hint.height())),(380,150))

class ActionRow(QWidget):
    """按钮按可用宽度换行；不让按钮长文案撑破小屏窗口。"""
    def __init__(self,parent=None):
        super().__init__(parent);self.buttons=[];self.columns=0
        self.grid=QGridLayout(self);self.grid.setContentsMargins(0,0,0,0);self.grid.setSpacing(8)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum)
    def count(self):return len(self.buttons)+1
    def addStretch(self,*_):pass
    def addWidget(self,widget,*_):self.insertWidget(len(self.buttons),widget)
    def insertWidget(self,index,widget,*_):
        self.buttons.insert(max(0,min(index,len(self.buttons))),widget);self.columns=0
        QTimer.singleShot(0,self.reflow)
    def reflow(self):
        if not self.buttons:return
        widths=[max(b.minimumSizeHint().width(),b.sizeHint().width())+4 for b in self.buttons]
        columns=len(widths)
        while columns>1 and sum(max(widths[i::columns]) for i in range(columns))+8*(columns-1)>self.width():
            columns-=1
        if columns==self.columns:return
        for b in self.buttons:self.grid.removeWidget(b)
        for i,b in enumerate(self.buttons):self.grid.addWidget(b,i//columns,1+i%columns)
        self.grid.setColumnStretch(0,1)
        self.columns=columns;self.grid.invalidate();self.updateGeometry()
    def resizeEvent(self,event):super().resizeEvent(event);self.reflow()

def scroll_body(dialog):
    root=QVBoxLayout(dialog);root.setContentsMargins(20,18,20,18);root.setSpacing(12)
    body=QWidget();layout=QVBoxLayout(body);layout.setContentsMargins(0,0,8,0);layout.setSpacing(12)
    scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(body)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    root.addWidget(scroll,1)
    return root,layout
