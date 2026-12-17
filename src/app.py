"""全能视频下载器：中文桌面应用入口。"""
from __future__ import annotations
import re
from urllib.parse import unquote
import sys, os, json, threading, traceback, time
from pathlib import Path
_CLI_FLAGS=('--anonymous-probe', '--diagnostics', '--douyu-sign', '--help', '--speech-worker', '--version', '--yuanbao-login', '-h')
if __name__=='__main__' and len(sys.argv)>1 and sys.argv[1].startswith('-') and sys.argv[1] not in _CLI_FLAGS:
    from diagnostics import command_line
    raise SystemExit(command_line(sys.argv[1:]))
if __name__=='__main__' and len(sys.argv)>1 and sys.argv[1] in ('--version','--diagnostics','--help','-h'):
    from diagnostics import command_line
    raise SystemExit(command_line(sys.argv[1:]))
if '--speech-worker' in sys.argv:
    from speech_worker import main as run_speech_worker
    raise SystemExit(run_speech_worker(sys.argv[sys.argv.index('--speech-worker')+1:]))
import test_desktop
test_desktop.prepare()
from PySide6.QtCore import Qt, QThread, Signal, QTimer, QLocale, QTranslator, QLibraryInfo, QUrl, QSize, QEvent, QByteArray, QSignalBlocker
from PySide6.QtGui import QFont, QFontDatabase, QDesktopServices, QIcon, QColor, QShortcut, QKeySequence, QPalette, QPixmap
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,
    QFormLayout,QLabel,QPushButton,QMenu,QListWidget,QListWidgetItem,QStackedWidget,QScrollArea,QFrame,
    QLineEdit,QPlainTextEdit,QComboBox,QCheckBox,QSpinBox,QDoubleSpinBox,QFileDialog,QMessageBox,
    QProgressBar,QTableWidget,QTableWidgetItem,QHeaderView,QDialog,QDialogButtonBox,QAbstractItemView,QFileIconProvider,QTreeView,QSizePolicy,QStyle,QAbstractSpinBox)
from common import APP_NAME,APP_VERSION,APP_PUBLISHER,ROOT,AppError,Cancelled,TaskContext,tool_path
from storage import Store
from ui_workflows import extract_links,task_errors,retry_parameters,TranscriptDialog,ResultDialog
from ui_components import ElidedLabel
from workspace_ux import WorkspaceUX,fold_card
from ui_dialogs import AdaptiveMessageBox as QMessageBox

PAGE_KEYS=('download','convert','edit','merge','transcribe','checksum','history','settings')
PAGE_TITLES=('视频下载','格式转换','视频编辑','轨道合并','语音转文字','文件校验','任务记录','设置')
NAV_ITEMS=(('下载','download',0),('任务记录','history',6),('格式转换','convert',1),('视频编辑','edit',2),('轨道合并','merge',3),('语音转文字','transcribe',4),('文件校验','checksum',5),('设置','settings',7))

KINDS={'download':'媒体下载','inspect':'链接解析','convert':'格式转换','edit':'视频编辑','merge':'轨道合并','transcribe':'语音转文字','checksum':'文件校验','remux_hash':'生成媒体副本'}
STATES={'queued':'等待中','running':'处理中','done':'已完成','partial':'部分完成','failed':'失败','cancelled':'已取消','interrupted':'已中断'}

from ui_theme import (STYLE, COLORS, button, label, card, icon, polish,style_for,
    SafeComboBox as QComboBox, SafeSpinBox as QSpinBox, SafeDoubleSpinBox as QDoubleSpinBox)

QtFileDialog=QFileDialog

class ChineseFileIconProvider(QFileIconProvider):
    def type(self,info):
        if info.isDir():return '文件夹'
        ext=info.suffix().lower()
        if ext in ('mp4','mkv','webm','mov','avi','m4v'):return '视频文件'
        if ext in ('mp3','wav','flac','m4a','aac','ogg'):return '音频文件'
        if ext in ('png','jpg','jpeg','webp','bmp','gif'):return '图片文件'
        if ext in ('srt','vtt','ass','ssa'):return '字幕文件'
        return ext.upper()+' 文件' if ext else '文件'

class QFileDialog(QtFileDialog):
    """文件选择器统一使用中文类型，避免系统 MIME 描述回退到英文。"""
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.setOption(self.Option.DontUseNativeDialog)
        self._chinese_provider=ChineseFileIconProvider();self.setIconProvider(self._chinese_provider);self.setMinimumSize(480,260)
        self.fit_file_dialog()
    def fit_file_dialog(self):
        # parent可能只是“选择文件”的一行控件，不能按该行高度压缩对话框。
        from ui_dialogs import fit_dialog
        fit_dialog(self,(960,640),(560,360))
    def showEvent(self,event):
        super().showEvent(event);self.fit_file_dialog()
        for view in self.findChildren(QTreeView):
            if view.objectName()=='treeView':
                view.setColumnHidden(2,self.width()<780);view.setColumnHidden(3,self.width()<680)
                view.header().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
                for column,width in enumerate((0,90,120,160)):
                    if column:view.header().resizeSection(column,width)
    @classmethod
    def getOpenFileNames(cls,parent=None,caption='',directory='',filter='所有文件 (*)',**kwargs):
        dlg=cls(parent,caption,directory,filter);dlg.setFileMode(cls.FileMode.ExistingFiles)
        return (dlg.selectedFiles(),dlg.selectedNameFilter()) if dlg.exec()==QDialog.DialogCode.Accepted else ([],filter)
    @classmethod
    def getOpenFileName(cls,parent=None,caption='',directory='',filter='所有文件 (*)',**kwargs):
        dlg=cls(parent,caption,directory,filter);dlg.setFileMode(cls.FileMode.ExistingFile)
        return (dlg.selectedFiles()[0],dlg.selectedNameFilter()) if dlg.exec()==QDialog.DialogCode.Accepted and dlg.selectedFiles() else ('',filter)
    @classmethod
    def getExistingDirectory(cls,parent=None,caption='',directory='',**kwargs):
        dlg=cls(parent,caption,directory);dlg.setFileMode(cls.FileMode.Directory);dlg.setOption(cls.Option.ShowDirsOnly)
        return dlg.selectedFiles()[0] if dlg.exec()==QDialog.DialogCode.Accepted and dlg.selectedFiles() else ''

def dialog_options():return QFileDialog.Option.DontUseNativeDialog

def select_file(parent,title='选择文件',filter='所有文件 (*)'):
    return QFileDialog.getOpenFileName(parent,title,'',filter,options=dialog_options())[0]

class Files(QFrame):
    changed=Signal()
    def __init__(self,title='输入文件',parent=None,extensions=None):
        super().__init__(parent);self.setObjectName('card');self.setAcceptDrops(True)
        self.extensions=set(extensions or []);self.filter='所有文件 (*)'
        if self.extensions:self.filter='支持的文件 ('+' '.join('*'+x for x in sorted(self.extensions))+');;所有文件 (*)'
        layout=QVBoxLayout(self);layout.setContentsMargins(18,16,18,14);layout.setSpacing(8)
        row=QHBoxLayout();row.addWidget(label(title,'section'));self.count_label=label('尚未添加','hint');row.addWidget(self.count_label);row.addStretch()
        action={'附加音频':'添加音频','附加字幕':'添加字幕'}.get(title,'添加文件')
        self.add_button=button(action,self.choose,symbol='plus');row.addWidget(self.add_button);layout.addLayout(row)
        self.stack=QStackedWidget();self.stack.setMinimumHeight(48);self.stack.setMaximumHeight(126)
        empty=QWidget();e=QVBoxLayout(empty);e.setSpacing(5);e.setContentsMargins(8,8,8,8)
        title_label=label(f'把文件拖到这里，或点击“{action}”','fileEmptyTitle');title_label.setAlignment(Qt.AlignmentFlag.AlignCenter);e.addStretch();e.addWidget(title_label)
        e.addStretch();self.stack.addWidget(empty)
        self.list=QListWidget();self.list.setObjectName('files');self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setAccessibleName(title+'列表');self.stack.addWidget(self.list);layout.addWidget(self.stack)
        row=QHBoxLayout();self.message=label('','hint');row.addWidget(self.message,1)
        self.remove_button=button('移除选中',self.remove_selected,ghost=True);self.clear_button=button('清空列表',self.list.clear,ghost=True)
        self.remove_button.setToolTip('仅从当前列表移除，不删除磁盘文件。');self.clear_button.setToolTip('仅清空当前列表，不删除磁盘文件。')
        row.addWidget(self.remove_button);row.addWidget(self.clear_button);layout.addLayout(row)
        self.list.itemSelectionChanged.connect(self.update_state)
        self.list.model().rowsInserted.connect(self.update_state);self.list.model().rowsRemoved.connect(self.update_state)
        self.list.model().modelReset.connect(self.update_state)
        self.delete_shortcut=QShortcut(QKeySequence('Delete'),self.list);self.delete_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut);self.delete_shortcut.activated.connect(self.remove_selected)
        self.update_state()
    def choose(self):
        paths,_=QFileDialog.getOpenFileNames(self,'选择要处理的文件','',self.filter);self.add(paths)
    def add(self,paths):
        existing={str(Path(x).resolve()).casefold() for x in self.paths()};rejected=duplicate=0
        for path in paths:
            p=Path(path).expanduser();key=str(p.resolve()).casefold()
            if not p.is_file() or (self.extensions and p.suffix.lower() not in self.extensions):rejected+=1;continue
            if key in existing:duplicate+=1;continue
            size=p.stat().st_size;unit=f'{size/1048576:.1f} MB' if size>=1048576 else f'{size/1024:.1f} KB'
            item=QListWidgetItem(icon('file'),p.name+'  ·  '+unit);item.setData(Qt.ItemDataRole.UserRole,str(p.resolve()));item.setToolTip(str(p.resolve()));self.list.addItem(item);existing.add(key)
        parts=[]
        if duplicate:parts.append(f'已忽略 {duplicate} 个重复文件')
        if rejected:parts.append(f'{rejected} 项不是支持的本地文件')
        self.message.setText('；'.join(parts));self.update_state()
    def update_state(self,*_):
        count=self.list.count();self.count_label.setText(f'已添加 {count} 个' if count else '尚未添加')
        if not count and QApplication.focusWidget()in(self.remove_button,self.clear_button,self.list):self.add_button.setFocus()
        self.stack.setMaximumHeight(60 if count<=1 else min(168,14+count*48))
        self.stack.setCurrentIndex(1 if count else 0);self.remove_button.setEnabled(bool(self.list.selectedItems()));self.clear_button.setEnabled(bool(count));self.remove_button.setVisible(bool(count));self.clear_button.setVisible(bool(count));self.message.setVisible(bool(self.message.text()));self.changed.emit()
    def paths(self):return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
    def remove_selected(self):
        for item in self.list.selectedItems():self.list.takeItem(self.list.row(item))
    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction();self.setProperty('dragging',True);polish(self)
    def dragLeaveEvent(self,event):self.setProperty('dragging',False);polish(self)
    def dropEvent(self,event):
        self.add([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]);self.setProperty('dragging',False);polish(self);event.acceptProposedAction()

class PathEdit(QLineEdit):
    def __init__(self,directory=False):
        super().__init__();self.directory=directory;self.setAcceptDrops(True);self.setClearButtonEnabled(True)
    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):event.acceptProposedAction()
        else:super().dragEnterEvent(event)
    def dropEvent(self,event):
        urls=[u for u in event.mimeData().urls() if u.isLocalFile()]
        if urls:self.setText(urls[0].toLocalFile());event.acceptProposedAction()
        else:super().dropEvent(event)

def path_row(title='选择文件',directory=False):
    row=QWidget();layout=QHBoxLayout(row);layout.setContentsMargins(0,0,0,0);edit=PathEdit(directory);edit.setPlaceholderText('请选择本地文件' if not directory else '请选择文件夹')
    def choose():
        patterns='*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.ts *.mpg *.mpeg *.m2v *.mts *.m2ts *.flv *.mp3 *.wav *.flac *.m4a *.ogg *.aac *.opus'
        if '图片' in title:patterns='*.png *.jpg *.jpeg *.webp *.bmp'
        elif '滤镜' in title:patterns='*.cube'
        elif '视频' in title:patterns='*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.ts *.mpg *.mpeg *.m2v *.mts *.m2ts *.flv'
        value=QFileDialog.getExistingDirectory(row,title,edit.text(),options=dialog_options()) if directory else select_file(row,title,'支持的文件 ('+patterns+');;所有文件 (*)')
        if value:edit.setText(value)
    layout.addWidget(edit,1);pick=button('选择文件夹' if directory else '选择文件',choose,symbol='folder');pick.setAccessibleName(title);layout.addWidget(pick);edit.setAccessibleName(title.removeprefix('选择')+'路径');return row,edit

def spin(value=0,minimum=0,maximum=86400,decimals=2):
    s=QDoubleSpinBox();s.setDecimals(decimals);s.setRange(minimum,maximum);s.setValue(value);s.setMinimumWidth(110);return s

class Worker(QThread):
    progress=Signal(float,str);result=Signal(dict);error=Signal(str,str,bool)
    def __init__(self,kind,params):
        super().__init__();self.kind=kind;self.params=params;self.cancel=threading.Event()
    def run(self):
        ctx=TaskContext(self.params['output_dir'],self.progress.emit,self.cancel)
        try:
            from engine import run_job
            result=run_job(self.kind,self.params,ctx)
            if self.cancel.is_set() and result.get('outputs'):
                result.update(cancelled=True,partial=True,summary='任务已结束，保留已生成的完整输出。')
            if ctx.diagnostics:result['diagnostics']='\n'.join(ctx.diagnostics)[-18000:]
            self.result.emit(result)
        except Cancelled as exc:
            if exc.result:self.result.emit(exc.result)
            else:self.error.emit(exc.message,exc.detail,True)
        except AppError as exc:
            detail=exc.detail
            if ctx.diagnostics:detail+='\n\n解析日志：\n'+'\n'.join(ctx.diagnostics)[-12000:]
            self.error.emit(exc.message,detail,False)
        except OSError as exc:
            from common import filesystem_error
            error=filesystem_error(exc);self.error.emit(error.message,error.detail,False)
        except Exception as exc:self.error.emit('处理失败，请查看技术详情',traceback.format_exc(),False)

