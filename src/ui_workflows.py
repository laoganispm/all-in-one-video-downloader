"""任务结果、校对草稿和链接输入的桌面交互。"""
import json,re
from pathlib import Path
from urllib.parse import urlsplit
from PySide6.QtCore import Qt,QTimer,QUrl
from PySide6.QtGui import QDesktopServices,QKeySequence,QShortcut
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QWidget,QScrollArea,QCheckBox,
    QPlainTextEdit,QListWidget,QListWidgetItem,QMessageBox,QApplication,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView)
from common import AppError,output_path
from ui_theme import button,label,icon
from ui_dialogs import AdaptiveDialog as QDialog,AdaptiveMessageBox as QMessageBox,ActionRow

def extract_links_raw(text):return extract_links(text,deduplicate=False)

def extract_links(text,deduplicate=True):
    """提取分享文案中的完整 HTTP(S) 地址，保留 URL 本身的编码。"""
    from douyin_links import canonical
    found=[]
    # 仅拆分分隔符后立即出现新协议头的情况，保留查询参数里的合法逗号。
    text=re.sub(r'[,;，；](?=https?://)',r'\n',text,flags=re.I)
    for match in re.finditer(r'https?://[^\s<>"\u201c\u201d\u3002\uFF0C\uFF01\uFF1F\uFF1B\uFF08\uFF09\u3010\u3011]+',text,re.I):
        line=text[text.rfind('\n',0,match.start())+1:text.find('\n',match.end())if '\n'in text[match.end():]else len(text)].rstrip('\r')
        if any(ord(c)<32 or ord(c)==127 for c in line):continue
        value=match.group()
        if line.strip()!=value:
            value=value.rstrip('.,;!。，；！')
            while value.endswith(')') and value.count(')')>value.count('('):value=value[:-1]
        try:
            parsed=urlsplit(value)
            if not parsed.hostname or parsed.username or parsed.password:continue
            parsed.port
        except ValueError:continue
        try:value=canonical(value)
        except AppError:pass  # 保留冲突链接，由对应任务单独说明，其他链接继续处理。
        if not deduplicate or value not in found:found.append(value)
    return found

def task_errors(job):
    errors=job.get('result',{}).get('metadata',{}).get('errors',[])
    if not errors:
        try:
            decoded=json.loads(job.get('detail') or '[]')
            if isinstance(decoded,list):errors=decoded
        except (ValueError,TypeError):pass
    return [e for e in errors if isinstance(e,dict)]

def retry_parameters(job):
    params=dict(job['params']);meta=job.get('result',{}).get('metadata',{})
    errors=task_errors(job)
    for key,field in (('urls','url'),('files','source')):
        if key not in params:continue
        original=params[key];retry=[]
        for error in errors:
            value=error.get(field)
            if value is None and isinstance(error.get('index'),int) and 0<error['index']<=len(original):
                value=original[error['index']-1]
            if value in original and value not in retry:retry.append(value)
        for value in meta.get('pending_'+key,[]):
            if value in original and value not in retry:retry.append(value)
        if retry:params[key]=retry
        elif job.get('state')=='partial':
            raise AppError('旧任务缺少失败项记录，请复制需要重试的链接或文件重新添加。')
    return params

def file_size(path):
    try:
        value=Path(path).stat().st_size
        return f'{value/1048576:.1f} MB' if value>=1048576 else f'{value/1024:.1f} KB'
    except OSError:return '文件已移动或删除'

