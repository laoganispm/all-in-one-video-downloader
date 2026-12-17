"""06 珊瑚轻快：集中颜色变量、统一描边图标与控件状态。"""
from pathlib import Path
from PySide6.QtCore import Qt, QSize, QByteArray
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QPushButton, QLabel, QFrame, QVBoxLayout, QComboBox, QSpinBox, QDoubleSpinBox
from common import ROOT

COLORS={'text':'#302b2a','muted':'#6e5d58','primary':'#b84032','success':'#176e51','warning':'#865400','danger':'#ad283d','border':'#9c857e','canvas':'#fff9f6','sidebar':'#fff0eb','selected':'#ffe0d6'}

STYLE = r''' 
QTabWidget::pane {border:0;background:transparent;} QTabBar::tab {background:#fff;border:1px solid @border;padding:9px 18px;margin-right:5px;border-radius:7px;} QTabBar::tab:selected {background:@selected;color:#872e24;} QTabBar::tab:focus {border:2px solid #076d89;}
QWidget {font-family:"Microsoft YaHei UI","Microsoft YaHei","Noto Sans SC";font-size:15px;color:@text;}
QMainWindow,QWidget#workspace,QDialog,QMessageBox {background:@canvas;}
QWidget#appSidebar {background:@sidebar;border-right:1px solid #efdad2;}
QLabel#brand {font-size:18px;font-weight:700;color:@text;}
QLabel#brandCaption,QLabel#navCaption,QLabel#sidebarFooter {font-size:13px;color:@muted;}
QListWidget#navigation {background:transparent;border:0;padding:0;outline:0;}
QListWidget#navigation::item {margin:1px 0;padding:0 9px;border-left:3px solid transparent;border-radius:9px;color:#5f4c46;}
QListWidget#navigation::item:selected {border-left:3px solid #983528;background:@selected;color:#872e24;font-weight:600;}
QListWidget#navigation::item:hover:!selected {background:#fae7df;}
QListWidget#navigation::item:focus {border:2px solid @primary;}
QLabel#title {font-size:26px;font-weight:700;color:@text;}
QLabel#subtitle,QLabel#hint {font-size:14px;color:@muted;}
QLabel#section {font-size:16px;font-weight:600;color:@text;}
QLabel#badge {font-size:13px;color:#176e51;background:#e9f5ee;border:1px solid #96bca8;border-radius:12px;padding:5px 10px;}
QLabel#badge[online="true"] {color:#8c3c2d;background:#ffede4;border-color:#cfa18c;}
QFrame#card,QFrame#outputPanel {background:#ffffff;border:1px solid #e8d9d3;border-radius:14px;}
QFrame#actionBar {background:@canvas;border:0;border-top:1px solid #e8d9d3;}
QLabel#fileEmptyTitle {font-size:15px;font-weight:500;color:@muted;}
QLabel#emptyTitle {font-size:20px;font-weight:600;color:@text;}
QLabel#feedback {font-size:14px;color:#665249;background:#f7eae3;border-radius:8px;padding:10px 12px;}
QLabel#feedback[tone="error"] {color:#ad283d;background:#fff0f1;}
QLabel#feedback[tone="success"] {color:#176e51;background:#e9f5ee;}
QFrame#card[dragging="true"] {border:2px solid @primary;background:#fff0eb;}
QLineEdit,QPlainTextEdit,QComboBox,QSpinBox,QDoubleSpinBox {background:#ffffff;border:1px solid @border;border-radius:8px;padding:8px 10px;selection-background-color:@selected;selection-color:#672a22;}
QLineEdit,QPlainTextEdit {placeholder-text-color:#625959;}
QLineEdit,QComboBox {min-height:24px;}
QLineEdit:hover,QPlainTextEdit:hover,QComboBox:hover,QSpinBox:hover,QDoubleSpinBox:hover {border-color:#70584e;}
QLineEdit:focus,QPlainTextEdit:focus,QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus {border:2px solid #076d89;}
QLineEdit[invalid="true"],QPlainTextEdit[invalid="true"] {border:2px solid #ad283d;background:#fffafb;}
QLineEdit:disabled,QComboBox:disabled,QSpinBox:disabled,QDoubleSpinBox:disabled {background:#f2efec;color:#857971;border-color:#d3c7c1;}
QComboBox {padding-right:34px;}
QComboBox::drop-down {subcontrol-origin:padding;subcontrol-position:top right;width:32px;border:0;}
QComboBox::down-arrow {image:url(__ASSETS__/chevron-down.svg);width:14px;height:14px;}
QComboBox QAbstractItemView {background:#ffffff;color:@text;border:1px solid @border;outline:0;selection-background-color:@selected;selection-color:#672a22;padding:4px;}
QComboBox QAbstractItemView::item {min-height:34px;padding:6px 10px;}
QSpinBox,QDoubleSpinBox {min-height:34px;padding-right:34px;}
QSpinBox::up-button,QDoubleSpinBox::up-button {subcontrol-origin:border;subcontrol-position:top right;width:32px;border-left:1px solid @border;border-top-right-radius:8px;}
QSpinBox::down-button,QDoubleSpinBox::down-button {subcontrol-origin:border;subcontrol-position:bottom right;width:32px;border-left:1px solid @border;border-bottom-right-radius:8px;}
QSpinBox::up-button:hover,QSpinBox::down-button:hover,QDoubleSpinBox::up-button:hover,QDoubleSpinBox::down-button:hover {background:@selected;}
QSpinBox::up-arrow,QDoubleSpinBox::up-arrow {image:url(__ASSETS__/chevron-up.svg);width:12px;height:12px;}
QSpinBox::down-arrow,QDoubleSpinBox::down-arrow {image:url(__ASSETS__/chevron-down.svg);width:12px;height:12px;}
QPushButton {background:#ffffff;border:1px solid @border;border-radius:8px;padding:8px 14px;min-height:24px;color:#514039;}
QPushButton:hover {background:#fff0e9;border-color:#b5654e;}
QPushButton:pressed {background:#fbd8ca;}
QPushButton:focus {border:2px solid #076d89;}
QPushButton:disabled {color:#8c7c73;background:#f2efec;border-color:#d3c7c1;}
QPushButton#primary {background:@primary;border-color:@primary;color:#ffffff;font-weight:600;}
QPushButton#primary:hover {background:#a6382b;border-color:#a6382b;}
QPushButton#primary:pressed {background:#8b2f23;}
QPushButton#primary:focus {border:3px solid #240c08;}
QPushButton#primary:disabled {background:#f0d5cb;border-color:#d3b2a6;color:#80645a;}
QPushButton#ghost {background:transparent;border:1px solid transparent;padding:7px 10px;}
QPushButton[activeTool="true"] {background:@selected;color:#872e24;border-color:#cfa18c;}
QPushButton#ghost:hover {background:#fbe7de;border-color:#cfa18c;}
QPushButton#ghost:focus {border:2px solid @primary;}
QPushButton#danger {color:#ad283d;}
QPushButton#danger:hover {background:#fff0f1;border-color:#ad283d;}
QPushButton#danger:disabled {color:#8c7c73;background:#f2efec;border-color:#d3c7c1;}
QPushButton#toolTab {border:1px solid #d5c1b8;background:#ffffff;padding:8px 10px;}
QPushButton#toolTab:checked {background:@selected;color:#872e24;border:1px solid @primary;font-weight:600;}
QPushButton#toolTab:focus {border:2px solid @primary;}
QCheckBox {spacing:9px;min-height:32px;}
QCheckBox::indicator {width:18px;height:18px;border:1px solid @border;border-radius:5px;background:#ffffff;}
QCheckBox::indicator:checked {background:@primary;border-color:@primary;image:url(__ASSETS__/check.svg);}
QCheckBox::indicator:focus {border:2px solid @primary;}
QCheckBox::indicator:disabled {background:#f2efec;border-color:#d3c7c1;}
QCheckBox:disabled {color:#8c7c73;}
QListWidget#files {background:#ffffff;border:0;outline:0;padding:0;}
QListWidget#files::item {padding:8px;border-bottom:1px solid #f2e8e2;border-radius:5px;}
QListWidget#files::item:selected {background:@selected;color:#672a22;}
QListWidget#mediaChoices {background:#ffffff;border:1px solid @border;border-radius:10px;padding:5px;}
QListWidget#mediaChoices::item {padding:7px 10px;margin:1px;border-radius:6px;}
QListWidget#mediaChoices::item:hover {background:#fff0e9;}
QListWidget#mediaChoices::item:focus {border:1px solid @primary;}
QListWidget#mediaChoices::indicator {width:17px;height:17px;margin-right:8px;}
QTableWidget {background:#ffffff;alternate-background-color:#fffaf7;border:1px solid #e8d9d3;border-radius:10px;gridline-color:#f2e8e2;selection-background-color:@selected;selection-color:#672a22;outline:0;}
QTableWidget::item {padding:8px;border-bottom:1px solid #f2e8e2;}
QTableWidget::item:selected {border-bottom:2px solid #983528;}
QTableWidget::item:focus {border:2px solid #076d89;}
QHeaderView::section {background:#f8eee8;border:0;border-bottom:1px solid #e8d9d3;padding:12px 8px;color:@muted;font-size:13px;font-weight:600;}
QProgressBar {border:0;border-radius:3px;background:#efdfd6;min-height:6px;max-height:6px;}
QProgressBar::chunk {background:@primary;border-radius:3px;}
QScrollArea {border:0;background:transparent;}
QScrollBar:vertical {background:transparent;width:16px;margin:0;}
QScrollBar::handle:vertical {background:@border;border-radius:6px;min-height:36px;margin:0 2px;}
QScrollBar::handle:vertical:hover {background:#70584e;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
QScrollBar:horizontal {background:transparent;height:16px;margin:0;}
QScrollBar::handle:horizontal {background:@border;border-radius:6px;min-width:36px;margin:2px 0;}
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {width:0;}
QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal {background:transparent;}
QToolTip {background:#47362f;color:#ffffff;border:0;border-radius:6px;padding:8px;font-size:13px;}
QMenu {background:#ffffff;border:1px solid @border;padding:5px;}
QMenu::item {padding:9px 24px;border-radius:5px;}
QMenu::item:selected {background:@selected;color:#672a22;}
QFileDialog QListView,QFileDialog QTreeView {background:#ffffff;color:@text;border:1px solid @border;selection-background-color:@selected;selection-color:#672a22;}
QLabel#previewImage {background:#f6eee9;border:1px solid @border;border-radius:10px;}
QLabel#previewImage[busy="true"] {color:@muted;}
QFrame#recentRow {background:#fffaf7;border:1px solid #efdfd6;border-radius:10px;}
'''.replace('__ASSETS__',(ROOT/'assets').as_posix())
for token,value in COLORS.items():STYLE=STYLE.replace('@'+token,value)