class Window(WorkspaceUX,QMainWindow):
    def __init__(self,data_dir=None):
        super().__init__();self.store=Store(data_dir);self.worker=None;self.active_id=None;self.queue=[];self.closing=False;self.last_progress=0
        self._page_meta=[];self._action_rows={};self._action_hints={};self._start_buttons=[];self.last_job_id=None;self._history_signature=None
        self._ready=False;self._recent_signature=None;self.preview_worker=None;self.convert_info_worker=None;self.media_metadata={};self.convert_metadata={};self._history_page=0;self._history_size=50;self._restoring=False
        QApplication.instance().setStyleSheet(style_for(self.store.get('ui_mode','standard')))
        self.setWindowTitle(APP_NAME);self.setWindowIcon(QIcon(str(ROOT/'assets/app.ico')))
        available=QApplication.primaryScreen().availableGeometry();self.setMinimumSize(min(900,max(660,available.width()-24)),min(620,max(340,available.height()-40)));self.resize(min(1240,available.width()-40),min(840,available.height()-48))
        central=QWidget();self.setCentralWidget(central);root=QHBoxLayout(central);root.setContentsMargins(0,0,0,0);root.setSpacing(0)
        self.sidebar=QWidget();self.sidebar.setObjectName('appSidebar');self.sidebar.setFixedWidth(232)
        left=QVBoxLayout(self.sidebar);left.setContentsMargins(16,24,16,20);left.setSpacing(16)
        brand_row=QHBoxLayout();brand_row.setSpacing(9);brand_icon=QLabel();brand_icon.setFixedSize(32,32)
        app_icon=QIcon(str(ROOT/'assets/app.ico'));brand_icon.setPixmap((app_icon if not app_icon.isNull() else icon('download',COLORS['primary'],32)).pixmap(32,32));brand_row.addWidget(brand_icon)
        self.brand=label(APP_NAME,'brand',False);self.brand.setAccessibleName(APP_NAME);brand_row.addWidget(self.brand);brand_row.addStretch();left.addLayout(brand_row)
        self.navigation=QListWidget();self.navigation.setObjectName('navigation');self.navigation.setIconSize(QSize(20,20));self.navigation.setSpacing(1);self.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for title,key,page in NAV_ITEMS:
            item=QListWidgetItem(icon(key,COLORS['primary'],18),title);item.setData(Qt.ItemDataRole.UserRole,page)
            item.setSizeHint(QSize(160,44))
            item.setToolTip(f'{PAGE_TITLES[page]}（Alt+{page+1}）')
            item.setData(Qt.ItemDataRole.AccessibleTextRole,title)
            self.navigation.addItem(item)
        from workspace_ux import NavBadge
        self.navigation.setItemDelegate(NavBadge(self.navigation))
        self.navigation.setAccessibleName('主导航');self.nav_caption=label('','navCaption',False);self.nav_caption.hide();left.addWidget(self.navigation,1)
        self.sidebar_footer=label(APP_PUBLISHER+'   ·   '+APP_VERSION,'sidebarFooter');left.addWidget(self.sidebar_footer);root.addWidget(self.sidebar)
        work=QWidget();work.setObjectName('workspace');right=QVBoxLayout(work);right.setContentsMargins(24,24,24,16);self.workspace_layout=right;right.setSpacing(12);root.addWidget(work,1)
        header=QHBoxLayout();titles=QVBoxLayout();titles.setSpacing(5);self.page_title=label('下载工作台','title',False);self.page_subtitle=label('','subtitle');titles.addWidget(self.page_title);titles.addWidget(self.page_subtitle);header.addLayout(titles,1)
        self.context_badge=label('需要联网','badge',False);header.addWidget(self.context_badge,0,Qt.AlignmentFlag.AlignTop)
        self.quick_history=button('任务中心',lambda:self.go_page(6),symbol='history',ghost=True);header.addWidget(self.quick_history,0,Qt.AlignmentFlag.AlignTop);right.addLayout(header)
        self.feedback=label('','feedback');self.feedback.setVisible(False);self.feedback.setAccessibleDescription('操作反馈');right.addWidget(self.feedback)
        self.pages=QStackedWidget();right.addWidget(self.pages,1)
        self.output_panel=QFrame();self.output_panel.setObjectName('outputPanel');out=QGridLayout(self.output_panel);out.setContentsMargins(14,10,12,10);out.setSpacing(10)
        self.output_caption=label('保存位置','hint',False);out.addWidget(self.output_caption,0,0);self.output_edit=PathEdit(True);self.output_edit.setText(self.store.get('output_dir',str(Path.home()/'Downloads'/APP_NAME)));self.output_edit.setObjectName('outputDirectory');self.output_edit.setAccessibleName('输出文件夹');self.output_edit.setToolTip('所有新任务的输出文件夹，可输入或拖入本地文件夹')
        out.addWidget(self.output_edit,0,1);out.setColumnStretch(1,1);self.choose_output_button=button('更改',self.choose_output,ghost=True);out.addWidget(self.choose_output_button,0,2);self.open_output_button=button('打开文件夹',self.open_output,symbol='folder',ghost=True);out.addWidget(self.open_output_button,0,3);right.addWidget(self.output_panel)
        self.action_host=QStackedWidget();right.addWidget(self.action_host)
        self.status_panel=QWidget();status_layout=QVBoxLayout(self.status_panel);status_layout.setContentsMargins(0,0,0,0);status_layout.setSpacing(6)
        status_row=QHBoxLayout();self.status=label('','hint');self.status.setMinimumWidth(0);self.status.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred);self.status.setMaximumHeight(40);status_row.addWidget(self.status,1)
        self.progress_text=label('','hint',False);status_row.addWidget(self.progress_text);self.result_button=button('查看结果',self.show_last_result,ghost=True);self.result_button.hide();status_row.addWidget(self.result_button)
        self.cancel_button=button('取消任务',self.cancel_current,ghost=True);self.cancel_button.setObjectName('danger');self.cancel_button.hide();self.cancel_button.setEnabled(False);status_row.addWidget(self.cancel_button);status_layout.addLayout(status_row)
        self.bar=QProgressBar();self.bar.setTextVisible(False);self.bar.hide();status_layout.addWidget(self.bar);right.addWidget(self.status_panel)
        self.make_download();self.make_convert();self.make_edit();self.make_merge();self.make_transcribe();self.make_checksum();self.make_history();self.make_settings()
        self.navigation.currentRowChanged.connect(self.main_navigation_changed);self.go_page(0)
        self.output_edit.editingFinished.connect(lambda:self.store.set('output_dir',self.output_edit.text().strip()));self.output_edit.textChanged.connect(lambda:self.output_edit.setToolTip(self.output_edit.text()))
        self.shortcuts=[]
        for index in range(8):
            shortcut=QShortcut(QKeySequence(f'Alt+{index+1}'),self);shortcut.activated.connect(lambda i=index:self.go_page(i));self.shortcuts.append(shortcut)
        shortcut=QShortcut(QKeySequence('Ctrl+Return'),self);shortcut.activated.connect(self.activate_primary);self.shortcuts.append(shortcut)
        self.configure_forms();self._ready=True;self.restore_workspace();self.refresh_history();self.adapt_layout()
        self.draft_timer=QTimer(self);self.draft_timer.setSingleShot(True);self.draft_timer.setInterval(650);self.draft_timer.timeout.connect(self.save_workspace)
        for control in self.findChildren((QLineEdit)):
            control.textChanged.connect(self.schedule_workspace_save)
        self.urls.textChanged.connect(self.schedule_workspace_save)
        for control in self.findChildren(QComboBox):control.currentIndexChanged.connect(self.schedule_workspace_save)
        for control in self.findChildren(QAbstractSpinBox):control.editingFinished.connect(self.schedule_workspace_save)
        for control in self.findChildren(QCheckBox):control.toggled.connect(self.schedule_workspace_save)
        for control in (self.convert_files,self.edit_files,self.merge_audio,self.merge_sub,self.checksum_files):control.changed.connect(self.schedule_workspace_save)
        self.setup_workspace_ux();self.urls.setFocus()
    def toggle_auth_panel(self):
        self._auth_expanded=not self._auth_expanded;self.update_download_state()
    def main_navigation_changed(self,index):
        if index>=0:
            page=self.navigation.item(index).data(Qt.ItemDataRole.UserRole)
            if page is not None:self.go_page(page)
    def go_page(self,page):
        index=PAGE_KEYS.index(page) if isinstance(page,str) else page
        if not 0<=index<len(PAGE_KEYS):return
        group=next(i for i,(_,_,page)in enumerate(NAV_ITEMS)if page==index)
        navigation_guard=QSignalBlocker(self.navigation);self.navigation.setCurrentRow(group)
        self.change_page(index)
    def adapt_layout(self):
        if not self._ready:return
        large=self.store.get('ui_mode','standard')=='large'
        self.sidebar.setFixedWidth(248 if large else 216)
        low=self.height()<550
        left=self.sidebar.layout()
        left.setContentsMargins(14,10 if low else 22,14,10 if low else 16)
        left.setSpacing(8 if low else 14);self.sidebar_footer.setVisible(self.height()>=405)
        left.activate()
        self.fit_nav()
        QTimer.singleShot(0,self,self.fit_nav)
        if hasattr(self,'workspace_layout'):self.adapt_small_workspace()
        if hasattr(self,'edit_preview_side'):self.adapt_edit_preview()
        if hasattr(self,'attachments'):self.attachments.setDirection(QHBoxLayout.Direction.TopToBottom if self.width()-self.sidebar.width()<750 else QHBoxLayout.Direction.LeftToRight)
    def fit_nav(self):
        nav=self.navigation
        height=min(48 if self.sidebar.width()>220 else 44,max(32,nav.viewport().height()//nav.count()-2))
        for row in range(nav.count()):
            size=QSize(160,height)
            if nav.item(row).sizeHint()!=size:nav.item(row).setSizeHint(size)
        self.set_history_columns()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.set_history_columns()
        if getattr(self,'_ready',False):self.adapt_layout()
    def schedule_workspace_save(self,*_):
        self.clear_form_error()
        self.clear_completed_marker_for_sender()
        self.clear_finished_status()
        self.mark_preview_stale()
        if not self._restoring and hasattr(self,'draft_timer'):self.draft_timer.start()
    def clear_form_error(self,force=False):
        if getattr(self,'_invalid_output',None) is not None and not force:
            if self.output_edit.text().strip()==self._invalid_output:return
            try:
                path=Path(self.output_edit.text().strip()).expanduser()
                if not self.output_edit.text().strip() or (path.exists() and not path.is_dir()):return
            except (ValueError,OSError):return
        self._invalid_output=None
        if getattr(self,'_form_error',False):
            self._form_error=False;self.feedback.hide()
            if not self.worker:self.status.clear();self.status.setToolTip('')
    def mark_preview_stale(self):
        if hasattr(self,'_preview_params') and self._preview_params!=self.edit_parameters():
            self.preview_image.hide();self.preview_state.setText('参数已修改，请点击“预览单帧”更新预览。')
    def workspace_fields(self):
        return ['urls','output_edit','download_mode','download_quality','playlist','playlist_limit','download_subtitles','advanced_toggle','publisher_page','replay_menu','replay_keywords','publisher_version','archive_version',
            'convert_format','trim_start','trim_end','speed','mute','silence','silence_seconds','mirror','edit_width','edit_height','lock_ratio',
            'brightness','watermark','opacity','intro','outro','lut','merge_video','keep_audio','merge_format','transcribe_file','transcribe_language']
    def save_workspace(self):
        if not self._ready or self._restoring:return
        data={}
        for name in self.workspace_fields():
            control=getattr(self,name)
            if isinstance(control,QPlainTextEdit):value=control.toPlainText()
            elif isinstance(control,QLineEdit):value=control.text()
            elif isinstance(control,QComboBox):value=control.currentData()
            elif isinstance(control,QAbstractSpinBox):value=control.value()
            elif isinstance(control,(QCheckBox,QPushButton)):value=control.isChecked()
            else:continue
            data[name]=value
        for name in ('convert_files','edit_files','merge_audio','merge_sub','checksum_files'):data[name]=getattr(self,name).paths()
        if self.store.get('remember_draft',True):self.store.set('workspace_draft',self.filter_saved_draft(data))
        self.store.set('window_geometry',bytes(self.saveGeometry().toBase64()).decode('ascii'))
    def restore_workspace(self):
        self._restoring=True;data=self.store.get('workspace_draft',{}) if self.store.get('remember_draft',True) else {};missing=[]
        for name in self.workspace_fields():
            if name not in data:continue
            c=getattr(self,name);value=data[name]
            if isinstance(c,QPlainTextEdit):c.setPlainText(str(value))
            elif isinstance(c,QLineEdit):c.setText(str(value))
            elif isinstance(c,QComboBox):
                index=c.findData(value)
                if index>=0:c.setCurrentIndex(index)
            elif isinstance(c,QAbstractSpinBox):c.setValue(value)
            elif isinstance(c,(QCheckBox,QPushButton)):c.setChecked(bool(value))
        for name in ('convert_files','edit_files','merge_audio','merge_sub','checksum_files'):
            values=data.get(name,[]);getattr(self,name).add([p for p in values if Path(p).is_file()]);missing.extend(p for p in values if not Path(p).is_file())
        geometry=self.store.get('window_geometry')
        if geometry:self.restoreGeometry(QByteArray.fromBase64(geometry.encode('ascii')))
        self._restoring=False
        if self.edit_files.paths():QTimer.singleShot(0,lambda:self.start_preview(False))
        if self.convert_files.paths():QTimer.singleShot(0,self.read_convert_info)
        if self.meaningful_draft(data):self.notify('已恢复上次未提交的输入与参数。'+(f' {len(missing)} 个文件已移动或删除，请重新添加。' if missing else ''))
    def change_ui_mode(self,*_):
        mode=self.ui_mode.currentData();self.store.set('ui_mode',mode);QApplication.instance().setStyleSheet(style_for(mode));self.adapt_layout();self.configure_forms();self.ux_palette()
    def reset_edit(self):
        self.trim_start.setValue(0);self.trim_end.setValue(0);self.speed.setValue(1);self.brightness.setValue(0);self.opacity.setValue(1)
        self.silence_seconds.setValue(1)
        for c in (self.mute,self.silence,self.mirror):c.setChecked(False)
        self.edit_width.setValue(0);self.edit_height.setValue(0);self.lock_ratio.setChecked(True)
        for c in (self.watermark,self.intro,self.outro,self.lut):c.clear()
        self.update_edit_summary();self.schedule_workspace_save()
    def dimension_changed(self,which):
        if self._restoring:return
        if self.lock_ratio.isChecked():
            other=self.edit_height if which=='width' else self.edit_width
            other.blockSignals(True);other.setValue(0);other.blockSignals(False)
        self.clear_form_error();self.mark_preview_stale();self.update_edit_summary()
    def update_edit_summary(self,*_):
        if not hasattr(self,'edit_summary'):return
        info=self.media_metadata
        if not info:self.edit_summary.setText('添加视频后显示时长、尺寸和预计输出；批量任务按同一组参数处理。');return
        width=self.edit_width.value();height=self.edit_height.value();ow=info.get('width',0);oh=info.get('height',0)
        if width and not height and ow:height=max(2,round(oh*width/ow/2)*2)
        elif height and not width and oh:width=max(2,round(ow*height/oh/2)*2)
        if not width and not height:width,height=ow,oh
        duration=info.get('duration',0);remaining=max(0,duration-self.trim_start.value()-self.trim_end.value())/self.speed.value()
        self.edit_summary.setText(f"当前：{Path(info['path']).name} · {duration:.2f} 秒 · {ow}×{oh} · {info['audio_tracks']} 条音轨\n主体预计：{remaining:.2f} 秒 · {width}×{height}（不含片头片尾、静音剪切）")
    def selected_edit_path(self):
        selected=self.edit_files.list.currentItem()
        return selected.data(Qt.ItemDataRole.UserRole) if selected else next(iter(self.edit_files.paths()),None)
    def start_preview(self,render=False):
        if self._restoring:return
        path=self.selected_edit_path();self.preview_card.setVisible(bool(path));self.adapt_edit_preview()
        if not path:self.media_metadata={};self.update_edit_summary();self.preview_image.hide();return
        signature=self.input_signature(path)
        if self.media_metadata.get('path')!=path or getattr(self,'_media_signature',None)!=signature:
            self.preview_image.hide();self.media_metadata={};self.update_edit_summary()
        elif not render and not self.preview_worker:
            self.update_edit_summary();return
        if self.preview_worker:
            self.preview_worker.cancel.set();self._next_preview=(path,render);return
        if render and not self.validate_edit_form():return
        from media_preview import PreviewWorker
        self._next_preview=None;worker=PreviewWorker(path,self.edit_parameters() if render else None,self);worker.source_signature=signature;self.preview_worker=worker
        self.preview_button.setEnabled(False);self.preview_state.setText('正在生成主体单帧预览…' if render else '正在读取本地媒体信息…')
        worker.ready.connect(self.preview_ready);worker.failed.connect(self.preview_state.setText);worker.finished.connect(self.preview_finished);worker.start()
    def preview_ready(self,result):
        if result['path']!=self.selected_edit_path():return
        self._media_signature=getattr(self.preview_worker,'source_signature',None)
        if self._media_signature!=self.input_signature(result['path']):
            self.preview_state.setText('文件已改变，请重新生成预览。');return
        self.media_metadata=result;self.update_edit_summary();self.preview_state.setText('单帧预览仅展示主体画面；声音、变速、片头片尾与静音剪切请以输出为准。')
        if 'image' in result:
            self._preview_params=result['preview_params']
            if self._preview_params!=self.edit_parameters():self.mark_preview_stale();return
            self.preview_image.setPixmap(QPixmap.fromImage(result['image']).scaled(640,220,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation));self.preview_image.show()
            QTimer.singleShot(0,lambda:self._page_meta[2]['scroll'].ensureWidgetVisible(self.preview_image,0,12) if self._page_meta[2]['scroll'].widget().isAncestorOf(self.preview_image) else None)
    def preview_finished(self):
        worker=self.preview_worker;self.preview_worker=None
        if worker:worker.deleteLater()
        self.preview_button.setEnabled(bool(self.edit_files.paths()));pending=getattr(self,'_next_preview',None)
        if self.closing:QTimer.singleShot(0,self.close)
        elif pending:QTimer.singleShot(0,lambda:self.start_preview(pending[1]))
    def known_silent_inputs(self,paths):
        return [p for p in paths if self.convert_metadata.get(p,{}).get('signature')==self.input_signature(p) and self.convert_metadata.get(p,{}).get('audio_tracks')==0]
    @staticmethod
    def input_signature(path):
        try:
            st=Path(path).stat();return (st.st_size,st.st_mtime_ns)
        except OSError:return None
    def update_convert_options(self,*_):
        paths=self.convert_files.paths();images={'.jpg','.jpeg','.png','.webp','.bmp','.gif','.tif','.tiff'};videos={'.mp4','.mkv','.mov','.avi','.webm','.m4v','.ts','.mpg','.mpeg','.m2v','.mts','.m2ts','.flv'};audio={'.mp3','.wav','.m4a','.aac','.flac','.ogg','.opus'}
        kinds={('image' if Path(p).suffix.lower() in images else 'video' if Path(p).suffix.lower() in videos else 'audio' if Path(p).suffix.lower() in audio else 'unknown') for p in paths}
        silent=self.known_silent_inputs(paths)
        allowed=[]
        for i in range(self.convert_format.count()):
            fmt=self.convert_format.itemData(i);valid=not paths or (fmt in ('png','jpeg','webp') and kinds=={'image'}) or (fmt in ('mp4','mkv','webm') and kinds=={'video'}) or (fmt in ('mp3','wav','flac','m4a') and kinds<={'audio','video'})
            if silent and fmt in ('mp3','wav','flac','m4a'):valid=False
            self.convert_format.model().item(i).setEnabled(valid)
            if valid:allowed.append(i)
        if allowed and self.convert_format.currentIndex() not in allowed:self.convert_format.setCurrentIndex(allowed[0])
        self._page_meta[1]['primary'].setEnabled(bool(paths) and bool(allowed))
        self.convert_hint.setVisible(bool(paths))
        self.convert_hint.setText('所选视频没有音轨，请选择视频格式；如需音频，请更换文件。' if silent else '图片与音视频请分开转换；当前文件类型没有共同输出格式。' if paths and not allowed else '添加文件后选择目标格式。' if not paths else '输出格式已按输入类型筛选；音频导出需要原文件含音轨。')
    def read_convert_info(self,*_):
        paths=self.convert_files.paths();selected=self.convert_files.list.currentItem()
        path=selected.data(Qt.ItemDataRole.UserRole) if selected else paths[0] if paths else None
        self._convert_info_path=path;self.convert_info.setVisible(bool(path))
        if self.convert_info_worker:
            if self.convert_info_worker.path!=path:self.convert_info_worker.cancel.set()
            return
        if not path:self.convert_info.setText('选中文件后显示真实媒体信息；不会上传文件。');return
        from media_preview import PreviewWorker
        signature=self.input_signature(path)
        worker=PreviewWorker(path,parent=self);self.convert_info_worker=worker;self.convert_info.setText('正在读取所选文件的媒体信息…')
        def ready(info):
            if info['path']!=self._convert_info_path:return
            if signature==self.input_signature(info['path']):
                self.convert_metadata[info['path']]=dict(info,signature=signature)
            self.update_convert_options()
            parts=[Path(info['path']).name]
            if info['width'] and info['height']:parts.append(f"{info['width']} × {info['height']}")
            if info['duration']:parts.append(f"{info['duration']:.2f} 秒")
            parts.append(f"{info['audio_tracks']} 条音轨");self.convert_info.setText(' · '.join(parts))
        def failed(message):
            if worker.path==self._convert_info_path:self.convert_info.setText(message+'；请检查文件，批量任务将逐项报告结果。')
        worker.ready.connect(ready);worker.failed.connect(failed);worker.finished.connect(self.convert_info_finished);worker.start()
    def convert_info_finished(self):
        previous=self.convert_info_worker;self.convert_info_worker=None
        if previous:previous.deleteLater()
        if self.closing:QTimer.singleShot(0,self.close)
        elif previous and (previous.path!=self._convert_info_path or previous.cancel.is_set()):QTimer.singleShot(0,self.read_convert_info)
    def history_filter_changed(self,*_):
        self._history_page=0;self.history_timer.start()
    def turn_history_page(self,delta):
        self._history_page+=delta;self.refresh_history()
    def download_parsed_job(self,job):
        self.go_page(0);self.urls.setPlainText('\n'.join(job['params'].get('urls',[])))
        self.download_mode.setCurrentIndex(self.download_mode.findData(job['params'].get('mode','video')))
        self.download_quality.setCurrentIndex(max(0,self.download_quality.findData(job['params'].get('quality','best'))));self.submit_download(False)
    def page(self,description):
        index=self.pages.count();container=QWidget();container.setObjectName('workspace');outer=QVBoxLayout(container);outer.setContentsMargins(0,0,0,0);outer.setSpacing(0)
        body=QWidget();body.setObjectName('workspace');v=QVBoxLayout(body);v.setContentsMargins(0,2,8,12);v.setSpacing(14)
        scroll=QScrollArea();scroll.setMinimumHeight(48);scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);scroll.setWidget(body);outer.addWidget(scroll,1)
        bar=QFrame();bar.setObjectName('actionBar');row=QHBoxLayout(bar);row.setContentsMargins(0,12,0,8);row.setSpacing(10)
        hint=label('结果另存，不覆盖原文件','hint');row.addWidget(hint,1);bar.hide();self.action_host.addWidget(bar)
        self._action_rows[id(v)]=(bar,row,index);self._action_hints[id(v)]=hint
        self._page_meta.append({'description':description,'scroll':scroll,'primary':None,'bar':bar});self.pages.addWidget(container);return v
    def action_row(self,layout,hint=None):
        bar,row,index=self._action_rows[id(layout)];bar.show()
        if hint is not None:self._action_hints[id(layout)].setText(hint)
        return row,index
    def configure_forms(self):
        for form in self.findChildren(QFormLayout):
            form.setHorizontalSpacing(18);form.setVerticalSpacing(12);form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            for i in range(form.rowCount()):
                field=form.itemAt(i,QFormLayout.ItemRole.FieldRole);caption=form.itemAt(i,QFormLayout.ItemRole.LabelRole)
                if caption and field and caption.widget() and field.widget():
                    caption.widget().setBuddy(field.widget())
                    if not field.widget().accessibleName():field.widget().setAccessibleName(caption.widget().text())
        for control in self.findChildren(QAbstractSpinBox):control.setKeyboardTracking(False);control.lineEdit().setTextMargins(8,0,0,0)
    def activate_primary(self):
        action=self._page_meta[self.pages.currentIndex()]['primary']
        if action and action.isEnabled():action.click()
    def notify(self,message,tone='info'):
        self.feedback.setText(message);self.feedback.setAccessibleName(message);self.feedback.setProperty('tone',tone);polish(self.feedback);self.feedback.show()
        from PySide6.QtGui import QAccessible,QAccessibleEvent
        QAccessible.updateAccessibility(QAccessibleEvent(self.feedback,QAccessible.Event.Alert))
    def show_last_result(self):
        if self.last_job_id:self.show_details(job_id=self.last_job_id)

    def select_job(self,job_id):
        for row in range(self.history.rowCount()):
            if self.history.item(row,0).data(Qt.ItemDataRole.UserRole)==job_id:
                self.history.selectRow(row);self.history.scrollToItem(self.history.item(row,0));return
    def change_page(self,index):
        if index<0:return
        self.clear_form_error(force=True)
        self.pages.setCurrentIndex(index);self.page_title.setText(PAGE_TITLES[index]);self.page_subtitle.setText(self._page_meta[index]['description']);self.page_subtitle.setVisible(bool(self.page_subtitle.text())and self.height()>=560);self.page_title.setToolTip(self.page_subtitle.text());self.feedback.hide()
        self.context_badge.setText('需要联网' if index==0 else ('本地记录' if index>=6 else '本地处理'));self.context_badge.setProperty('online',index==0);polish(self.context_badge)
        self.output_panel.setVisible(index<6)
        self.quick_history.hide();self.context_badge.hide()
        self.clear_finished_status()
        if self._ready:self.fix_tab_order()
        self.action_host.setCurrentIndex(index)
        for i,meta in enumerate(self._page_meta):
            meta['bar'].setVisible(i==index and index<7 and (i!=6 or bool(self.history.rowCount())))
            meta['bar'].setEnabled(i==index)
        self.action_host.setVisible(index<7)
        if index in (0,6):self.refresh_history()
        self.sync_action_height()
    def choose_output(self):
        p=QFileDialog.getExistingDirectory(self,'选择输出目录',self.output_edit.text(),options=dialog_options())
        if p:self.output_edit.setText(p);self.store.set('output_dir',p);self.notify('输出文件夹已更新','success')
    def open_output(self):
        raw=self.output_edit.text().strip()
        if not raw:return self.show_error('请先选择保存文件夹')
        p=Path(raw).expanduser()
        try:p.mkdir(parents=True,exist_ok=True);QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.resolve())))
        except OSError as exc:self.show_error('无法打开输出目录',str(exc))
    def show_error(self,message,detail='',*,output_error=False):
        self._invalid_output=self.output_edit.text().strip() if output_error else None
        self._form_error=True
        self.notify(message,'error');self.status.clear();self.status.setToolTip(detail or message)
        self.feedback.setToolTip(detail or '')
    def add_start(self,layout,text,callback,files=None):
        row,index=self.action_row(layout);action=button(text,callback,True,symbol='play');action.setToolTip(text+'（Ctrl+Enter）');row.addWidget(action);self._page_meta[index]['primary']=action
        if files:
            def update():
                count=len(files.paths());action.setEnabled(count>0);self._action_hints[id(layout)].setText(f'已选择 {count} 个文件 · 结果另存' if count else '添加文件后即可开始')
            files.changed.connect(update);update()
        return action
    def fit_link_box(self):
        low=self.height()<550
        self.link_heading.setVisible(self.height()>=405)
        lines=min(3 if low else 5,self.urls.document().blockCount())
        base=52 if self.height()<405 else 58 if low else 64
        height=max(base,lines*self.urls.fontMetrics().lineSpacing()+32)
        if self.urls.height()!=height:self.urls.setFixedHeight(height)
    def make_download(self):
        v=self.page('')
        f,l=card('视频链接');self.link_heading=l.itemAt(0).widget();l.setContentsMargins(16,14,16,14);l.setSpacing(10);self.urls=QPlainTextEdit();self.urls.setObjectName('downloadUrls');self.urls.setAccessibleName('下载链接或分享文案');self.urls.setTabChangesFocus(True)
        self.urls.setPlaceholderText('粘贴视频链接或分享文案，多条链接可换行添加');self.urls.setFixedHeight(64);self.urls.textChanged.connect(self.fit_link_box);l.addWidget(self.urls)
        self.urls.setToolTip('可粘贴抖音作品链接、分享文案或网页弹窗链接。其他网站请粘贴单条作品网址，程序会自动匹配播放方式。')
        row=QHBoxLayout();self.paste_button=button('粘贴',self.paste_urls,symbol='clipboard',ghost=True);row.addWidget(self.paste_button);self.clear_urls=button('清空链接',self.urls.clear,ghost=True);self.clear_urls.setParent(self);self.clear_urls.hide()
        self.link_options_button=button('链接选项',ghost=True);self.link_options_button.setAccessibleName('链接选项');self.link_options_button.setToolTip('查看视频信息与可用画质，或管理链接')
        link_menu=QMenu(self.link_options_button);self.inspect_link_action=link_menu.addAction('查看视频信息');self.inspect_link_action.setToolTip('先查看来源已标注的画质和视频时长，再选择下载档位');self.inspect_link_action.triggered.connect(lambda:self.inspect_button.click())
        self.clear_link_action=link_menu.addAction('清空链接');self.clear_link_action.triggered.connect(self.urls.clear)
        self.link_options_button.setMenu(link_menu);self.link_options_button.hide();row.addWidget(self.link_options_button)
        auth_manage=button('视频号授权',self.toggle_auth_panel,ghost=True);auth_manage.setToolTip('视频号使用腾讯元宝授权。');auth_manage.hide();row.addStretch();self.url_count=label('等待添加链接','hint');row.addWidget(self.url_count);l.addLayout(row)
        self.intl_verge=QCheckBox('仅国际版使用 Clash Verge 当前海外出口')
        self.intl_verge.setToolTip('只对 bilibili.tv 的单条公开视频生效。仅读取当前运行配置，在内存中复用所选节点，任务结束关闭临时内核。')
        self.intl_verge.hide();l.addWidget(self.intl_verge)
        self.replay_menu = QComboBox()
        self.replay_menu.setAccessibleName('房间中的投稿节目')
        self.replay_menu.hide();l.addWidget(self.replay_menu)
        self.replay_keywords=QLineEdit()
        self.replay_keywords.setAccessibleName('查找标注本房间的哔哩哔哩投稿')
        self.replay_keywords.setPlaceholderText('输入节目名或人物名，在哔哩哔哩查找本场录像')
        self.replay_keywords.setClearButtonEnabled(True)
        self.replay_keywords.hide();l.addWidget(self.replay_keywords)
        self._replay_menu_room = None
        from jiupai_editions import VERIFIED_POSTS
        from dawuhan_public import STORIES,story_url
        from PySide6.QtWidgets import QCompleter
        self.news_posts = QComboBox()
        self.news_posts.setAccessibleName('九派新闻往期报道，来源为大武汉或哔哩哔哩')
        self.news_posts.setEditable(True)
        self.news_posts.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.news_posts.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.news_posts.setMinimumContentsLength(12)
        self.news_posts.setMaxVisibleItems(8)
        for ident,(_,date,seconds,title) in STORIES.items():
            self.news_posts.addItem(f'大武汉  ·  {date}  ·  {title}',story_url(ident))
            self.news_posts.setItemData(self.news_posts.count()-1,title,Qt.ItemDataRole.ToolTipRole)
        for key,(date,seconds,title) in VERIFIED_POSTS.items():
            self.news_posts.addItem(f'哔哩哔哩  ·  {date}  ·  {title}',key)
            self.news_posts.setItemData(self.news_posts.count()-1, title, Qt.ItemDataRole.ToolTipRole)
        self.news_posts.setCurrentIndex(-1)
        self.news_posts.lineEdit().setClearButtonEnabled(True)
        self.news_posts.lineEdit().setPlaceholderText('输入关键词查找报道，或粘贴九派视频网址')
        self.news_posts.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.news_posts.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.news_posts.hide()
        self.news_catalog=button('大武汉在线选片',lambda:self.submit_download(True,dwh_listing=True),symbol='search')
        self.news_catalog.setToolTip('从大武汉视频栏目读取九派新闻署名报道，可一次勾选多条。')
        self.news_catalog.hide()
        news_row=QHBoxLayout()
        news_row.addWidget(self.news_posts,1);news_row.addWidget(self.news_catalog)
        l.addLayout(news_row)
        self._news_origin = None
        self.publisher_version = QCheckBox('使用作者的 YouTube 版本')
        self.publisher_version.setObjectName('publisherEdition')
        self.publisher_version.setToolTip('按作者项目中明确并列的发行地址，从 YouTube 下载同一作品。')
        self.publisher_version.hide();l.addWidget(self.publisher_version)
        self.archive_version = QCheckBox('使用互联网档案馆的公开存档')
        self.archive_version.setObjectName('archiveEdition')
        self.archive_version.setToolTip('按作品编号查询 archive.org 并核对公开录像。旧式 FLV 会在本机转为 MP4。')
        self.archive_version.hide();l.addWidget(self.archive_version)
        self._publisher_key = (None, None)
        self._replay_bvid = None
        self._edition_params = {}
        self.source_notice=label('','feedback');self.source_notice.setWordWrap(True);self.source_notice.hide();l.addWidget(self.source_notice)
        self.auth_panel=QWidget();auth_row=QHBoxLayout(self.auth_panel);auth_row.setContentsMargins(0,0,0,0);self.auth_status=label('','hint');auth_row.addWidget(self.auth_status,1)
        self.auth_login_button=button('登录元宝',self.open_yuanbao_login);auth_row.addWidget(self.auth_login_button)
        self.auth_forget_button=button('清除授权',self.forget_yuanbao,ghost=True);self.auth_forget_button.setToolTip('只清除本机授权；下次下载视频号需要重新登录。');auth_row.addWidget(self.auth_forget_button)
        self._auth_expanded=False;l.addWidget(self.auth_panel);v.addWidget(f)
        f,l=card('');header=QHBoxLayout();header.addWidget(label('保存内容','section'));header.addStretch();l.addLayout(header);self.download_mode=QComboBox()
        for title,value in [('视频','video'),('音频（MP3）','audio'),('原文件直链','original')]:self.download_mode.addItem(title,value)
        self.download_mode.setAccessibleName('保存内容');options_row=QHBoxLayout();self.download_options_row=options_row;options_row.addWidget(self.download_mode,1);l.addLayout(options_row)
        from download_policy import QUALITY_CHOICES
        self.download_quality=QComboBox();self.download_quality.setAccessibleName('下载清晰度')
        for title,value in QUALITY_CHOICES:self.download_quality.addItem(title,value)
        self.download_quality.setToolTip('清晰度从 144p 到 8K，按来源实际提供的格式选择，不放大画面。144p 和 240p 优先选择低码率音轨。')
        options_row.addWidget(self.download_quality,1)
        self.advanced_toggle=button('更多选项',ghost=True);self.advanced_toggle.setMinimumHeight(32);self.advanced_toggle.setCheckable(True);header.addWidget(self.advanced_toggle)
        self.download_advanced=QWidget();advanced=QVBoxLayout(self.download_advanced);advanced.setContentsMargins(0,0,0,0)
        self.network_route=QComboBox();self.network_route.setAccessibleName('网络连接方式')
        self.network_route.addItem('使用系统代理设置','system');self.network_route.addItem('直接连接（不使用系统代理）','direct')
        self.network_route.setCurrentIndex(max(0,self.network_route.findData(self.store.get('network_route','system'))))
        self.network_route.setToolTip('直连会绕过系统代理，目标站点可能看到本机公网出口地址。仅在代理连接失败时选择；不会绕过登录、付费或 DRM 限制。')
        self.network_route.currentIndexChanged.connect(lambda _=None: self.store.set('network_route',self.network_route.currentData()))
        self.network_route.currentIndexChanged.connect(self.update_download_options)
        self.intl_verge.toggled.connect(self.update_download_options)
        self.playlist=QCheckBox('下载播放列表');self.playlist_limit=QSpinBox();self.playlist_limit.setRange(1,500);self.playlist_limit.setValue(50);self.playlist_limit.setSuffix(' 项');self.playlist_limit.setFixedWidth(130)
        row=QHBoxLayout();row.addWidget(self.playlist);row.addStretch();self.playlist_limit_label=label('最多下载','hint',False);row.addWidget(self.playlist_limit_label);row.addWidget(self.playlist_limit);advanced.addLayout(row)
        self.wait_network=QCheckBox('网络中断时自动重试')
        self.wait_network.setChecked(self.store.get('wait_network','1')=='1')
        self.wait_network.toggled.connect(lambda on:self.store.set('wait_network','1' if on else '0'))
        self.wait_network.setToolTip('原文件直链遇到暂时性网络中断时最多重试两次。部分公开作品可额外等待最多 5 分钟，任务可取消。遇到登录、限流或地区限制时停止。')
        self.download_subtitles=QCheckBox('同时下载字幕');advanced.addWidget(self.download_subtitles)
        self.publisher_row = QWidget()
        author_layout = QVBoxLayout(self.publisher_row)
        author_layout.setContentsMargins(0,0,0,0)
        self.edition_label = label('作者项目或视频文件网址（选填）','hint')
        author_layout.addWidget(self.edition_label)
        self.publisher_page = QLineEdit()
        self.publisher_page.setAccessibleName('作者项目网址')
        self.publisher_page.setPlaceholderText('https://github.com/作者/项目')
        self.publisher_page.setToolTip('作者注明 YouTube 版本时填写项目主页。作者提供项目内视频文件时，粘贴该文件的 GitHub 页面地址。')
        author_layout.addWidget(self.publisher_page)
        self.publisher_row.hide();advanced.addWidget(self.publisher_row)
        self.options_note=label('','hint');self.options_note.hide();self.download_advanced.hide();l.addWidget(self.download_advanced)
        self.advanced_toggle.toggled.connect(self.download_advanced.setVisible);self.advanced_toggle.toggled.connect(self.update_download_options)
        v.addWidget(f);self.make_recent_tasks(v);v.addStretch();row,index=self.action_row(v)
        self.download_hint=self._action_hints[id(v)]
        row.removeWidget(self.download_hint)
        self.download_footer=QVBoxLayout()
        self.download_footer.setContentsMargins(0,0,0,0);self.download_footer.setSpacing(4)
        self.download_footer.addWidget(self.download_hint)
        row.insertLayout(0,self.download_footer,1)
        self.download_quality.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.download_quality.setMinimumContentsLength(4)
        self.download_quality.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self._quality_in_footer=False
        self._picker_job=None
        self.inspect_button=button('查看视频信息',lambda:self.submit_download(True),symbol='search');self.download_button=button('开始下载',lambda:self.submit_download(False),True,symbol='download');self.download_button.setToolTip('开始下载（Ctrl+Enter）')
        self.jiupai_button=button('从九派官方账号选片',lambda:self.submit_download(True,jiupai_listing=True),symbol='search')
        self.jiupai_button.setToolTip('查看九派新闻在腾讯新闻发布的近期视频，由你选择要保存的作品。')
        self.jiupai_button.hide()
        row.addWidget(self.jiupai_button)
        self.inspect_button.setParent(self);self.inspect_button.hide();row.addWidget(self.download_button);self._page_meta[index]['primary']=self.download_button
        self.urls.textChanged.connect(self.update_download_state);self.playlist.toggled.connect(self.update_download_options);self.download_subtitles.toggled.connect(self.update_download_options);self.playlist_limit.valueChanged.connect(self.update_download_options);self.download_mode.currentIndexChanged.connect(self.update_download_options);self.download_quality.currentIndexChanged.connect(self.update_download_options)
        self.publisher_version.toggled.connect(lambda on: self.choose_download_source(on, self.archive_version))
        self.archive_version.toggled.connect(lambda on: self.choose_download_source(on, self.publisher_version))
        self.replay_menu.currentIndexChanged.connect(self.select_replay_program)
        self.news_posts.editTextChanged.connect(self.update_download_options)
        self.replay_keywords.textChanged.connect(self.update_download_options)
        self.publisher_page.textChanged.connect(self.update_download_options)
        self.refresh_auth();self.update_download_state()

    def open_site_auth(self):
        from site_auth_dialog import SiteAuthDialog
        dialog=SiteAuthDialog(self.store.directory,self);dialog.exec();dialog.deleteLater()

    def make_recent_tasks(self,layout):
        frame,body=card('');heading=QHBoxLayout();heading.addWidget(label('最近任务','section'));heading.addStretch()
        body.addLayout(heading)
        self.recent_card=frame
        self.recent_empty=label('还没有任务。粘贴链接开始下载，或在本地工具中处理已有文件。','hint');body.addWidget(self.recent_empty)
        self.recent_rows=[]
        for _ in range(2):
            panel=QFrame();panel.setObjectName('recentRow');row=QHBoxLayout(panel);row.setContentsMargins(12,10,12,10);row.setSpacing(12)
            texts=QVBoxLayout();texts.setSpacing(4);title=ElidedLabel();title.setObjectName('section');message=ElidedLabel();message.setObjectName('hint');texts.addWidget(title);texts.addWidget(message);row.addLayout(texts,1)
            state=label('','hint',False);row.addWidget(state)
            action=button('查看',ghost=True);action.setProperty('jobId','');action.clicked.connect(lambda checked=False,b=action:self.show_details(job_id=b.property('jobId')));row.addWidget(action)
            body.addWidget(panel);panel.hide();self.recent_rows.append((panel,title,message,state,action))
        layout.addWidget(frame)
    def refresh_recent_tasks(self):
        if not hasattr(self,'recent_rows'):return
        rows=self.store.recent_jobs(size=2)
        signature=tuple((j['id'],j['state'],j['title'],j['message'],j['progress']) for j in rows)
        self.recent_card.setVisible(bool(rows))
        if signature==self._recent_signature:return
        self._recent_signature=signature;self.recent_empty.setVisible(not rows)
        for index,(panel,title,message,state,action) in enumerate(self.recent_rows):
            panel.setVisible(index<len(rows))
            if index>=len(rows):continue
            job=rows[index];title.setText(job['title']);message.setText(job['message'] or '等待处理')
            status=STATES.get(job['state'],'未知状态')
            if job['state']=='running' and job['progress']>0:status+=f" · {job['progress']:.0f}%"
            state.setText(status);state.setStyleSheet('color:'+({'done':COLORS['success'],'failed':COLORS['danger'],'partial':COLORS['warning'],'running':COLORS['primary']}.get(job['state'],COLORS['muted']))+';')
            action.setProperty('jobId',job['id']);action.setAccessibleName('查看任务：'+job['title'])

    def refresh_auth(self):
        from wechat_auth import SessionStore,AuthRequired
        store=SessionStore(self.store.directory);saved=store.exists();readable=False
        if saved:
            try:store.load();readable=True
            except AuthRequired:pass
        self.auth_status.setText('已保存本机授权 · 下载时自动检查有效性' if readable else '授权已过期或无法读取，请重新登录' if saved else '尚未授权 · 首次下载视频号时登录')
        self.auth_login_button.setText('更新腾讯元宝授权' if saved else '登录腾讯元宝');self.auth_forget_button.hide();self.auth_login_button.setVisible(not readable)
        self.auth_login_button.setEnabled(not bool(self.worker));self.auth_forget_button.setEnabled(not bool(self.worker))
        if hasattr(self,'settings_auth_forget'):
            self.settings_auth_forget.setEnabled(saved and not bool(self.worker))
            self.settings_auth_forget.setToolTip('清除后下次下载视频号时需要重新登录' if saved else '本机没有可清除的授权')
            self.settings_auth_login.setEnabled(not bool(self.worker))
        if hasattr(self,'settings_auth_status'):self.settings_auth_status.setText(self.auth_status.text())

    def open_yuanbao_login(self):
        if self.worker:
            self.show_error('请等待当前任务结束，或取消任务后再更新视频号授权。');return False
        from yuanbao_login import YuanbaoLogin
        dialog=YuanbaoLogin(self.store.directory,self)
        try:accepted=dialog.exec()==QDialog.DialogCode.Accepted
        finally:dialog.dispose();dialog.deleteLater()
        self.refresh_auth();self.update_download_state()
        if accepted:self.notify('元宝授权已保存。有效期内会自动复用，无需每次登录。','success')
        return accepted

    def forget_yuanbao(self):
        if self.worker:return self.show_error('请先等待当前任务结束，或取消任务。')
        box=QMessageBox(self);box.setWindowTitle('清除本机授权');box.setText('清除后，下次下载视频号需要重新扫码登录。腾讯账号和已下载文件不受影响。')
        yes=box.addButton('清除本机授权',QMessageBox.ButtonRole.DestructiveRole);no=box.addButton('保留授权',QMessageBox.ButtonRole.RejectRole);box.setDefaultButton(no);box.setEscapeButton(no);box.exec()
        if box.clickedButton()!=yes:return
        from wechat_auth import SessionStore
        try:SessionStore(self.store.directory).forget()
        except OSError:return self.show_error('无法清除本机授权，请检查数据目录权限。')
        self.refresh_auth();self.update_download_state();self.notify('本机授权已清除，下次下载视频号时重新登录。')

    def paste_urls(self):
        text=QApplication.clipboard().text().strip()
        if not text:return self.show_error('剪贴板中没有文字链接，请复制链接后再粘贴')
        existing=self.urls.toPlainText().strip();self.urls.setPlainText(existing+'\n'+text if existing else text);self.urls.setFocus()
    def update_download_state(self):
        from wechat import is_wechat_url
        values=extract_links(self.urls.toPlainText());count=len(values);wechat_count=sum(is_wechat_url(value) for value in values)
        from ui_workflows import extract_links_raw
        raw_count=len(extract_links_raw(self.urls.toPlainText()))
        suffix=f'，忽略 {raw_count-count} 条重复链接' if raw_count>count else ''
        self.url_count.setText(f'已识别 {count} 条'+suffix if count else '未找到网址，请粘贴以 https:// 或 http:// 开头的完整链接。' if self.urls.toPlainText().strip() else '')
        self.url_count.setVisible(bool(self.urls.toPlainText().strip())and(count!=1 or raw_count>count))
        self.clear_urls.hide();self.link_options_button.setVisible(bool(self.urls.toPlainText().strip()))
        self.clear_urls.setEnabled(bool(self.urls.toPlainText()));self.inspect_button.setEnabled(bool(count));self.download_button.setEnabled(bool(count))
        if self.urls.property('invalid') and getattr(self,'_invalid_output',None) is None:
            self.feedback.hide();self.status.setText('链接已修改，请确认后继续')
        self.urls.setProperty('invalid',False);polish(self.urls)
        self.auth_panel.setVisible(bool(wechat_count) or self._auth_expanded)
        self.update_download_options()

    def choose_download_source(self, checked, other):
        if checked:
            with QSignalBlocker(other):
                other.setChecked(False)
        self.update_download_options()

    def select_replay_program(self):
        self.update_download_options()
        if self.replay_menu.currentData() and self._replay_bvid == self.replay_menu.currentData():
            self.publisher_version.setChecked(True)

    def update_publisher_choice(self, urls, direct):
        from attributed_replay import KNOWN, PROGRAMS, RECOVERED, bili_id, reference, room_url, video_page
        from jiupai_editions import lookup as news_edition
        from publisher_editions import REFERENCES, project_name, work_id
        from publisher_files import KNOWN_FILE, KNOWN_WORK, file_page
        room = room_url(urls[0]) if len(urls)==1 else None
        self._replay_bvid = None
        self._edition_params = {}
        # 专用旧站功能退出主界面。其他平台上的直接作品链接继续使用通用流程。
        room = None
        article = None
        programs = PROGRAMS.get(room, ())
        if self._replay_menu_room != room:
            with QSignalBlocker(self.replay_keywords):
                self.replay_keywords.clear()
            with QSignalBlocker(self.replay_menu):
                self.replay_menu.clear()
                if programs:
                    self.replay_menu.addItem('使用原站，或选择一段投稿节目',None)
                    for program in programs:
                        self.replay_menu.addItem(program.label,program.bvid)
            self._replay_menu_room = room
        if not room:self.replay_keywords.hide()
        self.replay_menu.hide()
        if article:
            allowed = not direct and not self.playlist.isChecked()
            key = ('jiupai:' + str(article.article_id), article.bvid)
            if key != self._publisher_key or not allowed:
                with QSignalBlocker(self.publisher_version):
                    self.publisher_version.setChecked(False)
                with QSignalBlocker(self.publisher_page):
                    self.publisher_page.clear()
            self._publisher_key = key
            self.publisher_row.hide()
            with QSignalBlocker(self.archive_version):
                self.archive_version.setChecked(False)
            self.archive_version.hide()
            self.publisher_version.setText('使用九派新闻的哔哩哔哩发行版')
            self.publisher_version.setToolTip('保存九派新闻官方账号同期发布的视频。开始前会重新核对原稿和发行记录。')
            self.publisher_version.setVisible(allowed)
            if allowed:
                self._edition_params = {'use_jiupai_edition': True}
                return f'默认从大武汉正文保存《{article.title}》。勾选后改用哔哩哔哩的机构发行版。'
            return '请单独保存此篇报道，选择视频或音频可使用九派新闻的发行版。'
        if room:
            if self._publisher_key[0] != room:
                with QSignalBlocker(self.publisher_page):
                    self.publisher_page.clear()
            with QSignalBlocker(self.archive_version):
                self.archive_version.setChecked(False)
            self.archive_version.hide()
            allowed = not direct and not self.playlist.isChecked()
            self.edition_label.setText('注明本房间出处的哔哩哔哩投稿网址（选填）')
            self.publisher_page.setPlaceholderText('https://www.bilibili.com/video/BV…')
            self.publisher_page.setToolTip('粘贴单个投稿网址。提交前会核对视频简介里的原房间链接。')
            self.publisher_row.setVisible(allowed)
            given = self.publisher_page.text().strip()
            self.replay_menu.setVisible(bool(programs) and allowed and not given)
            default = KNOWN.get(room) or RECOVERED.get(room)
            selected = self.replay_menu.currentData() if programs else default.bvid if default else None
            bvid = (bili_id(given) if given else selected) if allowed else None
            searchable=allowed and not (given or programs) and (not bvid or room in RECOVERED) and room.startswith('https://www.yizhibo.com/l/')
            self.replay_keywords.setVisible(searchable)
            if searchable and self.replay_keywords.text().strip():bvid=None
            if not searchable:
                with QSignalBlocker(self.replay_keywords):
                    self.replay_keywords.clear()
            known = reference(room,bvid)
            if not bvid or self._publisher_key != (room,bvid):
                with QSignalBlocker(self.publisher_version):
                    self.publisher_version.setChecked(False)
            self._publisher_key = (room,bvid)
            self._replay_bvid = bvid
            if bvid:
                self._edition_params = {'replay_page': video_page(bvid)}
            self.publisher_version.setText('使用标注原房间的投稿录像')
            self.publisher_version.setToolTip('使用哔哩哔哩公开投稿，先核对原房间网址、作品编号和片长，再保存录像。')
            if programs and bvid and not given:
                with QSignalBlocker(self.publisher_version):
                    self.publisher_version.setChecked(True)
            self.publisher_version.setVisible(bool(bvid) and (not programs or bool(given)))
            if bvid and known and bvid==known.bvid:
                minutes, seconds = divmod(round(known.seconds), 60)
                return f'哔哩哔哩收录《{known.label}》，{known.scope}，约 {minutes} 分 {seconds} 秒。'
            if bvid:return '将核对投稿简介中的原房间网址，保存范围以该条投稿为准。'
            if given and allowed:return '请填写单个哔哩哔哩投稿的完整网址。'
            if programs and allowed:return f'本房间有 {len(programs)} 段标注出处的录像。请选择要保存的节目。'
            if searchable:return '用关键词在哔哩哔哩查找，在本机核对房间。多条录像会比较当前画质下的音画时长，最多检查 4 条。'
            if allowed:return '如有明确标注本房间原链接的哔哩哔哩录像，可在高级选项中填写投稿网址。'
            return ''
        self.edition_label.setText('作者项目或视频文件网址（选填）')
        self.publisher_page.setPlaceholderText('https://github.com/作者/项目')
        self.publisher_page.setToolTip('填写作者的 GitHub 项目主页或项目内的视频文件页面。')
        ident = work_id(urls[0]) if len(urls) == 1 else None
        if self._publisher_key[0] != ident:
            with QSignalBlocker(self.publisher_page):
                self.publisher_page.clear()
        eligible = bool(ident) and not direct and not self.playlist.isChecked()
        if self._publisher_key[0] != ident or not eligible:
            with QSignalBlocker(self.archive_version):
                self.archive_version.setChecked(False)
        self.archive_version.setVisible(eligible)
        reference = REFERENCES.get(ident)
        self.publisher_row.setVisible(eligible and reference is None and ident != KNOWN_WORK)
        given = self.publisher_page.text().strip()
        media_file = file_page('https://github.com/'+KNOWN_FILE if ident == KNOWN_WORK else given) if not reference else None
        repo = media_file.address.removeprefix('https://github.com/') if media_file else (reference.repo if reference else project_name(given))
        key = (ident, repo if eligible else None)
        if key != self._publisher_key or not key[1]:
            with QSignalBlocker(self.publisher_version):
                self.publisher_version.setChecked(False)
        self._publisher_key = key
        if key[1]:
            self._edition_params = {'publisher_project': 'https://github.com/' + key[1]}
        self.publisher_version.setText('使用作者项目中的视频文件' if media_file else '使用作者的 YouTube 版本')
        self.publisher_version.setToolTip('核对作品编号、作者说明和文件版本后，从 GitHub 保存原文件。' if media_file else '按作者项目中明确并列的发行地址，从 YouTube 下载同一作品。')
        self.publisher_version.setVisible(bool(key[1]))
        if self.archive_version.isChecked():
            return '将核对互联网档案馆的原始录像。原件解码失败时，如馆方提供了对应播放副本，将核对副本后另存为 MP4。'
        if eligible and media_file:
            return ('将核对作者的下载说明并从 GitHub 读取文件。' if self.publisher_version.isChecked()
                    else '作者项目提供了可下载的文件：'+media_file.path.rsplit('/',1)[-1]+'。')
        if self.publisher_version.isChecked():
            if reference:
                return '将使用随包保存的作者作品对照，从 YouTube 下载《' + reference.title + '》。'
            return '将从 GitHub 项目 ' + repo + ' 核对作品，再从 YouTube 下载。'
        if eligible and reference:
            return '作者在项目 ' + repo + ' 中也发布了《' + reference.title + '》的 YouTube 版本。'
        if eligible and self.publisher_page.text().strip() and not repo:
            return '请填写作者的 GitHub 项目主页，或该项目里的单个 MP4、WebM 文件网址。'
        return ''

    def selected_news_post(self):
        from attributed_replay import bili_id, video_page
        from dawuhan_public import canonical as report_url
        if self.news_posts.isHidden():
            return None
        typed = self.news_posts.currentText().strip()
        if not typed:
            return None
        index = self.news_posts.findText(typed)
        article=report_url(self.news_posts.itemData(index) if index>=0 else typed)
        if article:return article
        key = self.news_posts.itemData(index) if index >= 0 else bili_id(typed)
        return video_page(key) if key and '_p' not in key else None

    def post_search_text(self):
        if not self.replay_keywords.isHidden():return self.replay_keywords.text().strip()
        if not self.news_posts.isHidden() and not self.selected_news_post():
            return self.news_posts.currentText().strip()
        return ''

    def position_quality(self,eligible):
        # 两种布局使用同一个控件和模型，移位不会重新设置用户选中的画质。
        quality=self.download_quality
        dock=self.height()<550 and eligible and self.jiupai_button.isHidden()
        if dock!=self._quality_in_footer:
            focused=quality.hasFocus()
            if dock:
                self.download_options_row.removeWidget(quality)
                self.download_footer.insertWidget(0,quality)
            else:
                self.download_footer.removeWidget(quality)
                self.download_options_row.addWidget(quality,1)
            self._quality_in_footer=dock
            quality.setVisible(eligible)
            if eligible and focused:quality.setFocus(Qt.FocusReason.OtherFocusReason)
        quality.setEnabled(eligible)
        quality.setVisible(eligible)
        self.download_hint.setVisible(bool(self.download_hint.text()) or not dock)
        self.sync_action_height()
    def update_download_options(self,*_):
        from download_plan import retired_site,mode_conflict
        from wechat import is_wechat_url
        urls=extract_links(self.urls.toPlainText());only_wechat=bool(urls) and all(is_wechat_url(u) for u in urls)
        retired=next((retired_site(u) for u in urls if retired_site(u)),None)
        if retired:
            for control in (self.replay_menu,self.replay_keywords,self.publisher_row,self.publisher_version,self.archive_version,self.news_posts,self.news_catalog,self.jiupai_button,self.intl_verge):control.hide()
            self.source_notice.setText(retired+'已停止支持。请使用发布方在其他平台提供的单条作品链接。');self.source_notice.show()
            self.inspect_button.setEnabled(False);self.inspect_link_action.setEnabled(False);self.download_button.setEnabled(False)
            self.download_button.setText('停止支持');self.download_hint.setText('请更换作品链接');self.position_quality(False);return
        direct=self.download_mode.currentData()=='original';enabled=not direct and not only_wechat
        prime=any(u.startswith('https://www.primevideo.com/detail/') for u in urls)
        from douyin_links import is_douyin_link,work_id
        douyin=[u for u in urls if is_douyin_link(u)]
        notices=[]
        publication_notice = self.update_publisher_choice(urls, direct)
        if publication_notice:notices.append(publication_notice)
        from intl_route import is_international
        international=any(is_international(u) for u in urls)
        available=international and not direct and self.network_route.currentData()=='system'
        self.intl_verge.setVisible(available)
        if not available and self.intl_verge.isChecked():self.intl_verge.setChecked(False)
        if international:
            if direct:notices.append('国际版作品页请选择视频或音频。')
            elif not available:notices.append('当前使用直连。需要 Clash Verge 时，请在高级选项中改用系统代理。')
            elif self.intl_verge.isChecked():notices.append('将读取 Clash Verge 运行配置，通过 YouTube 握手确认出口，临时复用当前节点。任务结束即关闭，不改分流规则。')
            else:notices.append('规则模式可能将国际版分到直连。若出现地区提示，可勾选上方选项。')
        if any(u.startswith('https://press.hulu.com/shows/') for u in urls):
            notices.append('支持 Hulu 公开短片。遇到多部视频时，单独粘贴节目页，点击“查看视频信息”后在任务结果中勾选。')
        from media_choices import btime_item, news_channel
        if len(urls) == 1 and btime_item(urls[0]) and not direct:
            notices.append('单条节目可直接下载。北京时间专题请点击“查看视频信息”，勾选节目后点击“下载所选”。')
        from trek_public import LocalStarTrekIE
        from awards_public import LocalAnimeAwardsIE
        from urllib.parse import urlsplit
        hosts=set()
        for address in urls:
            try:hosts.add(urlsplit(address).hostname)
            except ValueError:continue
        awards=any(LocalAnimeAwardsIE.suitable(u) for u in urls)
        channel = any(news_channel(u) for u in urls)
        from jiupai_editions import is_news_page
        jiupai = False
        origin = urls[0] if jiupai and not self.playlist.isChecked() else None
        if origin != self._news_origin:
            with QSignalBlocker(self.news_posts):
                self.news_posts.setCurrentIndex(-1)
                self.news_posts.clearEditText()
            self._news_origin = origin
        self.news_posts.setVisible(bool(origin))
        post = self.selected_news_post()
        editing = bool(origin and self.news_posts.currentText().strip())
        self.jiupai_button.setVisible(jiupai and not editing)
        from dawuhan_public import canonical as report_url,is_catalog
        self.news_catalog.setVisible(bool(origin and not editing))
        library=any(is_catalog(u) for u in urls)
        if post and report_url(post):
            notices.append('将保存大武汉正文里的九派新闻视频。请核对标题，所选报道可能与原链接不同。')
        elif post:
            notices.append('将从哔哩哔哩下载你选的九派新闻投稿。请核对标题，所选视频可能与原文不同。')
        elif editing:
            notices.append('关键词会发给哔哩哔哩。另读取腾讯新闻认证频道，在本机筛选标题并匹配大武汉目录。')
        elif jiupai:
            notices.append('点“大武汉在线选片”可按最新栏目多选。左侧可筛选本地收录的单条报道。' if origin else '可从腾讯新闻选片。取消播放列表后，还可以筛选九派往期报道。')
        elif library:
            notices.append('大武汉九派视频栏目支持勾选多篇报道，下载时会重新核实署名与正文播放器。')
        if (report_url(post) or (len(urls)==1 and report_url(urls[0]) and not self.publisher_version.isChecked())) and self.download_mode.currentData()=='video':
            if self.download_quality.currentData()!='best':
                notices.append('大武汉正文通常不标明像素尺寸。没有符合上限的格式时，可改为“最佳可用清晰度”。')
            elif not publication_notice and not post:
                notices.append('将核对大武汉正文的署名和视频编号。九派署名报道可直接保存正文视频。')
        if 'v.youku.com' in hosts and not direct and not publication_notice:
            notices.append('优酷公开单片会等待网页正片开始播放。遇到登录、验证或仅能试看时，任务会提示原因。')
        listing = channel or awards or library
        pick=listing and len(urls)==1 and not direct
        search=self.post_search_text()
        self.inspect_button.setVisible(not listing and not search)
        self.download_button.setEnabled(bool(urls) and (not listing or pick))
        replay_chosen=bool(self._replay_bvid and self.publisher_version.isChecked())
        button_title='选择节目' if listing else '下载所选报道' if post else '下载投稿录像' if replay_chosen else '开始下载'
        if search:button_title='搜索九派投稿' if editing else '查找同场录像'
        if self.download_button.text()!=button_title:
            self.download_button.setText(button_title)
            self.download_button.setIcon(icon('search' if listing or search else 'download','#ffffff',18))
            self.download_button.setToolTip(button_title+'（Ctrl+Enter）')
        self.download_hint.setText('仅下载勾选的节目' if pick else '请先调整上方选项' if listing else '')
        if editing:self.download_hint.setText('片源为九派新闻官方投稿' if post else '请先选择一条报道')
        if report_url(post):self.download_hint.setText('片源为大武汉正文视频')
        if search:self.download_hint.setText('查看结果后勾选下载')
        if self._replay_bvid:
            self.download_hint.setText('片源为哔哩哔哩投稿' if replay_chosen else '未勾选时仅尝试原站')
        if channel:
            notices.append('请单独粘贴认证作者主页，保存内容选视频或音频。点击“选择节目”可查看视频栏目首屏的公开作品。')
        if awards:
            if len(urls)>1:notices.append('请单独粘贴动画奖官网链接，再选择要下载的节目。')
            elif direct:notices.append('动画奖官网是节目目录，请将保存内容改为视频或音频。')
            else:notices.append('动画奖往届资料由 YouTube 提供，年份可能与网页不同。点击“选择节目”查看列表。')
        elif hosts.intersection(('crunchyroll.com','www.crunchyroll.com')):
            notices.append('目前仅核实动画奖官网列出的往届资料。新闻和剧集可能受到播放限制。')
        if 'live.vkvideo.ru' in hosts:
            from vk_live_clip import LocalVKLiveClipIE
            if any(LocalVKLiveClipIE.suitable(address) for address in urls):
                
                if direct:notices.append('请将保存内容改为视频或音频。')
            elif any(re.fullmatch(r'https?://live\.vkvideo\.ru/[A-Za-z0-9_-]+/clips/?(?:[?#].*)?', address) for address in urls):
                notices.append('请打开频道中的一条精彩片段，再复制该片段的链接。')
        if not self._replay_bvid and self.replay_keywords.isHidden() and hosts.intersection(('yizhibo.com','www.yizhibo.com','m.yizhibo.com','wb.yizhibo.com','new.yizhibo.com','yunbao.yizhibo.com')):
            notices.append('一直播旧回放网址近期无法解析。若有发布者的新链接或互联网档案馆的单项录像地址，可以直接粘贴。存档的语言和剪辑版本以发布页为准。')
        if not self._replay_bvid and hosts.intersection(('www.huajiao.com','h.huajiao.com','huajiao.com')):
            notices.append('部分花椒房间只提供当场直播。联合播出的旧活动，也可以粘贴电视台公布的点播节目或北京时间专题。')
        if 'www.youku.tv' in hosts:
            notices.append('请打开优酷国际站标有“Trailer（预告）”的单条作品，复制地址后选择视频或音频。建议使用“最佳可用”画质。')
        if 't.youku.com' in hosts:
            from publisher_editions import is_topic_page
            if any(is_topic_page(address) for address in urls):
                notices.append('优酷专题内有多个节目。请点开要保存的作品，再粘贴它的单片网址。')
        if any(LocalStarTrekIE.suitable(u) for u in urls):
            notices.append('这是单条节目页，请将保存内容改为视频或音频。' if direct else
                '仅支持公开短片，部分片源来自 YouTube。')
        if prime:
            notices.append('Prime Video 详情页不能作为文件直链。请选择视频或音频。' if direct else
                '仅支持公开预告，读取时会打开 Edge。')
        if douyin:
            try:
                if any(not work_id(u) and not u.lower().startswith(('https://v.douyin.com/','http://v.douyin.com/'))for u in douyin):
                    notices.append('抖音需要单条视频链接。打开目标作品后，点击“分享”并复制链接。')
                elif direct:
                    notices.append('抖音作品页不能用作文件直链。请选择视频或音频。')
            except AppError as error:
                notices.append(str(error))
        self.source_notice.setText('\n'.join(dict.fromkeys(notices)))
        self.source_notice.setVisible(bool(notices))
        quality=self.download_mode.currentData()=='video' and not only_wechat
        self.download_quality.setToolTip('视频号按当前可用格式下载，暂不支持指定清晰度。' if only_wechat else '仅保存视频时可选择清晰度。' if self.download_mode.currentData()!='video' else '按来源现有清晰度选择，不放大画面。哔哩哔哩竖屏视频按短边判断，例如 480×834 可选 480p。144p 和 240p 优先选择低码率音轨。')
        self.playlist.setEnabled(enabled and not listing);self.download_subtitles.setEnabled(enabled and not self.archive_version.isChecked())
        self._wait_network_effective=direct or (enabled and not self.playlist.isChecked() and not self.archive_version.isChecked());self.wait_network.setEnabled(not bool(self.worker))
        self.playlist_limit.setEnabled(enabled and not listing and self.playlist.isChecked());self.playlist_limit_label.setEnabled(self.playlist_limit.isEnabled())
        note='视频号暂不支持字幕与播放列表。' if only_wechat else '文件直链按原格式保存，不解析字幕或播放列表。' if direct else '按来源能力处理；混合任务中，这些选项仅对支持的普通站点生效。'
        if pick:note='本次按勾选结果下载，忽略播放列表设置。'
        if self.archive_version.isChecked():note='馆藏使用登记的单个视频文件，保留原有音画，不另存外挂字幕。'
        self.options_note.setText(note);self.playlist.setToolTip(note);self.download_subtitles.setToolTip(note+' 仅保存已有字幕，不自动生成或翻译。')
        extras=[]
        if self.playlist.isEnabled() and self.playlist.isChecked():extras.append(f'播放列表 · 最多 {self.playlist_limit.value()} 项')
        if self.download_subtitles.isEnabled() and self.download_subtitles.isChecked():extras.append('字幕已开启')
        self.advanced_toggle.setText(('收起选项' if self.advanced_toggle.isChecked() else '更多选项')+(f'（{len(extras)}）' if extras else ''))
        if extras:self.download_hint.setText('；'.join(extras))
        if direct and any(mode_conflict(u) for u in urls):
            self.download_button.setText('切换为视频');self.download_button.setEnabled(True)
            self.download_hint.setText('这是作品页面，请切换为视频后下载。')
        if self.network_route.currentData()=='direct'and urls:self.download_hint.setText(' · '.join(filter(None,[self.download_hint.text(),'直连'])))
        self.download_advanced.setToolTip(note)
        self.inspect_link_action.setEnabled(bool(urls)and not listing and not search and len(urls)<=100 and not bool(self.worker))
        self.inspect_button.hide()
        if not urls:self.download_hint.clear()
        self.advanced_toggle.setAccessibleName('更多选项，'+('已展开' if self.advanced_toggle.isChecked() else '已收起')+(f'，已启用 {len(extras)} 项' if extras else ''))
        if self.height()<550 and not quality and not self.download_hint.text():
            self.download_hint.setText('视频号 · 自动选择' if only_wechat else self.download_mode.currentText())
        if len(urls)>100:
            self.download_hint.setText(f'已识别 {len(urls)} 条，超过 100 条上限，请分批添加。')
            self.download_button.setEnabled(False);self.inspect_button.setEnabled(False);self.inspect_link_action.setEnabled(False)
        self.position_quality(quality)

    def submit_download(self,inspect=False,*,jiupai_listing=False,dwh_listing=False):
        from dawuhan_public import CATALOG,is_catalog
        from download_plan import require_maintained,mode_conflict
        urls=extract_links(self.urls.toPlainText())
        try:
            for address in urls:require_maintained(address)
        except AppError as exc:return self.show_error(exc.message)
        if self.download_mode.currentData()=='original' and any(mode_conflict(u) for u in urls):
            self.download_mode.setCurrentIndex(self.download_mode.findData('video'))
            self.notify('已切换为视频，请确认清晰度后开始下载。');return
        source_page = None
        post = None if jiupai_listing or dwh_listing else self.selected_news_post()
        search = '' if jiupai_listing or dwh_listing else self.post_search_text()
        if search:
            from public_post_search import search_term
            try:search_term(urls[0] if len(urls)==1 else '',search)
            except AppError as exc:return self.show_error(exc.message)
        elif not (jiupai_listing or dwh_listing) and not self.news_posts.isHidden() and self.news_posts.currentText().strip():
            if not post or urls != [self._news_origin]:
                return self.show_error('请先选择一条往期报道，或清空筛选框后再处理原链接。')
        if jiupai_listing or dwh_listing:
            from jiupai_editions import is_news_page, PUBLIC_CHANNEL
            if len(urls)!=1 or not is_news_page(urls[0]) or self.download_mode.currentData()=='original':
                return self.show_error('请单独粘贴九派新闻网址，保存内容选择视频或音频。')
            source_page=urls[0]
            urls=[CATALOG if dwh_listing else PUBLIC_CHANNEL]
        if not urls:
            self.urls.setProperty('invalid',True);polish(self.urls);self.urls.setFocus();return self.show_error('未找到有效的 http 或 https 链接，请粘贴完整网址或分享文案。')
        if len(urls)>100:return self.show_error('每次最多添加 100 个链接，请分批处理。')
        from awards_public import LocalAnimeAwardsIE
        from media_choices import news_channel
        pick=bool(search) or any(LocalAnimeAwardsIE.suitable(u) or news_channel(u) or is_catalog(u) for u in urls)
        if pick:
            if len(urls)!=1 or self.download_mode.currentData()=='original':
                return self.show_error('请单独粘贴节目目录或作者主页链接，保存内容选择视频或音频。')
            inspect=True
        from wechat import is_wechat_url
        from wechat_auth import SessionStore,AuthRequired
        wechat=[u for u in urls if is_wechat_url(u)]
        if wechat:
            try:SessionStore(self.store.directory).load()
            except AuthRequired:
                if not self.open_yuanbao_login():
                    ordinary=[u for u in urls if not is_wechat_url(u)]
                    if not ordinary:return self.notify('视频号链接已保留，完成授权后可继续。')
                    box=QMessageBox(self);box.setWindowTitle('继续处理其他链接');box.setText(f'{len(wechat)} 个视频号链接尚未授权。是否先处理另外 {len(ordinary)} 个普通链接？')
                    yes=box.addButton('继续普通链接',QMessageBox.ButtonRole.AcceptRole);no=box.addButton('暂不处理',QMessageBox.ButtonRole.RejectRole);box.setDefaultButton(yes);box.setEscapeButton(no);box.exec()
                    if box.clickedButton()!=yes:return
                    urls=ordinary;self.urls.setPlainText('\n'.join(wechat))
        direct=self.download_mode.currentData()=='original'
        job_id=self.enqueue('inspect' if inspect else 'download',{'urls':urls,'mode':self.download_mode.currentData(),'quality':self.download_quality.currentData() if self.download_quality.isEnabled() else 'best','network_route':self.network_route.currentData(),
            **({'listing_source':source_page} if source_page else {}),
            **({'post_search':search} if search else {}),
            **({'jiupai_post':post} if post else {}),
            **(self._edition_params if self.publisher_version.isChecked() else {}),
            **({'use_public_archive':True} if self.archive_version.isChecked() and not self.archive_version.isHidden() else {}),
            'intl_verge':self.intl_verge.isChecked() and not self.intl_verge.isHidden(),
            'wait_network':self._wait_network_effective and self.wait_network.isChecked() and not inspect,
            'playlist':not pick and self.playlist.isEnabled() and self.playlist.isChecked() and not direct,'playlist_limit':self.playlist_limit.value(),'subtitles':self.download_subtitles.isEnabled() and self.download_subtitles.isChecked() and not direct,'auth_directory':str(self.store.directory),'site_auth_directory':str(self.store.directory)})
        if pick and job_id:self._picker_job=job_id

    def show_completed_picker(self,job_id):
        if self.closing or self.pages.currentIndex()!=0 or not self.isVisible() or self.isMinimized():return
        if self.worker or QApplication.activeModalWidget() is not None:return
        job=self.store.job(job_id)
        if (not job or job['state']!='done' or job['kind']!='inspect'
                or (job['params'].get('post_search') and self.post_search_text()!=job['params']['post_search'])
                or extract_links(self.urls.toPlainText())!=([job['params']['listing_source']] if job['params'].get('listing_source') else job['params'].get('urls'))):return
        if not any(x.get('select_url') for x in job['result'].get('metadata',{}).get('items',[])):return
        dialog=ResultDialog(self,job)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def make_convert(self):
        v=self.page('批量转换视频、音频或图片；选择音频格式即可从视频中提取音频。处理过程无需联网。')
        self.convert_files=Files(extensions={'.mp4','.mkv','.mov','.avi','.webm','.m4v','.ts','.mpg','.mpeg','.m2v','.mts','.m2ts','.flv','.mp3','.wav','.m4a','.aac','.flac','.ogg','.opus','.png','.jpg','.jpeg','.webp','.bmp','.gif','.tif','.tiff'});v.addWidget(self.convert_files);f,l=card('转换设置');form=QFormLayout();self.convert_format=QComboBox()
        for title,value in [('MP4 视频','mp4'),('MKV 视频','mkv'),('WebM 视频','webm'),('MP3 音频','mp3'),('WAV 音频','wav'),('FLAC 音频','flac'),('M4A 音频','m4a'),('PNG 图片','png'),('JPEG 图片','jpeg'),('WebP 图片','webp')]:self.convert_format.addItem(title,value)
        form.addRow('转为',self.convert_format);l.addLayout(form);self.convert_hint=label('输出格式按输入类型筛选；视频转音频需要原文件含音轨。','hint');self.convert_hint.hide();l.addWidget(self.convert_hint);v.addWidget(f)
        self.add_start(v,'开始转换',lambda:self.submit_files('convert',self.convert_files,{'format':self.convert_format.currentData()}),self.convert_files);v.addStretch()
        self.convert_info=label('选中文件后显示真实媒体信息；不会上传文件。','hint');self.convert_info.hide();v.insertWidget(1,self.convert_info)
        self.convert_files.changed.connect(self.update_convert_options);self.convert_files.changed.connect(self.read_convert_info);self.convert_files.list.currentItemChanged.connect(self.read_convert_info)
    def make_edit(self):
        v=self.page('对一批视频应用相同的剪辑参数。时间单位为秒，处理结果保存为新文件。')
        self.edit_files=Files('视频文件',extensions={'.mp4','.mkv','.mov','.avi','.webm','.m4v','.ts','.mpg','.mpeg','.m2v','.mts','.m2ts','.flv'});v.addWidget(self.edit_files)
        f,l=card('媒体信息与预览');self.edit_summary=label('添加视频后显示时长、尺寸和预计输出。','hint');l.addWidget(self.edit_summary)
        row=QHBoxLayout();self.preview_button=button('预览单帧',lambda:self.start_preview(True),symbol='play');self.preview_button.setEnabled(False);row.addWidget(self.preview_button);row.addWidget(button('恢复编辑默认值',self.reset_edit,ghost=True));row.addStretch();l.addLayout(row)
        self.preview_image=QLabel();self.preview_image.setObjectName('previewImage');self.preview_image.setAlignment(Qt.AlignmentFlag.AlignCenter);self.preview_image.setFixedHeight(224);self.preview_image.hide();l.addWidget(self.preview_image)
        self.preview_state=label('单帧仅展示画面，声音及片头片尾以输出为准。','hint');l.addWidget(self.preview_state);self.preview_card=f;self.preview_card.hide();v.addWidget(f)
        self.edit_form_layout=v
        edit_scroll=self._page_meta[2]['scroll'];outer=edit_scroll.parentWidget().layout();outer.removeWidget(edit_scroll)
        split=QHBoxLayout();split.setSpacing(14);split.addWidget(edit_scroll,1)
        self.edit_preview_side=QWidget();self.edit_preview_side.setFixedWidth(310);self.edit_preview_side.setLayout(QVBoxLayout());self.edit_preview_side.layout().setContentsMargins(0,0,0,0)
        split.addWidget(self.edit_preview_side);outer.addLayout(split);self.edit_preview_side.hide()
        f,l=card('时长与声音');form=QFormLayout()
        self.trim_start=spin();self.trim_end=spin();self.speed=spin(1,.25,4);self.speed.setSingleStep(.25)
        self.trim_start.setSuffix(' 秒');self.trim_end.setSuffix(' 秒');self.speed.setSuffix(' 倍');time_grid=QGridLayout();self.edit_time_grid=time_grid;time_grid.setHorizontalSpacing(16);time_grid.setVerticalSpacing(8)
        for col,(text,control) in enumerate((('去除片头',self.trim_start),('去除片尾',self.trim_end),('播放倍速',self.speed))):
            caption=label(text);caption.setBuddy(control);control.setAccessibleName(text);time_grid.addWidget(caption,0,col);time_grid.addWidget(control,1,col);time_grid.setColumnStretch(col,1)
        self.edit_time_controls=[(time_grid.itemAtPosition(0,i).widget(),control) for i,control in enumerate((self.trim_start,self.trim_end,self.speed))]
        l.addLayout(time_grid)
        self.mute=QCheckBox('移除音轨（静音）');self.silence=QCheckBox('删除无声片段（同步剪切音视频）');self.silence_seconds=spin(1,.1,30);self.silence_seconds.setSuffix(' 秒');self.silence_seconds.setEnabled(False);self.silence.toggled.connect(self.silence_seconds.setEnabled)
        l.addWidget(self.mute);l.addWidget(self.silence);form2=QFormLayout();form2.addRow('最小静音时长',self.silence_seconds);l.addLayout(form2);v.addWidget(f)
        f,l=fold_card('画面调整');self.edit_picture_section=f;form=QFormLayout();self.mirror=QCheckBox('水平镜像');l.addWidget(self.mirror)
        self.edit_width=QSpinBox();self.edit_height=QSpinBox()
        for s in (self.edit_width,self.edit_height):s.setRange(0,7680);s.setSingleStep(2);s.setSpecialValueText('自动（保持比例）');s.setToolTip('输入偶数像素；0 表示自动计算，两项均为 0 时保留原尺寸。')
        form.addRow('输出宽度（像素）',self.edit_width);form.addRow('输出高度（像素）',self.edit_height)
        self.lock_ratio=QCheckBox('锁定画面比例（修改一边，另一边自动计算）');self.lock_ratio.setChecked(True);l.addWidget(self.lock_ratio)
        self.brightness=spin(0,-1,1);self.brightness.setSingleStep(.05);form.addRow('亮度调整（0 为原值）',self.brightness)
        watermark,self.watermark=path_row('选择水印图片');self.watermark.setPlaceholderText('可选：选择本地图片');form.addRow('水印图片',watermark)
        self.opacity=spin(1,.05,1);self.opacity.setSingleStep(.1);self.opacity.setEnabled(False);self.watermark.textChanged.connect(lambda text:self.opacity.setEnabled(bool(text.strip())));form.addRow('水印不透明度',self.opacity);l.addLayout(form);v.addWidget(f)
        f,l=fold_card('片头片尾与本地滤镜');self.edit_append_section=f;form=QFormLayout()
        row,self.intro=path_row('选择片头视频');self.intro.setPlaceholderText('可选：添加在主体前');form.addRow('添加片头',row)
        row,self.outro=path_row('选择片尾视频');self.outro.setPlaceholderText('可选：添加在主体后');form.addRow('添加片尾',row)
        row,self.lut=path_row('选择本地 .cube 滤镜');self.lut.setPlaceholderText('可选：使用本地 .cube 文件');form.addRow('本地滤镜',row);l.addLayout(form)
        l.addWidget(label('修剪、变速、水印和滤镜作用于主体；片头片尾会统一尺寸和音频规格后拼接。静音选项作用于最终全片。','subtitle'));v.addWidget(f)
        self.add_start(v,'开始处理',self.submit_edit,self.edit_files);v.addStretch()
        self.edit_files.changed.connect(lambda:self.start_preview(False));self.edit_files.list.itemSelectionChanged.connect(lambda:self.start_preview(False))
        self.edit_width.valueChanged.connect(lambda:self.dimension_changed('width'));self.edit_height.valueChanged.connect(lambda:self.dimension_changed('height'));self.lock_ratio.toggled.connect(lambda checked:self.dimension_changed('width') if checked else self.update_edit_summary())
        for control in (self.trim_start,self.trim_end,self.speed):control.valueChanged.connect(self.update_edit_summary)
    def edit_parameters(self):
        return {'trim_start':self.trim_start.value(),'trim_end':self.trim_end.value(),'speed':self.speed.value(),'mute':self.mute.isChecked(),'mirror':self.mirror.isChecked(),'width':self.edit_width.value(),'height':self.edit_height.value(),'remove_silence':self.silence.isChecked(),'silence_seconds':self.silence_seconds.value(),'watermark':self.watermark.text().strip(),'watermark_opacity':self.opacity.value(),'brightness':self.brightness.value(),'intro':self.intro.text().strip(),'outro':self.outro.text().strip(),'lut_path':self.lut.text().strip()}
    def validate_edit_form(self):
        if self.preview_worker and not self.media_metadata:
            self.show_error('正在读取视频信息，请稍候再开始处理。');return False
        for control in (self.edit_width,self.edit_height):
            if control.value()%2:control.setFocus();self.show_error('输出尺寸必须为偶数，请调整为相邻偶数；0 表示自动计算。');return False
        if self.media_metadata and len(self.edit_files.paths())==1:
            duration=self.media_metadata.get('duration',0)
            if duration and self.trim_start.value()+self.trim_end.value()>=duration:
                self.trim_start.setFocus();self.show_error(f'片头与片尾之和不能达到总时长 {duration:.2f} 秒。');return False
        return True
    def submit_edit(self):
        if self.validate_edit_form():self.submit_files('edit',self.edit_files,self.edit_parameters())

    def make_merge(self):
        v=self.page('选择一个主视频，将附加音轨和字幕封装到同一个文件。各音轨保持独立，不会混成一路。')
        f,l=card('主视频');row,self.merge_video=path_row('选择主视频');l.addWidget(row);self.keep_audio=QCheckBox('保留主视频已有音轨');self.keep_audio.setChecked(True);l.addWidget(self.keep_audio);v.addWidget(f)
        self.merge_audio=Files('附加音频',extensions={'.mp3','.wav','.m4a','.aac','.ogg','.flac','.opus'});self.merge_sub=Files('附加字幕',extensions={'.srt','.vtt','.ass','.ssa'});self.attachments=QHBoxLayout();self.attachments.setSpacing(14);self.attachments.addWidget(self.merge_audio,1);self.attachments.addWidget(self.merge_sub,1);v.addLayout(self.attachments)
        f,l=card('封装格式');self.merge_format=QComboBox();self.merge_format.setAccessibleName('封装格式');self.merge_format.addItem('MKV（推荐）','mkv');self.merge_format.setToolTip('MKV便于保留多音轨与字幕，MP4兼容性取决于播放器。');self.merge_format.addItem('MP4','mp4');l.addWidget(self.merge_format);v.addWidget(f)
        merge_action=self.add_start(v,'开始合并',lambda:self.enqueue('merge',{'video':self.merge_video.text().strip(),'audios':self.merge_audio.paths(),'subtitles':self.merge_sub.paths(),'keep_audio':self.keep_audio.isChecked(),'format':self.merge_format.currentData()}));merge_action.setEnabled(False)
        update_merge=lambda *_:merge_action.setEnabled(bool(self.merge_video.text().strip()) and bool(self.merge_audio.paths() or self.merge_sub.paths()))
        self.merge_video.textChanged.connect(update_merge);self.merge_audio.changed.connect(update_merge);self.merge_sub.changed.connect(update_merge);v.addStretch()
    def make_transcribe(self):
        v=self.page('用本地语音模型从音频或视频生成文字稿和字幕。文件不上传，识别过程无需联网。')
        f,l=card('音频或视频');row,self.transcribe_file=path_row('选择要识别的媒体文件');l.addWidget(row);form=QFormLayout();self.transcribe_language=QComboBox()
        for title,value in [('中文','zh'),('自动识别','auto'),('英语','en')]:self.transcribe_language.addItem(title,value)
        form.addRow('主要语言',self.transcribe_language);l.addLayout(form);v.addWidget(f)
        self.model_settings_button=button('模型设置',lambda:self.open_model_settings(),ghost=True);l.addWidget(self.model_settings_button)
        transcribe_action=self.add_start(v,'开始识别',lambda:self.enqueue('transcribe',{'file':self.transcribe_file.text().strip(),'model_path':self.store.get('model_path',''),'language':self.transcribe_language.currentData()}));transcribe_action.setEnabled(False);self.transcribe_file.textChanged.connect(lambda text:transcribe_action.setEnabled(bool(text.strip())));v.addStretch()
    def make_checksum(self):
        v=self.page('生成清单后，在结果窗口粘贴预期的 MD5 或 SHA-256 进行比对。')
        self.checksum_files=Files();v.addWidget(self.checksum_files)
        self.add_start(v,'生成校验清单',lambda:self.submit_files('checksum',self.checksum_files,{}),self.checksum_files);v.addStretch()
    def make_history(self):
        v=self.page('查看处理进度、打开结果，或重新提交未完成的任务。')
        self.history_toolbar=QWidget();toolbar=QHBoxLayout(self.history_toolbar);toolbar.setContentsMargins(0,0,0,0);self.history_search=QLineEdit();self.history_search.setPlaceholderText('搜索标题、文件名、网址或消息');self.history_search.setClearButtonEnabled(True);self.history_search.setAccessibleName('搜索任务');toolbar.addWidget(self.history_search,1)
        self.history_filter=QComboBox();self.history_filter.setAccessibleName('按任务状态筛选')
        for text,value in [('全部状态','all'),('进行中','active'),('已完成','done'),('部分完成','partial'),('失败或中断','problem'),('已取消','cancelled')]:self.history_filter.addItem(text,value)
        self.history_filter.setMinimumWidth(140);toolbar.addWidget(self.history_filter);self.manage_history_button=button('管理记录',ghost=True);toolbar.addWidget(self.manage_history_button);v.addWidget(self.history_toolbar)
        self.history_summary=label('尚无任务记录','hint');v.addWidget(self.history_summary)
        pager=QHBoxLayout();self.history_page_label=label('第 1 / 1 页','hint',False);pager.addWidget(self.history_page_label);pager.addStretch();self.history_prev=button('上一页',lambda:self.turn_history_page(-1),ghost=True);self.history_next=button('下一页',lambda:self.turn_history_page(1),ghost=True);pager.addWidget(self.history_prev);pager.addWidget(self.history_next);v.addLayout(pager)
        self.history_stack=QStackedWidget();empty=QFrame();empty.setObjectName('card');ev=QVBoxLayout(empty);ev.setContentsMargins(30,35,30,35);ev.addStretch();empty_icon=QLabel();empty_icon.setPixmap(icon('history',COLORS['primary'],42).pixmap(42,42));empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter);ev.addWidget(empty_icon)
        self.history_empty_title=label('还没有任务','emptyTitle');self.history_empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter);ev.addWidget(self.history_empty_title)
        self.history_empty_hint=label('添加视频链接，开始第一次下载。','hint');self.history_empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter);ev.addWidget(self.history_empty_hint)
        center=QHBoxLayout();center.addStretch();self.history_empty_action=button('添加下载任务',self.empty_history_action,True);center.addWidget(self.history_empty_action);center.addStretch();ev.addLayout(center);ev.addStretch();self.history_stack.addWidget(empty)
        self.history=QTableWidget(0,5);self.history.setAccessibleName('任务历史列表');self.history.setHorizontalHeaderLabels(['任务','状态','进度','创建时间','最近消息']);self.history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);self.history.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection);self.history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);self.history.verticalHeader().setVisible(False);self.history.setShowGrid(False);self.history.setAlternatingRowColors(True);self.history.setWordWrap(False)
        self.history.setTextElideMode(Qt.TextElideMode.ElideRight);self.history.verticalHeader().setDefaultSectionSize(46)
        for col,width in enumerate((160,86,65,138)):
            self.history.horizontalHeader().setSectionResizeMode(col,QHeaderView.ResizeMode.Interactive);self.history.setColumnWidth(col,width)
        self.history.horizontalHeader().setSectionResizeMode(4,QHeaderView.ResizeMode.Stretch);self.history.horizontalHeader().setMinimumSectionSize(55)
        self.history.setMinimumHeight(160);self.history.doubleClicked.connect(self.show_details);self.history.itemSelectionChanged.connect(self.update_history_actions);self.history_stack.addWidget(self.history);v.addWidget(self.history_stack,1)
        row,index=self.action_row(v,'选择任务以查看结果')
        self.details_button=button('查看详情',self.show_details);self.open_result_button=button('打开结果',self.open_result,symbol='play');self.retry_button=button('重新提交',self.retry_job);self.cancel_selected_button=button('取消任务',self.cancel_selected);self.cancel_selected_button.setObjectName('danger')
        self.history_actions_grid=QGridLayout();row.addLayout(self.history_actions_grid)
        for i,action in enumerate((self.details_button,self.open_result_button,self.retry_button,self.cancel_selected_button)):self.history_actions_grid.addWidget(action,0,i);action.setEnabled(False)
        self._action_hints[id(v)].hide()
        self.history_timer=QTimer(self);self.history_timer.setSingleShot(True);self.history_timer.setInterval(220);self.history_timer.timeout.connect(self.refresh_history)
        self.history_search.textChanged.connect(self.history_filter_changed);self.history_filter.currentIndexChanged.connect(self.history_filter_changed)
        self.history_enter=QShortcut(QKeySequence('Return'),self.history);self.history_enter.setContext(Qt.ShortcutContext.WidgetShortcut);self.history_enter.activated.connect(self.show_details)
    def update_history_actions(self):
        if not hasattr(self,'details_button'):return
        job=self.selected_job();active=bool(job and job['state'] in ('running','queued'))
        self.details_button.setEnabled(bool(job));self.retry_button.setEnabled(bool(job) and not active);self.cancel_selected_button.setEnabled(active)
        self.open_result_button.setEnabled(bool(job and any(Path(path).exists() for path in job['result'].get('outputs',[]))))
        self.remove_history_action.setEnabled(bool(job) and not active) if hasattr(self,'remove_history_action') else None
        self.retry_button.setText('重试未完成项' if job and (job['state']=='partial' or task_errors(job)) else '重新提交')
    def make_settings(self):
        return self.build_settings_v2()
    def save_settings(self):
        from transcribe import validate_model
        path=self.model_edit.text().strip()
        try:validate_model(path)
        except AppError as exc:return self.show_error(exc.message,exc.detail)
        self.store.set('model_path',path);self.notify('模型设置已保存。','success');self.update_components();self.update_model_state();return True

    def update_components(self):
        from transcribe import validate_model
        parts=[]
        for tool in ('ffmpeg','ffprobe'):
            try:tool_path(tool);parts.append(tool+'：已找到')
            except AppError:parts.append(tool+'：缺失')
        try:
            model=validate_model(self.store.get('model_path',''));size=(model/'model.bin').stat().st_size/1048576
            parts.append(f'语音模型：结构完整，加载将在转录时验证（{size:.0f} MB）')
        except AppError as exc:parts.append('语音模型：'+exc.message)
        self.component_label.setText('发布者：'+APP_PUBLISHER+' · 版本 '+APP_VERSION+'\n'+'\n'.join(parts))

    def submit_files(self,kind,files,params):
        paths=files.paths()
        if not paths:return self.show_error('请先添加文件')
        self.enqueue(kind,dict(params,files=paths))
    def enqueue(self,kind,params,*,output_override=None):
        if self.closing:return self.show_error('程序正在关闭，请稍后重新打开再提交任务')
        if kind in ('download','inspect'):params=dict(params,auth_directory=str(self.store.directory))
        output=str(output_override).strip() if output_override is not None else self.output_edit.text().strip()
        if not output:self.output_edit.setFocus();return self.show_error('请先设置输出文件夹',output_error=True)
        required=list(params.get('files',[]))
        if kind=='convert' and params.get('format') in ('mp3','wav','flac','m4a'):
            if self.known_silent_inputs(required):return self.show_error('所选文件中有视频没有音轨，请改选视频格式或移除该文件。')
        if kind=='merge':
            if not params.get('video','').strip():self.merge_video.setFocus();return self.show_error('请先选择主视频文件')
            required+=[params['video']]+params.get('audios',[])+params.get('subtitles',[])
            if not params.get('audios') and not params.get('subtitles'):return self.show_error('请至少添加一个附加音频或字幕文件')
        if kind=='transcribe':
            if not params.get('file','').strip():self.transcribe_file.setFocus();return self.show_error('请先选择要识别的媒体文件')
            required.append(params['file'])
        if kind=='edit':required += [params[k] for k in ('watermark','intro','outro','lut_path') if params.get(k)]
        if kind=='edit' and any(float(params.get(k,0))%2 for k in ('width','height')):return self.show_error('输出宽度和高度必须为偶数；0 表示自动计算。')
        if kind=='convert':
            images={'.png','.jpg','.jpeg','.webp','.bmp','.gif','.tif','.tiff'};fmt=params.get('format')
            if any((Path(p).suffix.lower() in images)!=(fmt in ('png','jpeg','webp')) for p in params.get('files',[])):
                return self.show_error('图片与音视频请分开转换，并选择相应的输出格式。')
        for path in required:
            if not Path(path).expanduser().is_file():return self.show_error('找不到输入文件，请重新选择：'+Path(path).name,str(path))
        try:
            folder=Path(output).expanduser().resolve();folder.mkdir(parents=True,exist_ok=True)
            test=folder/('.可写检查_'+str(time.time_ns()));test.write_bytes(b'');test.unlink()
        except (OSError,ValueError) as exc:
            from common import filesystem_error
            message=filesystem_error(exc,'输出位置不是可写的文件夹，请选择其他位置。').message if isinstance(exc,OSError) else '输出路径无效，请重新选择。'
            return self.show_error(message,str(exc),output_error=output_override is None)
        self.clear_form_error(force=True)
        params=dict(params,output_dir=str(folder))
        for pending_id in ([self.active_id] if self.active_id else [])+self.queue:
            pending=self.store.job(pending_id)
            if pending and pending['state'] in ('queued','running') and pending['kind']==kind and pending['params']==params:
                self.notify('相同任务已在处理中或等待队列中，无需重复提交');return pending_id
        if output_override is None:
            self.store.set('output_dir',str(folder));self.output_edit.setText(str(folder))
        inputs=params.get('files') or params.get('urls') or [params.get('file') or params.get('video') or KINDS[kind]]
        first=inputs[0];name=Path(first).name if not str(first).startswith(('http://','https://')) else str(first)
        title=name[:80]+(f' 等 {len(inputs)} 项' if len(inputs)>1 else '')+' · '+KINDS[kind]
        job_id=self.store.add_job(kind,title,params);self._draft_submissions[job_id]=self.form_snapshot(kind) if output_override is None else {};self.queue.append(job_id);self.refresh_history()
        self.notify('已加入队列，将在当前任务结束后自动处理' if self.worker else '任务已提交，正在开始处理','success');self.start_next();return job_id
    def start_next(self):
        if self.worker or not self.queue:return
        job_id=self.queue.pop(0);job=self.store.job(job_id)
        if not job or job['state']!='queued':return self.start_next()
        self.active_id=job_id;self._display_progress=0;self.store.update(job_id,state='running',message='正在准备');self.bar.setRange(0,0);self.bar.show();self.cancel_button.show();self.cancel_button.setEnabled(True);self.result_button.hide();self.progress_text.setText('准备中');self.status_panel.show()
        worker=Worker(job['kind'],job['params']);self.worker=worker
        self.refresh_auth()
        worker.progress.connect(self.on_progress);worker.result.connect(self.on_result);worker.error.connect(self.on_error);worker.finished.connect(self.on_finished)
        self.status.setText('正在准备任务');self.refresh_history();worker.start()
    def on_progress(self,percent,message):
        value=max(getattr(self,'_display_progress',0),max(0,min(99,int(percent))));self._display_progress=value
        if value>0:self.bar.setRange(0,100);self.bar.setValue(value)
        self.progress_text.setText(f'{value}%' if value else '处理中');self.status.setText(message);self.status.setToolTip(message)
        if self.active_id and time.monotonic()-self.last_progress>.5:
            self.store.update(self.active_id,progress=percent,message=message);self.last_progress=time.monotonic();self.refresh_history()
    def on_result(self,result):
        message=result.get('summary','任务已完成');state='cancelled' if result.get('cancelled') else 'partial' if result.get('partial') else 'done'
        changes=dict(state=state,progress=100 if state=='done' else 0,message=message,result=result,detail=result.get('diagnostics',''))
        items=result.get('metadata',{}).get('items',[])
        if items and isinstance(items[0],dict) and items[0].get('title'):
            job=self.store.job(self.active_id);changes['title']=items[0]['title'][:80]+(f' 等 {len(items)} 项' if len(items)>1 else '')+' · '+KINDS[job['kind']]
        self.store.update(self.active_id,**changes)
        self.mark_submitted(self.store.job(self.active_id))
        self.last_job_id=self.active_id;self.status.setText(message);self.status.setToolTip(message);self.bar.setRange(0,100);self.bar.setValue(100 if state=='done' else 0);self.bar.setVisible(state=='done');self.status_panel.show();self.progress_text.setText(STATES[state]);self.result_button.setText('查看结果');self.result_button.show();self.feedback.hide();self.refresh_history()
    def on_error(self,message,detail,cancelled):
        self.store.update(self.active_id,state='cancelled' if cancelled else 'failed',message=message,detail=detail);self.last_job_id=self.active_id;self.status.setText(message);self.status.setToolTip(message)
        self.bar.setRange(0,100);self.bar.hide();self.status_panel.show();self.status.setText('');self.progress_text.setText('已取消' if cancelled else '失败');self.result_button.setText('查看详情');self.result_button.show();self.refresh_history()
        if not cancelled:self.notify(message,'error')
        if 'wechat_auth_required' in detail:
            self.auth_status.setText('元宝授权需要更新 · 请点击“重新登录”')
    def on_finished(self):
        if self._picker_job is not None and self._picker_job==self.active_id:
            completed=self._picker_job
            self._picker_job=None
            QTimer.singleShot(0,lambda:self.show_completed_picker(completed))
        old=self.worker;self.worker=None;self.active_id=None;self.cancel_button.setEnabled(False);self.cancel_button.hide();self.refresh_history()
        if old:old.deleteLater()
        self.refresh_auth()
        if self.closing:QTimer.singleShot(0,self.close)
        else:QTimer.singleShot(50,self.start_next)
    def cancel_current(self):
        if self.worker:self.worker.cancel.set();self.status.setText('正在取消，请等待当前处理安全结束…');self.cancel_button.setEnabled(False)
    def refresh_history(self,*_):
        if not hasattr(self,'history'):return
        active=int(bool(self.worker))+len(self.queue);self.quick_history.hide()
        downloaded=self.store.downloaded_media_count();caption=f'任务记录，已下载 {downloaded} 个媒体'
        item=self.navigation.item(1);item.setData(Qt.ItemDataRole.UserRole+1,downloaded);item.setData(Qt.ItemDataRole.AccessibleTextRole,caption)
        item.setToolTip(f'任务记录（Alt+7）\n已下载 {downloaded} 个媒体，按保留记录中的媒体输出路径去重。不含解析、转换、字幕或失败项。清理记录会同步更新，文件后来移动或删除不影响历史事实。')
        if self.pages.currentIndex()==0:self.refresh_recent_tasks()
        if self.pages.currentIndex()!=6:return
        selected=self.selected_job();selected_id=selected['id'] if selected else None
        query=self.history_search.text().strip();mode=self.history_filter.currentData()
        rows,count,self._history_page,counts=self.store.query_jobs(query,mode,self._history_page,self._history_size)
        total=sum(counts.values());done=counts.get('done',0);problems=sum(counts.get(k,0) for k in ('failed','interrupted','partial'))
        self.history_summary.setText(f'匹配 {count} 项 · 共 {total} 项任务 · 已下载 {downloaded} 个媒体' if query or mode!='all' else f'已下载 {downloaded} 个媒体 · 共 {total} 项任务 · {active} 项进行中 · {done} 项已完成 · {problems} 项需处理')
        pages=max(1,(count+self._history_size-1)//self._history_size);self.history_page_label.setText(f'第 {self._history_page+1} / {pages} 页')
        self.history_prev.setEnabled(self._history_page>0);self.history_next.setEnabled(self._history_page+1<pages)
        self.history_stack.setCurrentIndex(1 if rows else 0)
        self.history_empty_title.setText('没有符合条件的任务' if total else '还没有任务');self.history_empty_hint.setText('更换关键词或清除筛选后重试。' if total else '从左侧选择功能，添加链接或文件后开始处理。');self.history_empty_action.show();self.history_empty_action.setText('清除筛选' if total else '添加下载任务')
        self.history_toolbar.setVisible(bool(total));self.history_summary.setVisible(bool(total))
        for c in (self.history_prev,self.history_next,self.history_page_label):c.setVisible(pages>1)
        self._page_meta[6]['bar'].setVisible(bool(rows));self.sync_action_height()
        if hasattr(self,'remove_history_action'):self.clear_history_action.setEnabled(self.store.has_finished())
        self.set_history_columns()
        signature=tuple((j['id'],j['updated'],j['progress'],j['state'],j['title'],j['message'],len(j['result'].get('outputs',[]))) for j in rows)
        if self._history_signature==signature:return
        self._history_signature=signature;position=self.history.verticalScrollBar().value();self.history.blockSignals(True);self.history.setUpdatesEnabled(False);self.history.setRowCount(len(rows))
        self.history.clearSelection();self.history.setCurrentCell(-1,-1)
        from datetime import datetime
        for i,job in enumerate(rows):
            stamp=datetime.fromisoformat(job['created']);created=('今天 '+stamp.strftime('%H:%M') if stamp.date()==datetime.now().date() else stamp.strftime('%m-%d %H:%M'))
            progress='—' if job['state'] in ('queued','cancelled','interrupted','partial') or job['state']=='failed' and job['progress']<=0 else '处理中' if job['state']=='running' and job['progress']<=0 else f"{max(0,min(100,job['progress'])):.0f}%"
            display_title=job['title'].rsplit(' · ',1)[0]
            if display_title.startswith(('http://','https://')):
                p=QUrl(display_title);display_title=p.host()+' / '+unquote(p.path()).strip('/').rsplit('/',1)[-1]
            values=[display_title,STATES.get(job['state'],'未知状态'),progress,created,job['message'] or '等待处理']
            for j,value in enumerate(values):
                item=QTableWidgetItem(value);item.setData(Qt.ItemDataRole.UserRole,job['id']);item.setToolTip(job['created'].replace('T',' ') if j==3 else job['title']+'\n'+job['created'].replace('T',' ')+' · '+progress if j==0 else value)
                if j==1:
                    item.setForeground(QColor({'done':'#08765b','failed':'#a22e35','partial':'#875500','interrupted':'#875500','running':COLORS['primary']}.get(job['state'],'#59677d')))
                if j in (1,2):item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.history.setItem(i,j,item)
            if job['id']==selected_id:self.history.selectRow(i)
        self.history.verticalScrollBar().setValue(position);self.history.setUpdatesEnabled(True);self.history.blockSignals(False);self.update_history_actions()

    def selected_job(self):
        if not hasattr(self,'history') or self.history.currentRow()<0 or not self.history.selectedItems():return None
        item=self.history.item(self.history.currentRow(),0);return self.store.job(item.data(Qt.ItemDataRole.UserRole)) if item else None
    def show_details(self,*_,job_id=None):
        job=self.store.job(job_id) if job_id else self.selected_job()
        if job:ResultDialog(self,job).exec()

    def open_result(self):
        job=self.selected_job()
        if not job:return
        files=[Path(p) for p in job['result'].get('outputs',[]) if Path(p).is_file()]
        if not files:return self.show_error('结果文件已移动或删除，请在任务详情中查看原路径。')
        if len(files)>1:return self.show_details(job_id=job['id'])
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(files[0]))):self.show_error('无法打开结果，请在详情中复制路径后手动打开。')

    def edit_transcript(self,job=None):
        job=job if isinstance(job,dict) else self.selected_job()
        if not job or job['kind']!='transcribe':return self.show_error('请先选择一个已完成的语音转文字任务。')
        try:TranscriptDialog(self,job).exec()
        except (AppError,OSError) as exc:self.show_error(exc.message if isinstance(exc,AppError) else '无法读取文字稿文件',str(exc))

    def retry_job(self,job=None):
        job=job if isinstance(job,dict) else self.selected_job()
        if job and job['state'] not in ('running','queued'):
            try:params=retry_parameters(job)
            except AppError as exc:return self.show_error(exc.message)
            original_output=params.pop('output_dir',None)
            self.enqueue(job['kind'],params,output_override=original_output)

    def cancel_selected(self):
        job=self.selected_job()
        if not job:return
        if job['id']==self.active_id:self.cancel_current()
        elif job['state']=='queued':self.store.update(job['id'],state='cancelled',message='等待中的任务已取消');self.queue=[x for x in self.queue if x!=job['id']];self.refresh_history()
    def closeEvent(self,event):
        if self.worker:
            if not self.closing:
                box=QMessageBox(self);box.setWindowTitle('任务尚未结束');box.setText('关闭程序会取消当前任务和等待中的任务。是否继续？');yes=box.addButton('取消任务并关闭',QMessageBox.ButtonRole.AcceptRole);keep=box.addButton('继续处理',QMessageBox.ButtonRole.RejectRole);box.setDefaultButton(keep);box.setEscapeButton(keep);box.exec()
                if box.clickedButton()!=yes:event.ignore();return
                self.closing=True
                for id in self.queue:self.store.update(id,state='cancelled',message='关闭程序时取消')
                self.queue.clear();self.cancel_current()
            event.ignore();return
        if self.preview_worker or self.convert_info_worker:
            self.closing=True
            for pending in (self.preview_worker,self.convert_info_worker):
                if pending:pending.cancel.set()
            self.status.setText('正在结束本地媒体读取…');event.ignore();return
        self.save_workspace()
        if hasattr(self,'draft_timer'):self.draft_timer.stop()
        if hasattr(self,'history_timer'):self.history_timer.stop()
        self.store.close();event.accept()