class TranscriptDialog(QDialog):
    def __init__(self,window,job):
        super().__init__(window);self.owner=window;self.job=job;self._allow_close=False
        paths=[Path(p) for p in job['result'].get('outputs',[]) if Path(p).suffix=='.txt' and Path(p).is_file()]
        if not paths:raise AppError('找不到文字稿文件')
        self.source=paths[-1];self.key='transcript_draft_'+job['id']
        self.setWindowTitle('校对文字稿');self.preferred=(860,640);self.dialog_minimum=(520,360)
        v=QVBoxLayout(self);v.setContentsMargins(22,20,22,20)
        v.addWidget(label('校对稿另存为 TXT；字幕时间轴保持不变。草稿自动保存在本机。','hint'))
        self.message=label('','feedback');self.message.hide();v.addWidget(self.message)
        self.editor=QPlainTextEdit();self.editor.setAccessibleName('文字稿正文');self.editor.setTabChangesFocus(True)
        original=self.source.read_text('utf-8');draft=window.store.get(self.key)
        self.original_text=original;self.saved_text=original
        self.editor.setPlainText(draft if isinstance(draft,str) else original)
        self.editor.document().setModified(isinstance(draft,str) and draft!=original)
        v.addWidget(self.editor,1)
        if isinstance(draft,str) and draft!=original:self.message.setText('已恢复上次未保存的校对草稿');self.message.show()
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.setInterval(650);self.timer.timeout.connect(self.autosave)
        self.editor.textChanged.connect(self.text_changed)
        row=QHBoxLayout();row.addStretch();row.addWidget(button('关闭',self.reject));row.addWidget(button('保存校对稿',self.save,True));v.addLayout(row)
        self.shortcut=QShortcut(QKeySequence('Ctrl+S'),self);self.shortcut.activated.connect(self.save)
    def text_changed(self):
        if self.editor.toPlainText()==self.saved_text:
            self.timer.stop()
            self.owner.store.delete_setting(self.key)
            self.message.hide()
        else:self.timer.start()
    def autosave(self):
        text=self.editor.toPlainText()
        if text==self.saved_text:self.owner.store.delete_setting(self.key)
        else:self.owner.store.set(self.key,text)
    def save(self):
        try:
            dest=output_path(self.source.parent,self.source.stem.removesuffix('_校对稿')+'_校对稿','.txt')
            dest.write_text(self.editor.toPlainText(),'utf-8')
            latest=self.owner.store.job(self.job['id']);result=latest['result'];result.setdefault('outputs',[]).append(str(dest))
            self.owner.store.update(self.job['id'],result=result);self.owner.store.delete_setting(self.key)
            self.saved_text=self.editor.toPlainText();self.editor.document().setModified(False);self.timer.stop();self._allow_close=True
            self.owner.notify('校对稿已保存：'+dest.name,'success');self.owner.refresh_history();self.accept();return True
        except OSError as exc:
            self.message.setText('无法保存校对稿，请检查输出文件夹权限和可用空间。修改内容仍保留。');self.message.setToolTip(str(exc));self.message.show();return False
    def can_close(self):
        self.timer.stop()
        if self._allow_close:return True
        if self.editor.toPlainText()==self.saved_text:
            self.owner.store.delete_setting(self.key)
            return True
        self.autosave()
        box=QMessageBox(self);box.setWindowTitle('校对稿尚未保存');box.setText('修改尚未保存为文件，关闭前请选择：')
        save=box.addButton('保存校对稿',QMessageBox.ButtonRole.AcceptRole)
        discard=box.addButton('放弃修改',QMessageBox.ButtonRole.DestructiveRole)
        keep=box.addButton('继续编辑',QMessageBox.ButtonRole.RejectRole);box.setDefaultButton(keep);box.setEscapeButton(keep);box.exec()
        if box.clickedButton()==save:return self.save()
        if box.clickedButton()==discard:self.owner.store.delete_setting(self.key);self._allow_close=True;return True
        return False
    def reject(self):
        if self.can_close():self._allow_close=True;super().reject()
    def closeEvent(self,event):
        if self.can_close():self._allow_close=True;super().closeEvent(event)
        else:event.ignore()