PATHS = {
 'tools':'<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><path d="M14 17.5h7m-3.5-3.5v7"/>',
 'download':'<path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/>',
 'convert':'<path d="M4 7h15m-4-4 4 4-4 4M20 17H5m4-4-4 4 4 4"/>',
 'edit':'<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="m8.5 7.5 12 12m-12-3 12-12M12 12l2-2"/>',
 'merge':'<path d="M5 3v4c0 3 7 2 7 6m7-10v4c0 3-7 2-7 6v8m-4-4 4 4 4-4"/>',
 'transcribe':'<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3m-4 0h8"/>',
 'checksum':'<path d="m12 3 8 3v6c0 4-4 7-8 9-4-2-8-5-8-9V6zM8 12l3 3 5-6"/>',
 'history':'<rect x="4" y="4" width="16" height="17" rx="3"/><path d="M8 2v4m8-4v4M8 10h8M8 14h8m-8 4h5"/>',
 'settings':'<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="8" cy="18" r="2"/>',
 'folder':'<path d="M3 7V5a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
 'file':'<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6M8 14h8m-8 4h5"/>',
 'plus':'<path d="M12 5v14M5 12h14"/>',
 'play':'<path d="m8 4 12 8-12 8z"/>',
 'search':'<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
 'clipboard':'<rect x="5" y="5" width="14" height="17" rx="2"/><rect x="9" y="2" width="6" height="5" rx="1"/><path d="M9 12h6m-6 4h6"/>',
 'copy':'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V3H3v13h5"/>',
 'close':'<path d="m6 6 12 12M6 18 18 6"/>',
 'check':'<path d="m5 12 4 4L19 6"/>',
 'info':'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v1"/>',
 'refresh':'<path d="M20 7v5h-5M4 17v-5h5M5 7a8 8 0 0 1 13-2l2 3M4 16l2 3a8 8 0 0 0 13-2"/>',
}