class ChineseUiTranslator(QTranslator):
    """补齐 Qt 自带中文目录中仍为空的常用文件对话框标签。"""
    def translate(self, context, sourceText, disambiguation=None, n=-1):
        text=sourceText.replace('&','')
        translations={'Look in:':'所在位置：','Files of type:':'文件类型：',
            'File name:':'文件名：','Directory:':'文件夹：','Open':'打开','Save':'保存',
            'Cancel':'取消','Choose':'选择','Select':'选择','Back':'返回','Forward':'前进',
            'Parent Directory':'上级目录','List View':'列表视图','Detail View':'详细视图',
            'New Folder':'新建文件夹','Create New Folder':'新建文件夹','Show hidden files':'显示隐藏文件',
            'Rename':'重命名','Delete':'删除','Name':'名称','Size':'大小','Type':'类型',
            'Date Modified':'修改日期','Undo':'撤销','Redo':'重做','Cut':'剪切','Copy':'复制',
            'Paste':'粘贴','Select All':'全选','Close':'关闭','OK':'确定','Yes':'是','No':'否'}
        return translations.get(text) or super().translate(context,sourceText,disambiguation,n) or sourceText

def create_application():
    if not QApplication.instance():QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app=QApplication.instance() or QApplication(sys.argv[:1]);app.setApplicationName(APP_NAME);app.setApplicationVersion(APP_VERSION);app.setOrganizationName(APP_PUBLISHER);QLocale.setDefault(QLocale('zh_CN'))
    for fontfile in (ROOT/'fonts/NotoSansSC.ttf',Path('C:/Windows/Fonts/msyh.ttc')):
        if fontfile.is_file():QFontDatabase.addApplicationFont(str(fontfile))
    app.setFont(QFont('Microsoft YaHei UI',10));app.setWindowIcon(QIcon(str(ROOT/'assets/app.ico')));app.setStyle('Fusion')
    palette=QPalette()
    for role,color in [(QPalette.ColorRole.Window,'#fff9f6'),(QPalette.ColorRole.WindowText,'#1d293d'),(QPalette.ColorRole.Base,'#ffffff'),(QPalette.ColorRole.AlternateBase,'#fffaf7'),(QPalette.ColorRole.Text,'#1d293d'),(QPalette.ColorRole.Button,'#ffffff'),(QPalette.ColorRole.ButtonText,'#34435c'),(QPalette.ColorRole.Highlight,'#fceaf0'),(QPalette.ColorRole.HighlightedText,'#90233d'),(QPalette.ColorRole.PlaceholderText,'#625959'),(QPalette.ColorRole.ToolTipBase,'#22314b'),(QPalette.ColorRole.ToolTipText,'#ffffff')]:palette.setColor(role,QColor(color))
    app.setPalette(palette);app.setStyleSheet(STYLE)
    translator=QTranslator(app);path=QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load('qtbase_zh_CN',path):app.installTranslator(translator)
    app._translator=translator
    app._chinese_fallback=ChineseUiTranslator(app);app._chinese_fallback.load('qtbase_zh_CN',path);app.installTranslator(app._chinese_fallback)
    return app