class ResultText(QPlainTextEdit):
    """跟随文档高度变化，正文和详情共用外层滚动条。"""
    def __init__(self,name,text):
        from PySide6.QtGui import QTextOption
        super().__init__()
        self.setAccessibleName(name);self.setReadOnly(True);self.setTabChangesFocus(True)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setPlainText(text)
        self.document().documentLayout().documentSizeChanged.connect(self.schedule_height)
        self._pending=False
        self.schedule_height()
    def schedule_height(self,*_):
        if self._pending:return
        self._pending=True
        QTimer.singleShot(0,self,self.fit_text)
    def fit_text(self):
        self._pending=False
        if not self.isVisible():return
        doc=self.document();block=doc.begin();height=0
        while block.isValid():
            height+=self.blockBoundingRect(block).height()
            block=block.next()
        self.setFixedHeight(int(height+doc.documentMargin()*2+self.height()-self.viewport().height()+4))
        self.verticalScrollBar().setValue(0)
    def outer_scroll(self):
        area=self.parentWidget()
        while area and not isinstance(area,QScrollArea):area=area.parentWidget()
        return area
    def wheelEvent(self,e):
        area=self.outer_scroll()
        if not area:return super().wheelEvent(e)
        QApplication.sendEvent(area.verticalScrollBar(),e)
    def keyPressEvent(self,e):
        area=self.outer_scroll()
        if area and e.modifiers()==Qt.KeyboardModifier.NoModifier:
            bar=area.verticalScrollBar()
            targets={Qt.Key.Key_Home:0,Qt.Key.Key_End:bar.maximum(),
                     Qt.Key.Key_PageUp:bar.value()-bar.pageStep(),Qt.Key.Key_PageDown:bar.value()+bar.pageStep(),
                     Qt.Key.Key_Up:bar.value()-bar.singleStep(),Qt.Key.Key_Down:bar.value()+bar.singleStep()}
            if e.key() in targets:
                bar.setValue(targets[e.key()]);e.accept();return
        super().keyPressEvent(e)
    def showEvent(self,e):
        super().showEvent(e);self.schedule_height()
    def resizeEvent(self,e):
        super().resizeEvent(e)
        if e.size().width()!=e.oldSize().width():self.schedule_height()

