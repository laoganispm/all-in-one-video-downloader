"""工作区的草稿、记录管理、结果衔接和可访问交互。"""
from pathlib import Path
from urllib.parse import urlsplit,unquote
from PySide6.QtCore import Qt,QTimer,QSignalBlocker
from PySide6.QtGui import QColor,QPalette,QDesktopServices
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFrame,QPushButton,QLineEdit,
    QPlainTextEdit,QComboBox,QCheckBox,QAbstractSpinBox,QMessageBox,QMenu,QTabWidget,QFormLayout,QDialog)
from ui_theme import card,label,button,polish
from common import ROOT,APP_VERSION,APP_NAME,APP_PUBLISHER,AppError
from ui_dialogs import AdaptiveDialog as QDialog,AdaptiveMessageBox as QMessageBox,ActionRow,scroll_body

from PySide6.QtWidgets import QApplication,QTabBar,QToolButton,QAbstractButton,QAbstractItemView,QScrollArea,QStyledItemDelegate

class NavBadge(QStyledItemDelegate):
    def paint(self,painter,option,index):
        super().paint(painter,option,index)
        count=index.data(Qt.ItemDataRole.UserRole+1)
        if count is None:return
        painter.save()
        try:
            area=option.rect.adjusted(0,0,-10,0)
            font=option.font;font.setPixelSize(14 if area.width()>=210 else 12)
            painter.setFont(font);painter.setPen(QColor('#783427'))
            text=f'已下载 {count}' if count<100000 else f'已下载 {count//10000}万+'
            painter.drawText(area,Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,text)
        finally:painter.restore()

class FoldSection(QFrame):
    def __init__(self,title):
        super().__init__();self.setObjectName('card')
        layout=QVBoxLayout(self);layout.setContentsMargins(16,8,16,10);layout.setSpacing(0)
        self.toggle=button(title+'　展开',ghost=True);self.toggle.setCheckable(True);self.toggle.setAccessibleName(title+'，已收起')
        self.body=QWidget();self.content=QVBoxLayout(self.body);self.content.setContentsMargins(4,8,4,6);self.content.setSpacing(12)
        self.toggle.toggled.connect(lambda on:self.toggle.setText(title+('　收起' if on else '　展开')))
        self.toggle.toggled.connect(self.body.setVisible)
        self.toggle.toggled.connect(lambda on:self.toggle.setAccessibleName(title+('，已展开' if on else '，已收起')))
        layout.addWidget(self.toggle);layout.addWidget(self.body);self.body.hide()
    def reveal(self):self.toggle.setChecked(True)
def fold_card(title):
    frame=FoldSection(title)
    return frame,frame.content