def icon(name, color='#73615a', size=24):
    svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24"><g fill="none" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">{PATHS.get(name,PATHS["file"])}</g></svg>'
    renderer=QSvgRenderer(QByteArray(svg.encode()))
    result=QIcon()
    for scale in (1,2,3):
        pixmap=QPixmap(size*scale,size*scale);pixmap.fill(Qt.GlobalColor.transparent)
        painter=QPainter(pixmap);renderer.render(painter);painter.end();pixmap.setDevicePixelRatio(scale);result.addPixmap(pixmap)
    return result

def button(text, callback=None, primary=False, symbol=None, ghost=False):
    result=QPushButton(text);result.setCursor(Qt.CursorShape.PointingHandCursor)
    # 文字按钮让 Qt 从当前 text 推导可访问名称，动态文案不会保留旧名称。
    result.setMinimumHeight(42)
    if primary:result.setObjectName('primary')
    elif ghost:result.setObjectName('ghost')
    if symbol:result.setIcon(icon(symbol,'#ffffff' if primary else '#73615a',18));result.setIconSize(QSize(18,18))
    if callback:result.clicked.connect(callback)
    return result

def label(text,object_name='',wrap=True):
    result=QLabel(text);result.setWordWrap(wrap);result.setTextFormat(Qt.TextFormat.PlainText)
    if object_name:result.setObjectName(object_name)
    return result

def card(title):
    frame=QFrame();frame.setObjectName('card');layout=QVBoxLayout(frame)
    layout.setContentsMargins(20,16,20,16);layout.setSpacing(12)
    if title:layout.addWidget(label(title,'section'))
    return frame,layout

def polish(widget):
    widget.style().unpolish(widget);widget.style().polish(widget);widget.update()

class SafeComboBox(QComboBox):
    """页面滚动经过下拉框时不意外修改参数。"""
    def wheelEvent(self,event):event.ignore()

class SafeSpinBox(QSpinBox):
    def wheelEvent(self,event):event.ignore()

class SafeDoubleSpinBox(QDoubleSpinBox):
    def wheelEvent(self,event):event.ignore()


def style_for(mode='standard'):
    import re
    style=STYLE
    if mode=='large':style=re.sub(r'font-size:(\d+)px',lambda m:f'font-size:{round(int(m[1])*1.18)}px',style)
    if mode=='contrast':
        for old,new in {'#6e5d58':'#42312a','#9c857e':'#624a3f','#e8d9d3':'#8c7063','#efdfd6':'#8c7063','#fff9f6':'#ffffff'}.items():style=style.replace(old,new)
    return style