class ResultDialog(QDialog):
    def __init__(self,window,job):
        super().__init__(window);self.job=job;self.setWindowTitle('任务结果');self.setProperty('jobId',job['id'])
        outputs=job['result'].get('outputs',[]);items=job['result'].get('metadata',{}).get('items',[])
        desired=380+min(180,len(outputs)*48)+min(150,len(items)*52)+(110 if task_errors(job) else 0)+(50 if job['kind']=='inspect' else 0)
        self.preferred=(900,max(500,min(740,desired)));self.dialog_minimum=(520,360)
        root=QVBoxLayout(self);root.setContentsMargins(20,18,20,18);footer_actions=ActionRow()
        scroll=QScrollArea();scroll.setWidgetResizable(True);body=QWidget();v=QVBoxLayout(body);v.setSpacing(12);scroll.setWidget(body);root.addWidget(scroll)
        heading=job['title']
        if job['kind']=='inspect' and job['params'].get('post_search'):
            from jiupai_editions import is_news_page
            parents=job['params'].get('urls') or []
            heading=('九派新闻选片' if parents and is_news_page(parents[0]) else '一直播录像选片')+' · '+job['params']['post_search']
        v.addWidget(label(heading,'section'));v.addWidget(label(job['message'] or '等待处理'))
        v.addWidget(label('创建时间：'+job['created'].replace('T',' '),'hint'))
        result=job['result'];meta=result.get('metadata',{});items=meta.get('items',[])
        records=meta.get('校验记录',[])
        if records:
            self.preferred=(940,730)
            v.addWidget(label('文件校验值','section'))
            table=QTableWidget(len(records)*2,3);table.setAccessibleName('文件校验值');table.setHorizontalHeaderLabels(['文件名','算法','校验值预览'])
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);table.verticalHeader().hide()
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setTextElideMode(Qt.TextElideMode.ElideMiddle);table.setWordWrap(False)
            table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
            table.setColumnWidth(1,max(108,table.fontMetrics().horizontalAdvance('SHA-256')+36))
            table.setColumnWidth(2,max(165,table.fontMetrics().horizontalAdvance('88888…88888')+34))
            for i,record in enumerate(records):
                for n,algorithm in enumerate(('MD5','SHA256')):
                    digest=record[algorithm]
                    for j,text in enumerate((Path(record['文件']).name,'SHA-256' if n else algorithm,digest[:5]+'…'+digest[-5:])):
                        item=QTableWidgetItem(text);item.setToolTip((record['文件'],text,digest)[j])
                        item.setData(Qt.ItemDataRole.UserRole,digest);table.setItem(i*2+n,j,item)
            row_height=max(44,table.fontMetrics().height()+22)
            table.verticalHeader().setDefaultSectionSize(row_height)
            table.setFixedHeight(row_height*min(4,len(records)*2)+table.horizontalHeader().sizeHint().height()+12)
            from result_tools import add_hash_comparison
            add_hash_comparison(v,records,table,self)
            v.addWidget(table)
            full=ResultText('完整文件路径与校验值','');v.addWidget(full)
            def selected_digest():
                row=max(0,table.currentRow())
                return table.item(row,2).data(Qt.ItemDataRole.UserRole)
            def describe(*_):
                row=max(0,table.currentRow())
                full.setPlainText(records[row//2]['文件']+'\n'+table.item(row,1).text()+'  '+selected_digest())
                full.schedule_height()
            table.currentCellChanged.connect(describe);table.setCurrentCell(0,2)
            def copy_cells():
                QApplication.clipboard().setText(selected_digest())
            copy_shortcut=QShortcut(QKeySequence('Ctrl+C'),table);copy_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut);copy_shortcut.activated.connect(copy_cells)
            v.addWidget(button('复制所选校验值',copy_cells,symbol='copy'),0,Qt.AlignmentFlag.AlignLeft)
        choices=job['kind']=='inspect' and any(isinstance(i,dict) and 'select_url' in i for i in items)
        if choices:
            from media_choices import btime_item, news_channel, safe_choice
            from dawuhan_public import is_catalog
            from html import escape
            parents=job['params'].get('urls') or []
            targets=[i.get('select_url') if isinstance(i,dict) else None for i in items]
            library=len(parents)==1 and is_catalog(parents[0])
            from public_post_search import choose,safe_target
            search=bool(job['params'].get('post_search'))
            valid=safe_target if search else safe_choice
            minimum = 1 if search or library or (len(parents) == 1 and (btime_item(parents[0]) or news_channel(parents[0]))) else 2
            if (len(parents)!=1 or not minimum<=len(targets)<=(40 if search else 100)
                    or not all(valid(parents[0],t) for t in targets) or len(set(targets))!=len(targets)):
                v.addWidget(label('视频列表已失效，无法核对来源。请重新解析原网页。','feedback'))
            else:
                if search:
                    from jiupai_editions import is_news_page
                    note=('请核对标题和发布渠道。目录只保存资料，下载前会核对原文或账号。' if is_news_page(parents[0])
                          else '同场多份投稿优先显示音画时长接近的版本，同一投稿保留分段顺序。索引不能证明整场完整。')
                    v.addWidget(label(note,'feedback'))
                group=QHBoxLayout();group.addWidget(label('勾选要下载的视频','section'));group.addStretch()
                picks=QListWidget();picks.setObjectName('mediaChoices');picks.setAccessibleName('选择视频')
                picks.setTextElideMode(Qt.TextElideMode.ElideMiddle)
                picks.setFixedHeight(min(306,22+len(items)*69))
                picks.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
                for row,target in zip(items,targets):
                    title=' '.join(str(row.get('title') or '未命名视频').split())
                    if search and row.get('local_reference'):title='本地目录 · '+title
                    elif search and row.get('title_match') is False:title='其他投稿 · '+title
                    if search and row.get('search_source'):title=row['search_source']+' · '+title
                    if search and row.get('part_seconds'):
                        mins,secs=divmod(row['part_seconds'],60)
                        title=f"第 {row['part_number']} 段 · {mins} 分 {secs:02d} 秒　{row['part_title']}　｜　{row['series_title']}"
                        if row.get('comparison',{}).get('expected'):
                            title=f"第 {row['part_number']} 段 · {row['part_title']}　｜　{row['series_title']}"
                    subtitle=target
                    if search and row.get('comparison'):
                        from replay_compare import comparison_label
                        title=comparison_label(row)+'　'+title
                        subtitle=str(row.get('publisher') or '公开视频')+' · '+target
                    entry=QListWidgetItem(title+'\n'+subtitle)
                    entry.setFlags(entry.flags()|Qt.ItemFlag.ItemIsUserCheckable)
                    entry.setCheckState(Qt.CheckState.Unchecked)
                    entry.setToolTip('<qt>'+escape(title)+'<br>'+escape(subtitle)+'</qt>')
                    picks.addItem(entry)
                original=None
                if (job['params'].get('mode')=='video' and job['params'].get('quality','best')!='best'
                        and any(urlsplit(t).hostname==urlsplit(parents[0]).hostname and not t.endswith('/embed') for t in targets)):
                    original=QCheckBox('本次使用最佳可用清晰度，允许保存未标注尺寸的原文件')
                    original.setObjectName('allowBest')
                    original.setToolTip('当前设有清晰度上限。勾选后，本次选择的全部视频将按最佳可用清晰度下载。')
                def checked():
                    return [t for n,t in enumerate(targets) if picks.item(n).checkState()==Qt.CheckState.Checked]
                def download_picks():
                    urls=checked()
                    if not urls:return
                    from common import AppError
                    try:
                        args=choose(job['params'],items,urls) if search else dict(job['params'],urls=urls,playlist=False)
                    except AppError as exc:
                        window.show_error(exc.message)
                        return
                    self.accept()
                    if library:args['dawuhan_selection']=True
                    if original is not None and original.isChecked():args['quality']='best'
                    window.enqueue('download',args)
                submit=button('下载所选',download_picks,True,symbol='download')
                submit.setProperty('downloadSelected',True)
                def refresh(*_):
                    count=len(checked())
                    submit.setText(f'下载所选（{count}/{len(targets)}）')
                    submit.setEnabled(count>0)
                def mark(state):
                    picks.blockSignals(True)
                    try:
                        for row in range(picks.count()):picks.item(row).setCheckState(state)
                    finally:picks.blockSignals(False)
                    refresh()
                group.addWidget(button('全选',lambda:mark(Qt.CheckState.Checked),ghost=True))
                group.addWidget(button('清空选择',lambda:mark(Qt.CheckState.Unchecked),ghost=True))
                v.addLayout(group);v.addWidget(picks);picks.itemChanged.connect(refresh);refresh()
                if original is not None:v.addWidget(original)
                footer_actions.addWidget(submit)
        elif items:
            summaries=[]
            for item in items:
                if not isinstance(item,dict):continue
                text=str(item.get('title') or '未命名媒体')
                if isinstance(item.get('duration'),(int,float)):text+=f" · {item['duration']:.1f} 秒"
                levels=item.get('available_heights') or []
                if job['kind']=='inspect' and job.get('params',{}).get('mode','video')=='video':
                    if levels:
                        text+='\n可用画质　'+'、'.join(f'{n}p' for n in levels)
                    else:text+='\n来源未提供可确认的画质。指定上限时，无法核实尺寸的文件可能无法保存。'
                if job['kind']=='download' and item.get('height') and item.get('width') and job.get('params',{}).get('mode','video')=='video':
                    text+=f"\n画面尺寸　{item['width']} × {item['height']}"
                if item.get('measured_mp4'):text+='\n已读取 MP4 文件中的画面尺寸。'
                if item.get('state'):text+=' · '+('已完成' if item['state']=='done' else '失败')
                if item.get('public_route') == 'publisher_edition':
                    text += '\n原作品　' + str(item['input_work_url'])
                    text += '\n发布说明　' + str(item['publisher_project'])
                    if item.get('publisher_check'):text += '\n核对依据　' + str(item['publisher_check'])
                    text += '\n实际片源　' + str(item['published_url'])
                elif item.get('public_route') == 'jiupai_article_player':
                    text += '\n' + item.get('publisher','九派新闻') + ' · 大武汉正文播放器　' + item['publisher_date']
                    text += '\n报道网址　' + item['published_url']
                    text += '\n视频编号　' + str(item['source_video_id'])
                    if item.get('input_share_url'):text += '\n由你选片，未核对与原链接的对应关系。'
                elif item.get('public_route') == 'jiupai_selected_post':
                    text += '\n所选报道　九派新闻 · 哔哩哔哩 · ' + item['publisher_date']
                    text += '\n实际片源　' + item['published_url']
                    text += '\n选片入口　' + item['input_share_url'] + '（未核对与原文的对应关系）'
                elif item.get('public_route') == 'jiupai_publisher_edition':
                    text += '\n报道原稿　' + str(item['input_work_url'])
                    text += '\n官方发行日期　' + str(item['publisher_date'])
                    text += '\n九派新闻的哔哩哔哩视频　' + str(item['published_url'])
                elif item.get('public_route') == 'youku_public_archive':
                    text += '\n优酷原链接　' + str(item['input_work_url'])
                    text += '\n互联网档案馆　' + str(item['archive_item_url'])
                    if item.get('archive_record_kind'):text += '\n来源依据　' + item['archive_record_kind']
                    if item.get('archive_duration_source'):text += '\n片长依据　' + item['archive_duration_source']
                    if item.get('archive_saved_variant'):text += '\n已保存　' + item['archive_saved_variant']
                    if item.get('source_file_sha256'):
                        text += '\n原文件 SHA-256　' + item['source_file_sha256']
                    if item.get('saved_file_sha256') and item['saved_file_sha256']!=item.get('source_file_sha256'):
                        text += '\n输出文件 SHA-256　' + item['saved_file_sha256']
                elif item.get('public_route') == 'attributed_replay':
                    text += '\n原房间　' + item['input_work_url']
                    if item.get('input_share_url') and item['input_share_url'] != item['input_work_url']:
                        text += '\n分享链接　' + item['input_share_url']
                    text += '\n投稿录像　' + item['published_url']
                    text += '\n发布账号　' + item['replay_owner'] + ' · ' + item['replay_scope']
                    timing=((item.get('integrity') or {}).get('declared_duration') or {})
                    if timing.get('method')=='source_track_indexes':
                        text += f"\n原片音轨比画面长 {timing['audio_tail_seconds']:.3f} 秒，已分别核对两轨的分片和时长。"
                elif item.get('url'):text+='\n来源：'+str(item['url'])
                summaries.append(text)
            summary=ResultText('媒体信息','\n\n'.join(summaries));v.addWidget(summary)
        elif meta.get('媒体时长秒'):
            v.addWidget(label(f"媒体时长：{meta['媒体时长秒']:.1f} 秒 · 识别段落：{meta.get('段落数量','—')}"))
        outputs=result.get('outputs',[])
        if outputs and not choices:
            v.addWidget(label(f'输出文件 · {len(outputs)} 个','section'))
            listing=QListWidget();listing.setObjectName('files');listing.setAccessibleName('输出文件列表');listing.setTextElideMode(Qt.TextElideMode.ElideMiddle)
            listing.setFixedHeight(min(240,24+len(outputs)*48))
            for path in outputs:
                item=QListWidgetItem(icon('file'),Path(path).name+' · '+file_size(path));item.setData(Qt.ItemDataRole.UserRole,path);item.setToolTip(path);listing.addItem(item)
            listing.setCurrentRow(0);v.addWidget(listing)
            def selected():return Path(listing.currentItem().data(Qt.ItemDataRole.UserRole)) if listing.currentItem() else None
            error=label('','feedback');error.hide()
            def open_path(folder=False):
                path=selected()
                if not path or not path.exists():error.setText('文件已移动或删除，请复制原路径查找。');error.show();return
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent if folder else path))):error.setText('无法打开，请复制路径后手动打开。');error.show()
            actions=ActionRow();actions.addWidget(button('打开文件',lambda:open_path(),True,symbol='play'));actions.addWidget(button('打开文件夹',lambda:open_path(True),symbol='folder'))
            actions.addWidget(button('复制路径',lambda:QApplication.clipboard().setText(str(selected())) if selected() else None));actions.addStretch();root.addWidget(actions);root.addWidget(error)
            from result_tools import add_local_actions
            add_local_actions(actions,listing,window,self)
            listing.itemDoubleClicked.connect(lambda *_:open_path())

        errors=task_errors(job)
        pending=meta.get('pending_urls',[]) or meta.get('pending_files',[])
        if errors or pending:
            v.addWidget(label(f'需要处理 · {len(errors)+len(pending)} 项','section'))
            failures=ResultText('逐项失败原因','\n\n'.join([f"{e.get('index',i+1)}. {e.get('source') or e.get('url') or '输入项'}\n{e.get('message','处理失败')}" for i,e in enumerate(errors)]+['未完成：'+str(p) for p in pending]));v.addWidget(failures)
            retry=button('仅重试未完成项',lambda:(self.accept(),window.retry_job(job)),True);footer_actions.addWidget(retry)
        if job['kind']=='inspect' and items and not choices:
            download_params=job['params']
            levels=items[0].get('available_heights',[]) if len(items)==1 and isinstance(items[0],dict) else []
            selector=None
            if levels and download_params.get('mode','video')=='video' and not download_params.get('playlist'):
                from PySide6.QtWidgets import QComboBox
                from download_policy import QUALITY_CHOICES
                selector=QComboBox();selector.setAccessibleName('下载画质')
                previous=str(download_params.get('quality','best'))
                # 非标准尺寸用可容纳它的最小上限，仍清楚展示源视频的实际高度。
                caps=sorted(int(n) for _,n in QUALITY_CHOICES if n!='best')
                usable={next((n for n in caps if n>=h),None) for h in levels}
                for name,limit in QUALITY_CHOICES:
                    if limit=='best' or limit==previous or int(limit) in usable:
                        selector.addItem(name,limit)
                selector.setCurrentIndex(max(0,selector.findData(previous)))
                position=v.indexOf(summary)+1
                v.insertWidget(position,label('下载画质','section'))
                v.insertWidget(position+1,selector)
                note=label('','hint');note.setObjectName('qualityAdvice');v.insertWidget(position+2,note)
                def explain_limit():
                    limit=selector.currentData()
                    eligible=[h for h in levels if limit=='best' or h<=int(limit)]
                    note.setText(f'按当前设置，已识别的最高可选画质为 {max(eligible)}p。' if eligible else '已列出的画质均超过上限，请提高上限或选择最佳可用清晰度。')
                selector.currentIndexChanged.connect(explain_limit);explain_limit()
            def submit_inspected():
                params=dict(download_params)
                if selector is not None:params['quality']=selector.currentData()
                self.accept();window.download_parsed_job(dict(job,params=params))
            footer_actions.addWidget(button('下载这些媒体',submit_inspected,True,symbol='download'))
        if job['kind']=='transcribe' and outputs:
            footer_actions.addWidget(button('校对文字稿',lambda:(self.accept(),window.edit_transcript(job))))
        if not outputs and not items:v.addWidget(label('尚未生成输出文件；请按上方原因处理后重试。','hint'))
        technical=ResultText('技术详情',('解析记录：'+str(outputs[0])+'\n' if choices and outputs else '')+(job.get('detail') or '')+'\n'+json.dumps({'参数':job['params'],'元信息':meta,'联网记录':result.get('network_audit',{})},ensure_ascii=False,indent=2));technical.hide()
        toggle=button('展开技术详情',ghost=True);toggle.setCheckable(True);toggle.toggled.connect(technical.setVisible);toggle.toggled.connect(lambda on:toggle.setText('收起技术详情' if on else '展开技术详情'));v.addWidget(toggle);v.addWidget(technical);v.addStretch()
        def reveal_details(on):
            toggle.setAccessibleName('技术详情，已展开' if on else '技术详情，已收起')
            if on:QTimer.singleShot(20,scroll,lambda:scroll.verticalScrollBar().setValue(toggle.y()))
        toggle.toggled.connect(reveal_details)
        footer_actions.addStretch();footer_actions.addWidget(button('关闭',self.accept));root.addWidget(footer_actions)