def main():
    if '--douyu-sign' in sys.argv:
        from douyu_sign import run_probe
        args=sys.argv[sys.argv.index('--douyu-sign')+1:]
        return run_probe(args[0],args[1])
    from network_config import configure_network
    configure_network()
    if '--anonymous-probe' in sys.argv:
        from anonymous_browser import run_probe
        args=sys.argv[sys.argv.index('--anonymous-probe')+1:]
        return run_probe(args[0],args[1])
    app=create_application()
    from storage import data_directory
    if '--yuanbao-login' in sys.argv:
        from yuanbao_login import YuanbaoLogin
        dialog=YuanbaoLogin(data_directory());result=dialog.exec();dialog.dispose()
        return 0 if result==QDialog.DialogCode.Accepted else 1
    from single_instance import InstanceGuard
    guard=InstanceGuard(data_directory())
    if not guard.acquire():
        if not guard.activate_existing():
            box=QMessageBox();box.setWindowTitle(APP_NAME);box.setText('程序已经在运行，请从任务栏打开已有窗口。');box.addButton('知道了',QMessageBox.ButtonRole.AcceptRole);box.exec()
        return 0
    try:
        window=Window();guard.bind(window);test_desktop.install_url_capture(app);window.show();test_desktop.confirm_window(window);return app.exec()
    finally:guard.close()

if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(main())
