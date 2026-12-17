"""输出文件的明确衔接操作与校验值比对。"""
from pathlib import Path
import re
from PySide6.QtWidgets import QLineEdit,QMenu
from ui_theme import button,label

def add_hash_comparison(layout,records,table,dialog):
    expected=QLineEdit();expected.setObjectName('expectedHash');expected.setAccessibleName('预期校验值');expected.setPlaceholderText('粘贴预期的 MD5 或 SHA-256，可选')
    status=label('','hint');status.setObjectName('hashComparison');status.hide()
    layout.addWidget(expected);layout.addWidget(status)
    def compare(*_):
        text=expected.text().strip()
        status.setVisible(bool(text))
        if not text:return
        if not re.fullmatch(r'(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{64})',text):
            status.setText('请输入 32 位 MD5 或 64 位 SHA-256 十六进制校验值。');return
        row=max(0,table.currentRow())//2
        record=records[min(row,len(records)-1)];key='MD5'if len(text)==32 else 'SHA256'
        matched=str(record.get(key,'')).casefold()==text.casefold()
        status.setText(('一致'if matched else '不一致')+' · '+Path(record['文件']).name+' · '+('MD5'if key=='MD5'else'SHA-256'))
    expected.textChanged.connect(compare);table.currentCellChanged.connect(compare)

def add_local_actions(actions,listing,window,dialog):
    control=button('用本地工具处理',symbol='tools');control.setObjectName('localToolsAction')
    menu=QMenu(control);control.setMenu(menu);actions.insertWidget(actions.count()-1,control)
    video={'.mp4','.mkv','.mov','.avi','.webm','.m4v','.ts','.flv','.mpg','.mpeg','.m2ts','.mts'}
    audio={'.mp3','.m4a','.aac','.wav','.flac','.ogg','.opus'}
    image={'.png','.jpeg','.jpg','.webp','.bmp','.gif','.tif','.tiff'}
    opts=[]
    def selected():
        item=listing.currentItem()
        from PySide6.QtCore import Qt
        return Path(item.data(Qt.ItemDataRole.UserRole))if item else None
    for title,target,types in [('格式转换','convert',video|audio|image),('视频编辑','edit',video),('轨道合并','merge',video),('语音转文字','transcribe',video|audio),('计算校验值','checksum',None)]:
        a=menu.addAction(title);opts.append((a,types))
        def choose(checked=False,target=target):
            p=selected()
            if p:
                dialog.accept();window.route_result_file(str(p),target)
        a.triggered.connect(choose)
    def update(*_):
        p=selected();exists=bool(p and p.is_file());control.setEnabled(exists)
        for a,types in opts:a.setEnabled(exists and (types is None or p.suffix.lower()in types))
    listing.currentRowChanged.connect(update);update()

