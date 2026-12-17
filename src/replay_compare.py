"""选片前按当前画质检查公开分轨索引，不能代替成片验证。"""
from math import isfinite
from time import monotonic
from urllib.parse import urlsplit

from common import AppError,Cancelled
from attributed_replay import extract_replay
from replay_tracks import _inspect_head
from download_policy import apply_site_options,format_selector
from yt_dlp import YoutubeDL


LIMIT=4
BUDGET=36


class _Reader(YoutubeDL):
    def urlopen(self,req):
        from downloader import validate_url
        self.ctx.check_cancel()
        if monotonic()>=self.deadline:
            raise TimeoutError("片源比较超时")
        address=req if isinstance(req,str) else req.url
        validate_url(address)
        if urlsplit(address).scheme!='https':
            raise AppError("仅比较公开的安全连接。")
        return super().urlopen(req)


def check_pair(expected,video,audio):
    if not video or not audio:return dict(state='unconfirmed')
    v,a=video['seconds'],audio['seconds']
    if not all(type(t) in (int,float) and isfinite(t) and t>0 for t in (expected,v,a)):
        return dict(state='unconfirmed')
    gap=abs(v-a)
    result=dict(expected=expected,video=v,audio=a,gap=round(gap,3),
                read_bytes=video['read_bytes']+audio['read_bytes'],
                video_format=video['format_id'],audio_format=audio['format_id'])
    if max(gap,abs(v-expected),abs(a-expected))<=2:
        return dict(result,state='aligned')
    if gap-max(video['start_seconds'],audio['start_seconds'])>5:
        return dict(result,state='different')
    return dict(result,state='unconfirmed')


def _compare_one(row,edition,quality,route,ctx,deadline):
    address=edition['published_url']
    opts=dict(quiet=True,no_warnings=True,noplaylist=True,cachedir=False,skip_download=True,
              socket_timeout=6,retries=0,extractor_retries=0,fragment_retries=0,
              check_formats=False,format=format_selector(quality,vertical=True))
    if route=='direct':opts['proxy']=''
    apply_site_options(opts,address)
    with _Reader(opts) as reader:
        reader.ctx=ctx
        reader.deadline=deadline
        info=extract_replay(reader,edition,True)
        if info.get('id')!=row['source_video_id']:return dict(state='unconfirmed')
        tracks=info.get('requested_formats') or []
        video=[t for t in tracks if t.get('acodec')=='none' and t.get('vcodec') not in ('none',None)]
        audio=[t for t in tracks if t.get('vcodec')=='none' and t.get('acodec') not in ('none',None)]
        expected=edition['replay_seconds']
        if len(video)!=1 or len(audio)!=1:return dict(state='unconfirmed',expected=expected)
        vi=_inspect_head(reader,video[0],ctx)
        ai=_inspect_head(reader,audio[0],ctx) if vi else None
        record=check_pair(expected,vi,ai)
        record.update(expected=expected,width=video[0].get('width'),height=video[0].get('height'))
        return record


def _order(item):
    state=item.get('comparison') or {}
    priority={'aligned':0,'unconfirmed':1,'different':2}
    return (priority.get(state.get('state'),1),
            -state.get('expected',0) if state.get('state')=='aligned' else 0)


def compare_replays(source,rows,params,route,ctx):
    """只比较同一房间，保留原始编号和选片权。节目顺序与长度不能证明同版。"""
    from public_post_search import choose,prepare_choices
    from downloader import download_failure
    if len(rows)<2 or params.get('mode','video')!='video':return rows
    check=choose(dict(params,urls=[source]),rows,[item['select_url'] for item in rows])
    plans=prepare_choices(check,check['urls'])
    deadline=monotonic()+BUDGET
    ranked=[]
    note=rows[0].get('lookup_note','')
    rejected=0
    stopped=False
    for i,raw in enumerate(rows):
        ctx.check_cancel()
        row=dict(raw)
        row.pop('lookup_note',None)
        comparison=dict(state='unconfirmed')
        if i<LIMIT and not stopped and monotonic()<deadline:
            ctx.progress(72+5*i,f"正在比较录像的音画时长（{i+1}/{min(len(rows),LIMIT)}）")
            try:
                comparison=_compare_one(row,plans[row['select_url']],params.get('quality','best'),route,ctx,deadline)
            except Cancelled:raise
            except Exception as exc:
                ctx.check_cancel()
                code=download_failure(exc,row['select_url'])['code']
                if code in ('publication_unconfirmed','work_mismatch','unconfirmed_video'):
                    rejected+=1
                    continue
                if code in ('rate_limited','access_denied','browser_challenge','login_required',
                            'precondition_failed','cookies_required','http_451'):
                    stopped=True
                comparison['reason']=code
        row.update(comparison=comparison,search_position=i+1)
        ranked.append(row)
    if not ranked:
        raise AppError('投稿的作者、标题或原房间标注已变化，请重新查找。')
    # 同一投稿的不同段可能是连续内容，不根据片长打乱顺序。
    if len({v['source_video_id'].partition('_p')[0] for v in ranked})>1:
        ranked.sort(key=_order)
    if rejected:note+=f'已排除 {rejected} 条来源不符的投稿。'
    if stopped:note+='部分条目未完成比较。'
    if note:ranked[0]['lookup_note']=note
    return ranked


def comparison_label(row):
    scan=row.get('comparison')
    if not scan:return ''
    if scan['state']=='aligned':status='音画时长接近'
    elif scan['state']=='different':
        if scan['gap']>=120:
            mins,secs=divmod(round(scan['gap']),60)
            status=f"音画相差 {mins} 分 {secs:02d} 秒"
        else:status=f"音画相差 {scan['gap']:.1f} 秒"
    else:status='时长待核对'
    if scan.get('expected'):
        mins,secs=divmod(round(scan['expected']),60)
        status+=f' · {mins} 分 {secs:02d} 秒'
    return status
