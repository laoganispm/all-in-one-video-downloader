"""SQLite 本地设置与任务历史，启动时显式标记中断任务。"""
import sqlite3, json, os, uuid, datetime
from pathlib import Path

def now(): return datetime.datetime.now().isoformat(timespec='seconds')

def data_directory():
    custom=os.environ.get('LOCAL_MEDIA_DATA')
    return Path(custom) if custom else Path(os.environ.get('LOCALAPPDATA',Path.home()))/'XuanjiOPC'/'VideoDownloader'

class Store:
    def __init__(self, directory=None):
        self._download_count_cache=None
        self.directory=Path(directory) if directory else data_directory()
        self.directory.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(self.directory/'任务记录.sqlite3')
        self.db.row_factory=sqlite3.Row
        self.db.executescript('''CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,kind TEXT NOT NULL,title TEXT NOT NULL,params TEXT NOT NULL,
        state TEXT NOT NULL,progress REAL NOT NULL DEFAULT 0,message TEXT NOT NULL DEFAULT '',detail TEXT NOT NULL DEFAULT '',
        result TEXT NOT NULL DEFAULT '{}',created TEXT NOT NULL,updated TEXT NOT NULL);''')
        self.db.execute("UPDATE jobs SET state='interrupted',message='上次运行已中断，可重新提交',updated=? WHERE state IN ('running','queued')",(now(),))
        self.db.executescript('CREATE INDEX IF NOT EXISTS jobs_created ON jobs(created); CREATE INDEX IF NOT EXISTS jobs_state_created ON jobs(state,created);')
        self.db.commit()
    def get(self,key,default=None):
        row=self.db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else default
    def set(self,key,value):
        self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,json.dumps(value,ensure_ascii=False)));self.db.commit()
    def add_job(self,kind,title,params):
        id=uuid.uuid4().hex; stamp=now()
        self.db.execute('INSERT INTO jobs(id,kind,title,params,state,created,updated) VALUES(?,?,?,?,?,?,?)',
                        (id,kind,title,json.dumps(params,ensure_ascii=False),'queued',stamp,stamp));self.db.commit();return id
    def update(self,id,**values):
        if 'result'in values or 'state'in values:self._download_count_cache=None
        allowed={'state','progress','message','detail','result','title'}
        if not values.keys()<=allowed: raise ValueError('不支持的任务字段')
        if 'result' in values:values['result']=json.dumps(values['result'],ensure_ascii=False)
        values['updated']=now()
        self.db.execute('UPDATE jobs SET '+','.join(k+'=?' for k in values)+' WHERE id=?',(*values.values(),id));self.db.commit()
    def job(self,id):
        row=self.db.execute('SELECT * FROM jobs WHERE id=?',(id,)).fetchone()
        if not row:return None
        r=dict(row);r['params']=json.loads(r['params']);r['result']=json.loads(r['result']);return r
    def recent_jobs(self,size=2):
        rows=[]
        for row in self.db.execute('SELECT * FROM jobs ORDER BY created DESC,rowid DESC LIMIT ?',(max(1,min(int(size),50)),)):
            value=dict(row);value['params']=json.loads(value['params']);value['result']=json.loads(value['result']);rows.append(value)
        return rows
    def has_finished(self):
        return self.db.execute("SELECT 1 FROM jobs WHERE state IN ('done','partial','failed','cancelled','interrupted') LIMIT 1").fetchone() is not None
    def jobs(self):
        rows=[]
        for row in self.db.execute('SELECT * FROM jobs ORDER BY created DESC,rowid DESC'):
            value=dict(row);value['params']=json.loads(value['params']);value['result']=json.loads(value['result']);rows.append(value)
        return rows

    def query_jobs(self, query='', mode='all', page=0, size=50):
        groups={'active':('queued','running'),'problem':('failed','interrupted')}
        clauses=[]; args=[]
        if query:
            # 参数及元信息含来源、文件名和解析标题；绑定参数并转义 LIKE 通配符。
            value=query.casefold().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
            clauses.append("lower(title || ' ' || message || ' ' || params || ' ' || result) LIKE ? ESCAPE '\\'")
            args.append('%'+value+'%')
        if mode!='all':
            states=groups.get(mode,(mode,));clauses.append('state IN ('+','.join('?' for _ in states)+')');args.extend(states)
        where=' WHERE '+' AND '.join(clauses) if clauses else ''
        count=self.db.execute('SELECT COUNT(*) FROM jobs'+where,args).fetchone()[0]
        page=min(max(0,page),max(0,(count-1)//size))
        rows=[]
        for row in self.db.execute('SELECT * FROM jobs'+where+' ORDER BY created DESC,rowid DESC LIMIT ? OFFSET ?',(*args,size,page*size)):
            value=dict(row);value['params']=json.loads(value['params']);value['result']=json.loads(value['result']);rows.append(value)
        counts=dict(self.db.execute('SELECT state,COUNT(*) FROM jobs GROUP BY state').fetchall())
        return rows,count,page,counts
    def delete_setting(self,key):
        self.db.execute('DELETE FROM settings WHERE key=?',(key,));self.db.commit()
    def count_jobs(self):
        return self.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
    def downloaded_media_count(self):
        """下载完成的历史媒体数；不等同于任务数或当前磁盘文件数。"""
        if self._download_count_cache is None:
            suffixes={'.mp4','.mkv','.webm','.mov','.avi','.m4v','.flv','.ts','.mpg','.mpeg','.wmv','.mp3','.m4a','.wav','.flac','.aac','.ogg','.opus'}
            paths=set()
            for row in self.db.execute("SELECT result FROM jobs WHERE kind='download' AND state IN ('done','partial','cancelled') AND result!='{}'"):
                try:outputs=json.loads(row[0]).get('outputs',[])
                except(ValueError,AttributeError):continue
                for value in outputs:
                    if isinstance(value,str)and Path(value).suffix.lower()in suffixes:paths.add(os.path.normpath(value).replace('\\','/').casefold())
            self._download_count_cache=len(paths)
        return self._download_count_cache
    def finished_ids(self):
        return [r[0] for r in self.db.execute("SELECT id FROM jobs WHERE state IN ('done','partial','failed','cancelled','interrupted')")]
    def remove_finished(self,ids):
        self._download_count_cache=None
        allowed=set(self.finished_ids());chosen=list(allowed.intersection(ids))
        removed=0
        with self.db:
            for id in chosen:
                cursor=self.db.execute("DELETE FROM jobs WHERE id=? AND state IN ('done','partial','failed','cancelled','interrupted')",(id,))
                if cursor.rowcount:
                    removed+=1;self.db.execute('DELETE FROM settings WHERE key=?',('transcript_draft_'+id,))
        return removed
    def close(self):self.db.close()