class WorkspaceUX:
    def setup_workspace_ux(self):
        self.quick_history.hide();self.context_badge.hide()
        self.status_panel.setVisible(bool(self.worker))
        self._draft_submissions={}
        self.ux_palette()
        self.fix_tab_order()
        self.configure_history_management()
        self.refresh_auth()
        self.refresh_history()
    def ux_palette(self):
        from PySide6.QtWidgets import QAbstractItemView
        for widget in [self,*self.findChildren(QWidget)]:
            pal=widget.palette()
            for group in (QPalette.ColorGroup.Active,QPalette.ColorGroup.Inactive):
                pal.setColor(group,QPalette.ColorRole.PlaceholderText,QColor('#625959'))
                pal.setColor(group,QPalette.ColorRole.Window,QColor('#fff9f6'))
                pal.setColor(group,QPalette.ColorRole.AlternateBase,QColor('#fffaf7'))
            widget.setPalette(pal)
    def fix_tab_order(self):
        for scroll in self.pages.findChildren(QScrollArea):scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for edit in self.findChildren(QLineEdit):
            if not edit.isClearButtonEnabled():continue
            for btn in edit.findChildren(QToolButton):
                name='清空'+(edit.accessibleName() or edit.placeholderText() or '输入')
                btn.setAccessibleName(name);btn.setToolTip(name)
                if btn.defaultAction():btn.defaultAction().setText(name)
    def visible_tab_order(self):
        def controls(root):
            items=[]
            for c in root.findChildren(QWidget):
                if not isinstance(c,(QAbstractButton,QLineEdit,QPlainTextEdit,QAbstractSpinBox,QAbstractItemView,QComboBox,QTabBar)):continue
                if not c.isVisible() or not c.isEnabled() or c.window()!=self:continue
                if not c.focusPolicy() & Qt.FocusPolicy.TabFocus:continue
                if isinstance(c,QLineEdit) and isinstance(c.parentWidget(),(QComboBox,QAbstractSpinBox)):continue
                if isinstance(c,QToolButton) and isinstance(c.parentWidget(),(QLineEdit,QTabBar)):continue
                pt=c.mapTo(root,c.rect().topLeft())
                items.append((pt.y(),pt.x(),c))
            items.sort(key=lambda v:v[0])
            while items:
                top=items[0][0];row=[]
                while items and items[0][0]-top<10:row.append(items.pop(0))
                yield from (v[2] for v in sorted(row,key=lambda v:v[1]))
        return [self.navigation,*controls(self.pages.currentWidget()),*controls(self.output_panel),
                *controls(self.action_host),*controls(self.status_panel)]
    def focusNextPrevChild(self,forward):
        if not getattr(self,'_ready',False):return super().focusNextPrevChild(forward)
        order=self.visible_tab_order()
        here=QApplication.focusWidget()
        if here not in order and here and here.parentWidget() in order:here=here.parentWidget()
        if here not in order:return super().focusNextPrevChild(forward)
        dest=order[(order.index(here)+(1 if forward else -1))%len(order)]
        dest.setFocus(Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason)
        def reveal():
            if not dest.isVisible() or not dest.hasFocus():return
            parent=dest.parentWidget()
            while parent and parent!=self:
                if isinstance(parent,QScrollArea):
                    viewport=parent.viewport()
                    y=dest.mapTo(viewport,dest.rect().topLeft()).y()
                    bar=parent.verticalScrollBar()
                    if y<6:bar.setValue(bar.value()+y-6)
                    elif y+dest.height()+6>viewport.height():
                        bar.setValue(bar.value()+y+dest.height()+6-viewport.height())
                parent=parent.parentWidget()
        reveal();QTimer.singleShot(0,dest,reveal)
        return True
    def clear_completed_marker_for_sender(self):
        if not self._ready or self._restoring:return
        page=self.pages.currentIndex()
        if page>=6:return
        kind=('download','convert','edit','merge','transcribe','checksum')[page]
        sender=self.sender()
        controls=[getattr(self,k) for k in self.form_snapshot(kind)]+[self.output_edit]
        if sender is not None and sender in controls:
            forms=self.store.get('submitted_forms',{})
            if kind in forms:
                forms.pop(kind);self.store.set('submitted_forms',forms)
    def clear_finished_status(self):
        if self.worker:return
        self.status_panel.hide();self.bar.hide();self.result_button.hide()
        self.progress_text.clear();self.status.clear()
    def form_snapshot(self,kind):
        keys={
         'download':['urls','download_mode','download_quality','playlist','playlist_limit','download_subtitles'],
         'convert':['convert_files','convert_format'],
         'edit':['edit_files','trim_start','trim_end','speed','mute','silence','silence_seconds','mirror','edit_width','edit_height','lock_ratio','brightness','watermark','opacity','intro','outro','lut'],
         'merge':['merge_video','merge_audio','merge_sub','keep_audio','merge_format'],
         'transcribe':['transcribe_file','transcribe_language'],
         'checksum':['checksum_files'],
        }.get(kind,[])
        out={}
        for key in keys:
            c=getattr(self,key)
            if hasattr(c,'paths'):v=c.paths()
            elif isinstance(c,QPlainTextEdit):v=c.toPlainText()
            elif isinstance(c,QLineEdit):v=c.text()
            elif isinstance(c,QComboBox):v=c.currentData()
            elif isinstance(c,QAbstractSpinBox):v=c.value()
            else:v=c.isChecked()
            out[key]=v
        return out
    def mark_submitted(self,job):
        if job and job['state']=='done':
            snap=self._draft_submissions.pop(job['id'],None)
            if snap:
                forms=self.store.get('submitted_forms',{});forms[job['kind']]=snap
                self.store.set('submitted_forms',forms);self.save_workspace()
    def filter_saved_draft(self,data):
        input_keys={'urls','convert_files','edit_files','merge_video','merge_audio','merge_sub','transcribe_file','checksum_files'}
        for snap in self.store.get('submitted_forms',{}).values():
            if snap and all(data.get(k)==v for k,v in snap.items()):
                for k in input_keys.intersection(snap):data[k]=[] if isinstance(data.get(k),list) else ''
        return data
    @staticmethod
    def meaningful_draft(data):
        return any(data.get(k)for k in ['urls','convert_files','edit_files','merge_video','merge_audio','merge_sub','transcribe_file','checksum_files'])
    def confirm_local(self,title,text,action):
        box=QMessageBox(self);box.setWindowTitle(title);box.setText(text)
        yes=box.addButton(action,QMessageBox.ButtonRole.DestructiveRole)
        no=box.addButton('保留',QMessageBox.ButtonRole.RejectRole);box.setDefaultButton(no);box.setEscapeButton(no);box.exec()
        return box.clickedButton()==yes
    def clear_workspace_draft(self):
        if not self.confirm_local('清空工作区草稿','清空当前输入和已保存的工作区草稿。处理参数、任务记录、结果文件和账号授权会保留。','清空草稿'):return
        self._restoring=True
        self.urls.clear()
        for name in ('convert_files','edit_files','merge_audio','merge_sub','checksum_files'):getattr(self,name).clear_button.click()
        for name in ('merge_video','transcribe_file','watermark','intro','outro','lut'):getattr(self,name).clear()
        self._restoring=False;self.store.delete_setting('workspace_draft');self.store.delete_setting('submitted_forms')
        self.draft_timer.stop();self.clear_finished_status();self.notify('工作区草稿已清空，任务和结果文件已保留。','success')
    def toggle_draft_saving(self,on):
        self.store.set('remember_draft',bool(on))
        if not on:self.store.delete_setting('workspace_draft')
        else:self.save_workspace()
    def configure_history_management(self):
        menu=QMenu(self)
        self.remove_history_action=menu.addAction('移除所选记录')
        self.clear_history_action=menu.addAction('清空全部已结束记录')
        self.remove_history_action.triggered.connect(lambda:self.remove_history(False))
        self.clear_history_action.triggered.connect(lambda:self.remove_history(True))
        self.manage_history_button.setMenu(menu)
    def remove_history(self,all_finished=False):
        job=self.selected_job()
        ids=self.store.finished_ids() if all_finished else [job['id']]if job and job['state'] not in ('queued','running')else []
        if not ids:return
        n=len(ids)
        scope='包括当前筛选范围外的记录。' if all_finished and (self.history_search.text().strip() or self.history_filter.currentData()!='all') else ''
        if not self.confirm_local('移除任务记录',scope+f'将移除 {n} 条已结束的任务记录及其校对草稿。输出文件、正在处理的任务和账号授权会保留。','移除记录'):return
        removed=self.store.remove_finished(ids)
        if self.last_job_id in ids:self.last_job_id=None;self.clear_finished_status()
        self._history_signature=None;self._recent_signature=None;self.refresh_history()
        self.notify(f'已移除 {removed} 条记录，输出文件已保留。','success')
    def reset_history_filters(self):
        self.history_search.clear();self.history_filter.setCurrentIndex(0);self._history_page=0;self.refresh_history()
    def empty_history_action(self):
        if self.store.count_jobs():self.reset_history_filters()
        else:self.go_page(0)
    def route_result_file(self,path,target):
        p=Path(path) if path else None
        if not p or not p.is_file():return self.show_error('文件已移动或删除，请重新选择。')
        suffix=p.suffix.lower()
        video={'.mp4','.mkv','.mov','.avi','.webm','.m4v','.ts','.flv','.mpg','.mpeg','.m2ts','.mts'}
        audio={'.mp3','.m4a','.aac','.wav','.flac','.ogg','.opus'}
        if target in ('edit','merge')and suffix not in video:return self.show_error('此操作需要视频文件。')
        if target=='transcribe'and suffix not in video|audio:return self.show_error('请选择含有声音的视频或音频文件。')
        if target in ('convert','edit','checksum'):
            existing=getattr(self,{'convert':'convert_files','edit':'edit_files','checksum':'checksum_files'}[target]).paths()
        else:existing=[getattr(self,{'merge':'merge_video','transcribe':'transcribe_file'}[target]).text()]
        if any(x and Path(x)!=p for x in existing):
            if not self.confirm_local('替换当前输入','该工具中已有其他输入。改用所选文件后仍需确认参数再开始，原始文件会保留。','使用所选文件'):return
        self.go_page(target)
        if target in ('convert','edit','checksum'):
            files=getattr(self,{'convert':'convert_files','edit':'edit_files','checksum':'checksum_files'}[target])
            files.clear_button.click();files.add([str(p)])
            if target=='edit':self.reset_edit()
        else:getattr(self,{'merge':'merge_video','transcribe':'transcribe_file'}[target]).setText(str(p))
        self.notify('文件已带入，请确认参数后开始处理。','success')
    def sync_action_height(self):
        if getattr(self,'_action_resize_pending',False):return
        self._action_resize_pending=True
        def apply():
            self._action_resize_pending=False
            i=self.pages.currentIndex();bar=self._page_meta[i]['bar']
            visible=i<7 and not bar.isHidden()
            self.action_host.setVisible(visible)
            if visible:
                layout=bar.layout();layout.activate();h=layout.heightForWidth(bar.width())
                self.action_host.setFixedHeight(max(layout.sizeHint().height(),h if h>0 else 0))
        QTimer.singleShot(0,apply)
    def adapt_small_workspace(self):
        self.sync_action_height()
        compact=self.width()<860
        self.workspace_layout.setSpacing(4 if self.height()<600 else 12)
        self.page_subtitle.setVisible(bool(self.page_subtitle.text())and self.height()>=560)
        self.page_title.setToolTip(self.page_subtitle.text())
        self.workspace_layout.setContentsMargins(14 if compact else 24,14 if compact else 24,14 if compact else 24,10 if compact else 16)
        low=self.height()<550
        if low:self.workspace_layout.setContentsMargins(16,10,16,8)
        for widget in (self.urls.parentWidget(),self.download_mode.parentWidget()):
            layout=widget.layout()
            if not hasattr(layout,'normal_margins'):layout.normal_margins=(layout.contentsMargins(),layout.spacing())
            if low:layout.setContentsMargins(12,7,12,7);layout.setSpacing(4)
            else:layout.setContentsMargins(layout.normal_margins[0]);layout.setSpacing(layout.normal_margins[1])
        self.fit_link_box()
        self._page_meta[0]['scroll'].widget().layout().setSpacing(6 if low else 14)
        if low!=getattr(self,'_short',None):
            self._short=low;self.update_download_options()
        self.output_panel.layout().setContentsMargins(*( (10,5,10,5) if low else (14,10,12,10) ))
        self.download_options_row.setDirection(QHBoxLayout.Direction.TopToBottom if compact else QHBoxLayout.Direction.LeftToRight)
        actions=(self.details_button,self.open_result_button,self.retry_button,self.cancel_selected_button)
        if compact!=getattr(self,'_compact_history_actions',None):
            for c in actions:self.history_actions_grid.removeWidget(c)
            for i,c in enumerate(actions):self.history_actions_grid.addWidget(c,i//2 if compact else 0,i%2 if compact else i)
            self._compact_history_actions=compact
        grid=self.output_panel.layout()
        small=compact and low
        self.output_caption.setVisible(not small)
        self.open_output_button.setText('打开' if small else '打开文件夹')
        self.open_output_button.setAccessibleName('打开文件夹')
        self.open_output_button.setToolTip('打开保存位置')
        self.choose_output_button.setToolTip('更改保存位置')
        if (compact,small)!=getattr(self,'_compact_output',None):
            for c in (self.output_caption,self.output_edit,self.choose_output_button,self.open_output_button):grid.removeWidget(c)
            if compact and not small:
                grid.addWidget(self.output_caption,0,0);grid.addWidget(self.output_edit,0,1,1,3);grid.addWidget(self.choose_output_button,1,2);grid.addWidget(self.open_output_button,1,3)
            else:
                for i,c in enumerate((self.output_caption,self.output_edit,self.choose_output_button,self.open_output_button)):grid.addWidget(c,0,i)
            self._compact_output=(compact,small)
        grid.invalidate()
        self.output_panel.setMinimumHeight(grid.sizeHint().height()+2)
        stack=self.width()-self.sidebar.width()<620
        if stack!=getattr(self,'_stack_edit_time',None):
            for caption,control in self.edit_time_controls:self.edit_time_grid.removeWidget(caption);self.edit_time_grid.removeWidget(control)
            for i,(caption,control) in enumerate(self.edit_time_controls):
                self.edit_time_grid.addWidget(caption,i*2 if stack else 0,0 if stack else i)
                self.edit_time_grid.addWidget(control,i*2+1 if stack else 1,0 if stack else i)
            for i in range(3):self.edit_time_grid.setColumnStretch(i,1 if not stack or i==0 else 0)
            self._stack_edit_time=stack
    def adapt_edit_preview(self):
        side=self.width()>=1180 and self.height()>=760 and bool(self.selected_edit_path())
        if side and self.preview_card.parentWidget()!=self.edit_preview_side:
            self.edit_preview_side.layout().addWidget(self.preview_card);self.preview_card.setSizePolicy(__import__('PySide6.QtWidgets',fromlist=['QSizePolicy']).QSizePolicy.Policy.Preferred,__import__('PySide6.QtWidgets',fromlist=['QSizePolicy']).QSizePolicy.Policy.Maximum)
        elif not side and self.preview_card.parentWidget()==self.edit_preview_side:
            self.edit_form_layout.insertWidget(1,self.preview_card)
        self.edit_preview_side.setVisible(side)
        self.preview_card.setVisible(bool(self.selected_edit_path()))
    def set_history_columns(self):
        if not hasattr(self,'history'):return
        table=self.history
        width=table.viewport().width()
        fm=table.fontMetrics()
        status=fm.horizontalAdvance('部分完成')+36
        progress=max(fm.horizontalAdvance(text) for text in ('处理中','100%','99%'))+32
        date=max(fm.horizontalAdvance(text) for text in ('今天 23:59','12-31 23:59'))+32
        table.setColumnHidden(2,width<status+progress+265)
        table.setColumnHidden(3,width<status+progress+date+300)
        rest=width-status-(0 if table.isColumnHidden(2) else progress)-(0 if table.isColumnHidden(3) else date)
        for i,size in enumerate((max(120,int(rest*.48)),status,progress,date)):
            if not table.isColumnHidden(i) and table.columnWidth(i)!=size:table.setColumnWidth(i,size)
        table.verticalHeader().setDefaultSectionSize(max(46,fm.height()+24))
    def open_model_settings(self):
        self.model_dialog.show();self.model_dialog.raise_();self.model_edit.setFocus()
    def open_diagnostics(self):
        self.update_components()
        self.diagnostic_export_status.clear()
        self.diagnostic_export_status.hide()
        self.diagnostics_dialog.show();self.diagnostics_dialog.raise_()
    def export_diagnostics(self):
        from app import QFileDialog
        from diagnostics import write_report
        import datetime
        picker=QFileDialog(self.diagnostics_dialog,'保存诊断报告')
        picker.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        picker.setNameFilter('诊断报告 (*.json)');picker.setDefaultSuffix('json')
        picker.selectFile('全能视频下载器-诊断-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.json')
        if picker.exec()!=QDialog.DialogCode.Accepted or not picker.selectedFiles():return
        try:write_report(picker.selectedFiles()[0],self.store.directory,overwrite=True)
        except AppError as exc:
            self.diagnostic_export_status.setText('未保存：'+exc.message)
            self.diagnostic_export_status.show()
            return
        self.diagnostic_export_status.setText('已保存')
        self.diagnostic_export_status.show()
    def build_settings_v2(self):
        from ui_theme import SafeComboBox
        from PySide6.QtWidgets import QScrollArea
        from PySide6.QtCore import QUrl
        v=self.page('')
        self.settings_tabs=QTabWidget();self.settings_tabs.setAccessibleName('设置分区');v.addWidget(self.settings_tabs)
        layouts=[]
        for name in ['常规','授权与记录','关于']:
            body=QWidget();l=QVBoxLayout(body);l.setContentsMargins(2,12,6,8);l.setSpacing(12)
            scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);scroll.setWidget(body)
            self.settings_tabs.addTab(scroll,name);layouts.append(l)
        l=layouts[0]
        f,c=card('显示');self.ui_mode=SafeComboBox();self.ui_mode.setAccessibleName('显示模式')
        for title,value in [('标准字号','standard'),('大字模式','large'),('高对比度','contrast')]:self.ui_mode.addItem(title,value)
        self.ui_mode.setCurrentIndex(max(0,self.ui_mode.findData(self.store.get('ui_mode','standard'))));self.ui_mode.currentIndexChanged.connect(self.change_ui_mode)
        c.addWidget(self.ui_mode);l.addWidget(f)
        f,c=card('网络');form=QFormLayout();form.addRow('连接方式',self.network_route);c.addLayout(form);c.addWidget(self.wait_network);l.addWidget(f)
        self.default_output=QLineEdit(self.output_edit.text(),self);self.default_output.hide()
        self.default_output.textChanged.connect(self.output_edit.setText);self.output_edit.textChanged.connect(self.default_output.setText)
        self.default_output.editingFinished.connect(lambda:self.store.set('output_dir',self.default_output.text().strip()))
        l.addStretch()
        l=layouts[1]
        f,c=card('视频号授权');self.settings_auth_status=label(self.auth_status.text(),'hint');c.addWidget(self.settings_auth_status)
        self.settings_auth_login=button('登录或更新授权',self.open_yuanbao_login)
        self.settings_auth_forget=button('清除本机授权',self.forget_yuanbao)
        c.addWidget(self.settings_auth_login);c.addWidget(self.settings_auth_forget)
        c.addWidget(label('视频号通过腾讯元宝授权，有效期内自动复用。','hint'));l.addWidget(f)
        self.site_session_button=button('其他站点的可选授权',self.open_site_auth)
        self.site_session_button.setToolTip('仅在来源明确要求登录时使用，不需要预先登录所有站点。');l.addWidget(self.site_session_button)
        f,c=card('输入与记录');self.remember_draft=QCheckBox('记住未提交的输入');self.remember_draft.setChecked(bool(self.store.get('remember_draft',True)));self.remember_draft.toggled.connect(self.toggle_draft_saving);c.addWidget(self.remember_draft)
        c.addWidget(button('清空未提交的输入',self.clear_workspace_draft))
        c.addWidget(button('清空已结束的任务记录',lambda:self.remove_history(True)))
        c.addWidget(label('清理记录不会删除已下载的文件。','hint'));l.addWidget(f);l.addStretch()
        l=layouts[2]
        f,c=card(APP_NAME);c.addWidget(label('版本 '+APP_VERSION+' · '+APP_PUBLISHER,'hint'))
        c.addWidget(button('诊断信息',self.open_diagnostics))
        c.addWidget(button('打开数据目录',lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.directory)))))
        c.addWidget(button('第三方组件许可',lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(ROOT/'licenses')))))
        c.addWidget(label('快捷键：Ctrl+Enter 开始，Alt+1 返回下载。','hint'));l.addWidget(f);l.addStretch()
        self.diagnostics_dialog=QDialog(self,preferred=(740,316),minimum=(500,300));self.diagnostics_dialog.setWindowTitle('诊断信息');self.diagnostics_dialog.finished.connect(lambda *_:self.activateWindow())
        diagnostic_root,diagnostic=scroll_body(self.diagnostics_dialog);self.component_label=label('');diagnostic.addWidget(self.component_label)
        self.component_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        data_label=label('数据目录：'+str(self.store.directory),'hint');data_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse);diagnostic.addWidget(data_label);diagnostic.addStretch()
        diagnostic.addWidget(label('公开反馈请导出诊断报告，不要直接分享本机日志或截图中的个人路径。','hint'))
        self.diagnostic_export_status=label('','hint');self.diagnostic_export_status.setObjectName('diagnosticExportStatus');self.diagnostic_export_status.hide();diagnostic_root.addWidget(self.diagnostic_export_status)
        diagnostic_actions=QHBoxLayout();diagnostic_actions.addWidget(button('导出诊断报告',self.export_diagnostics));diagnostic_actions.addStretch();diagnostic_actions.addWidget(button('关闭',self.diagnostics_dialog.close));diagnostic_root.addLayout(diagnostic_actions)
        self.model_dialog=QDialog(self,preferred=(800,356),minimum=(500,320));self.model_dialog.setWindowTitle('语音识别模型');self.model_dialog.finished.connect(lambda *_:self.activateWindow())
        model_root,models=scroll_body(self.model_dialog)
        self.model_active=label('');models.addWidget(self.model_active)
        self.model_edit=QLineEdit(self.store.get('model_path',''));self.model_edit.setAccessibleName('待保存的本地模型路径');self.model_edit.setPlaceholderText('留空使用内置模型')
        self.model_edit.setToolTip('使用CTranslate2模型目录，应包含model.bin、config.json、tokenizer.json及词表。较大模型需要更多内存。')
        def choose_model():
            from app import QFileDialog,dialog_options
            p=QFileDialog.getExistingDirectory(self,'选择本地模型文件夹',self.model_edit.text(),options=dialog_options())
            if p:self.model_edit.setText(p)
        row=QHBoxLayout();row.addWidget(self.model_edit,1);row.addWidget(button('选择文件夹',choose_model,symbol='folder'));models.addLayout(row)
        self.model_pending=label('','hint');models.addWidget(self.model_pending)
        models.addWidget(label('内置轻量模型适合快速转录，中文、口音和背景噪声可能产生错字。需要更高准确率时，可选择自行准备的兼容本地模型；模型越大，内存和处理时间通常越高。完成后可在任务结果中校对，原稿和字幕会保留。','hint'))
        self.model_message=label('','feedback');self.model_message.hide();models.addWidget(self.model_message)
        def model_state(*_):
            saved=self.store.get('model_path','');self.model_active.setText('当前模型：'+(saved or '内置轻量模型'))
            self.model_pending.setText('尚未保存'if self.model_edit.text().strip()!=saved else '')
            self.model_pending.setVisible(bool(self.model_pending.text()));self.model_message.hide()
        self.model_edit.textChanged.connect(model_state);self.update_model_state=model_state
        def save_model():
            if self.save_settings():self.model_message.setText('模型设置已保存')
            else:self.model_message.setText(self.feedback.text())
            self._form_error=False;self.feedback.hide();self.model_message.show()
        self.model_save_button=button('保存设置',save_model,True)
        models.addStretch();model_actions=ActionRow();model_actions.addWidget(self.model_save_button);model_actions.addWidget(button('关闭',self.model_dialog.close));model_root.addWidget(model_actions);model_state()
        self.update_components()
