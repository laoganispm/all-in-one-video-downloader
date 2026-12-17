"""按用户指定的关键词查找公开投稿，仅在本机核对房间和机构。"""
from html import unescape
import json
import re
import time
from urllib.parse import urlencode

import requests
from attributed_replay import bili_id, room_url, video_page, prepare_replay, matches_room
from jiupai_editions import ACCOUNT, PUBLISHER, is_news_page, prepare_post
from publisher_editions import _fail

BASE = "https://search.bilibili.com/video?"
MAX_PAGE = 3*1024*1024
TOKEN = r'("(?:[^"\\]|\\.)*"|[a-zA-Z0-9_$]+)'
ROW = re.compile("author:"+TOKEN+",mid:"+TOKEN+",typeid:"+TOKEN+",typename:"+TOKEN+
                 ",arcurl:"+TOKEN+",aid:"+TOKEN+",bvid:"+TOKEN+",title:"+TOKEN+",description:"+TOKEN+",pic:")
ARG = re.compile(r'"(?:[^"\\]|\\.)*"|[^,"]+')


def origin(url):
    room=room_url(url)
    if room and room.startswith("https://www.yizhibo.com/l/"):
        return room
    if is_news_page(url):
        return "https://www.jiupainews.com/"
    return None


def search_term(url,term):
    base=origin(url)
    if not base:
        _fail("publication_unconfirmed","请单独粘贴一直播房间或九派新闻网址。")
    text=" ".join(term.split()) if isinstance(term,str) else ""
    if (not 2<=len(text)<=48 or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9 ·（）()【】《》—-]+",text)
        or re.search(r"[A-Za-z0-9-]{16,}|\d{9,}",text)
        or not re.search(r"[\u3400-\u9fffA-Za-z]",text)):
        _fail("search_term_invalid","请输入 2 至 48 个字的节目名、人物名或新闻关键词，不要填写网址、房间号或联系方式。")
    prefix=PUBLISHER if is_news_page(base) else "一直播"
    if not text.replace(prefix,"").strip():
        _fail("search_term_invalid","请补充节目名称、人物名或新闻关键词。")
    return text if prefix in text else prefix+" "+text


def _visible(s):
    return " ".join(unescape(re.sub(r"</?em(?: [^<>]{0,200})?>","",s,flags=re.I)).split())


def cards(markup):
    """只解析公开搜索页的字段和字面量，不执行网页脚本。"""
    match=re.search(r"window\.__pinia=\(function\(([\w,$]+)\)",markup,re.ASCII)
    if not match:
        _fail("search_unavailable","公开搜索页未提供可读取的结果，请稍后重试。")
    body=markup[match.end():].split("</script>",1)[0].strip().rstrip(";")
    data,split,args=body.rpartition("}(")
    names=match[1].split(",")
    if not split or not args.endswith("))") or len(names)>30000:
        _fail("search_unavailable","公开搜索页结构有变，未选择任何视频。")
    args=args[:-2]
    literals={}
    start=0
    for name in names:
        token=ARG.match(args,start)
        if not token or (token.end()!=len(args) and args[token.end()]!=","):
            _fail("search_unavailable","无法核对检索结果中的投稿信息。")
        literals[name]=token[0]
        start=token.end()+1
    if start!=len(args)+1 or len(literals)!=len(names):
        _fail("search_unavailable","检索字段数量不符，请稍后重试。")
    def value(token):
        val=literals.get(token,token)
        if not val.startswith('"') and not re.fullmatch(r"\d{1,20}",val):return ""
        try:result=json.loads(val)
        except ValueError:return ""
        if type(result) not in (int,str):return ""
        return str(result)
    for row in ROW.finditer(data):
        name,uid,_,_,_,_,bvid,title,desc=map(value,row.groups())
        title=_visible(title)
        if (re.fullmatch(r"BV[0-9A-Za-z]{10}",bvid) and re.fullmatch(r"[1-9][0-9]{0,19}",uid)
                and name and 0<len(title)<=300 and not re.search(r"[\x00-\x08\ud800-\udfff]",title)):
            yield bvid,name,uid,title,_visible(desc)


def results(markup,url):
    source=origin(url)
    if not source:_fail("publication_unconfirmed","无法确认待查的原始网址。")
    news=is_news_page(source)
    found={}
    for key,owner,uid,title,description in cards(markup):
        if news:
            if uid!=ACCOUNT or owner!=PUBLISHER:continue
        elif not matches_room(description,source):
            continue
        target=video_page(key)
        found.setdefault(key,dict(title=title,search_owner=uid,source_video_id=key,
                                  publisher=owner,url=target,select_url=target,public_route="post_search"))
        if len(found)==40:break
    return list(found.values())


MAX_PAGES=3
PARTS='https://api.bilibili.com/x/player/pagelist?'


def _fetch(address,route,ctx,deadline):
    ctx.check_cancel()
    if time.monotonic()>=deadline:
        _fail("search_unavailable","查找已超时，请缩小搜索范围。")
    with requests.Session() as http:
        http.trust_env=False
        proxies=requests.utils.get_environ_proxies(address) if route=="system" else {}
        try:
            with http.get(address,headers={"User-Agent":"Mozilla/5.0 (compatible; PublicMediaResearch/1.0)","Accept":"*/*"},
                          timeout=(6,12),proxies=proxies,stream=True,allow_redirects=False) as response:
                if response.status_code!=200:
                    _fail("search_unavailable",f"哔哩哔哩暂时无法提供公开数据（HTTP {response.status_code}）。")
                data=bytearray()
                for block in response.iter_content(32768):
                    ctx.check_cancel()
                    if len(data)+len(block)>MAX_PAGE or time.monotonic()>deadline:
                        _fail("search_unavailable","响应过大或等待超时，请缩小搜索范围。")
                    data.extend(block)
        except requests.RequestException as exc:
            _fail("search_unavailable","无法读取公开数据，请检查网络。",type(exc).__name__)
    ctx.check_cancel()
    return data.decode("utf8","replace")


def lookup(url,term,route,ctx,*,more=False):
    from common import AppError,Cancelled
    phrase=search_term(url,term)
    if route not in ("direct","system"):_fail("publication_unavailable","请选择有效的网络连接方式。")
    news=is_news_page(url)
    deadline=time.monotonic()+38
    unique={}
    for number in range(1,MAX_PAGES+1):
        ctx.progress(6+(number-1)*19,f"正在查找第 {number} 页公开投稿")
        args=dict(keyword=phrase)
        if number>1:args['page']=number
        try:
            batch=results(_fetch(BASE+urlencode(args),route,ctx,deadline),url)
        except Cancelled:raise
        except AppError:
            if not unique:raise
            next(iter(unique.values()))['lookup_note']=f'第 {number} 页未能读取，仅显示此前找到的结果。'
            break
        for item in batch:
            item['matched_on_page']=number
            unique.setdefault(item['source_video_id'],item)
            if len(unique)==40:break
        if len(unique)==40 or (not news and len(unique)>=(4 if more else 1)):break
    if not unique:
        reason="未找到九派新闻机构账号的投稿。" if news else "没有找到简介中唯一标注这个房间的投稿。"
        _fail("no_public_match",reason+"可试试人物名加日期，或粘贴已确认的投稿网址。")
    return list(unique.values())


def _expand_parts(item,markup):
    try:data=json.loads(markup)
    except (ValueError,RecursionError):
        _fail("search_unavailable","无法读取公开的分段目录，未选择任何录像。")
    parts=data.get('data') if isinstance(data,dict) and data.get('code')==0 else None
    if not isinstance(parts,list) or not 1<=len(parts)<=999:
        _fail("search_unavailable","无法确认录像分段，请稍后重试。")
    if len(parts)==1:
        if not isinstance(parts[0],dict) or parts[0].get('page')!=1:
            _fail("work_mismatch","投稿目录中的分段编号有误。")
        return [item]
    seen=set()
    matches=[]
    for no,part in enumerate(parts,1):
        if not isinstance(part,dict) or type(part.get('page'))!=int or part['page']!=no:
            _fail("work_mismatch","分段目录的编号不连续，已停止选片。")
        label,seconds,cid=part.get('part'),part.get('duration'),part.get('cid')
        if not isinstance(label,str) or '一直播' not in label:continue
        if (type(seconds)!=int or seconds<=0 or type(cid)!=int or cid<=0 or len(label)>240
                or re.search(r'[\x00-\x1f\ud800-\udfff]',label)):
            _fail("work_mismatch","分段标题或片长缺失，无法核实内容。")
        if cid in seen:continue
        seen.add(cid)
        key=item['source_video_id']+'_p'+str(no)
        target=video_page(key)
        matches.append(dict(item,title=f"{item['title']} p{no:02d} {label}",series_title=item['title'],
                            part_number=no,part_title=label,part_seconds=seconds,source_video_id=key,
                            url=target,select_url=target))
    return matches


def _rank_news(rows,term):
    """发布账号和原文对应关系分别核对。仅将包含全部查询词的已核验旧稿补入列表。"""
    from jiupai_editions import VERIFIED_POSTS,_words
    words=[_words(t) for t in term.replace(PUBLISHER,' ').split() if _words(t)]
    if not words:return rows
    def score(title):
        name=_words(title)
        return sum(w in name for w in words)
    posts={r['source_video_id']:dict(r) for r in rows}
    for key,(_,_,title) in VERIFIED_POSTS.items():
        if key in posts or score(title)!=len(words):continue
        target=video_page(key)
        posts[key]=dict(title=title,search_owner=ACCOUNT,source_video_id=key,publisher=PUBLISHER,
                        url=target,select_url=target,public_route='post_search',local_reference=True)
    ranked=sorted(posts.values(),key=lambda r:score(r['title']),reverse=True)[:40]
    for row in ranked:
        row['title_match']=score(row['title'])==len(words)
    return ranked


def _search_with_alternate(url,term,route,ctx,*,more=False):
    from common import AppError,Cancelled
    news=is_news_page(url)
    tag=PUBLISHER if news else "一直播"
    phrase=search_term(url,term)
    alternative=" ".join(phrase.replace(tag,' ').split())+' '+tag
    note=''
    try:
        entries=lookup(url,term,route,ctx,more=more)
    except Cancelled:raise
    except AppError as exc:
        if getattr(exc,"code",None)!="no_public_match":
            if news and getattr(exc,"code",None)=="search_unavailable" and (local:=_rank_news([],term)):
                local[0]['lookup_note']='在线查询未完成，仅显示本地目录。下载时会重新核对来源。'
                return local
            raise
        entries=[]
    if entries:
        note=entries[0].get('lookup_note','')
    matched=bool(entries) and (not news or any(r.get('title_match') for r in _rank_news(entries,term)
                                                  if not r.get('local_reference')))
    if not matched and not note and alternative!=phrase and len(alternative)<=48:
        ctx.check_cancel()
        ctx.progress(49,"正在调整关键词顺序，补查公开投稿")
        try:
            other=lookup(url,alternative,route,ctx,more=more)
        except Cancelled:raise
        except AppError as exc:
            if getattr(exc,'code',None)!='no_public_match':
                if not entries and not (news and _rank_news([],term)):raise
                note="补查未完成，仅显示已取得的结果。"
        else:
            note=other[0].get('lookup_note','')
            previous={v['source_video_id'] for v in entries}
            entries.extend(dict(v,alternate_order=True) for v in other if v['source_video_id'] not in previous)
    if news:entries=_rank_news(entries,term)
    if not entries:
        msg="未找到九派新闻机构账号的投稿。" if news else "没有找到简介中唯一标注这个房间的投稿。"
        _fail("no_public_match",msg+"可试试人物名加日期，或粘贴已确认的投稿网址。")
    if note:entries[0]['lookup_note']=note
    return entries


def search_programs(url,term,route,ctx,*,options=None):
    from common import AppError,Cancelled
    news=is_news_page(url)
    more=bool(options and not news and options.get('mode','video')=='video')
    notice=''
    try:
        entries=_search_with_alternate(url,term,route,ctx,more=more)
    except Cancelled:raise
    except AppError as exc:
        code=getattr(exc,'code',None)
        if not (news and options and code in ('no_public_match','search_unavailable')):raise
        if code=='search_unavailable':notice='哔哩哔哩查询未完成。'
        entries=[]
    if news:
        if not options:return entries
        from combined_news import combine
        return combine(entries,term,route,ctx,notice)
    found=[]
    deadline=time.monotonic()+28
    for row in entries[:4]:
        ctx.progress(68,"正在核对录像的分段目录")
        address=PARTS+urlencode(dict(bvid=row['source_video_id']))
        try:
            text=_fetch(address,route,ctx,deadline)
        except Cancelled:raise
        except AppError:
            if not found:raise
            notice='部分目录未能读取，仅显示已核对的条目。'
            break
        try:
            found.extend(_expand_parts(row,text))
        except AppError:
            if len(entries)==1:raise
            notice='部分分段资料无法确认，已跳过。' 
        if len(found)>=40:break
    if not found:
        _fail("no_public_match","找到了多段投稿，但没有分段标题标注“一直播”。请核对原投稿。")
    if len(entries)>4 or len(found)>40:
        found[0]["lookup_note"]="仅列出前 4 份投稿中的前 40 项，建议缩小搜索范围。"
    if notice:found[0]['lookup_note']=notice
    if more and len(found)>1:
        from replay_compare import compare_replays
        return compare_replays(url,found[:40],options,route,ctx)
    return found[:40]


def candidate_id(url,target):
    source=origin(url)
    if not source or not isinstance(target,str):return None
    if is_news_page(source):
        from combined_news import identifier
        ident=identifier(target)
        if ident:return ident
    key=bili_id(target,selected_part=not is_news_page(source))
    if key and target==video_page(key) and not (is_news_page(source) and '_p' in key):
        return key
    return None


def safe_target(url,target):
    return bool(candidate_id(url,target))


def choose(params,items,targets):
    """由界面与打包实测共同使用。只提交用户勾选的候选，原始查询不参与重新搜索。"""
    parents=params.get("urls") or []
    source=origin(parents[0]) if len(parents)==1 else None
    if not source or not params.get("post_search") or not 1<=len(targets)<=40 or len(set(targets))!=len(targets):
        _fail("publication_unconfirmed","选片信息已失效，请重新查找。")
    allowed={}
    for item in items:
        key=item.get("select_url")
        if (not safe_target(source,key) or item.get("public_route")!="post_search" or key in allowed
                or item.get("source_video_id")!=candidate_id(source,key)):
            _fail("work_mismatch","候选地址与检索结果不符，请重新查找。")
        allowed[key]={"title":item["title"],"owner":item["search_owner"]}
        if "_p" in item["source_video_id"]:
            allowed[key]["seconds"]=item.get("part_seconds")
    if not all(key in allowed for key in targets):
        _fail("work_mismatch","只能下载本次检索中勾选的作品。")
    new=dict(params,urls=list(targets),playlist=False,post_origin=source,
             post_matches={url:allowed[url] for url in targets})
    new.pop("post_search",None)
    return new


def check_selected(edition,info):
    from jiupai_editions import _words
    duration=edition.get("selected_part_seconds")
    if duration is not None:
        import math
        actual=info.get("duration")
        if type(actual) not in (float,int) or not math.isfinite(actual) or abs(actual-duration)>2:
            _fail("work_mismatch","分段片长与选片时的目录不一致，已停止下载。")
    title=_words(edition.get("selected_title")) if isinstance(edition.get("selected_title"),str) else ""
    if (not title or not isinstance(info.get("title"),str) or title!=_words(info.get("title"))
            or str(info.get("uploader_id"))!=edition.get("selected_owner")
            or info.get("availability") not in (None,"public") or info.get("entries") is not None
            or info.get("playlist_count") not in (None,1)):
        _fail("work_mismatch","投稿标题、作者或公开状态已变化，请重新查找并核对。")


def prepare_choices(params,urls):
    base=params.get("post_origin")
    records=params.get("post_matches")
    if (not base or origin(base)!=base or not isinstance(records,dict) or params.get("playlist")
            or params.get("mode","video") not in ("video","audio") or not 1<=len(urls)<=40 or len(set(urls))!=len(urls)):
        _fail("publication_unconfirmed","请重新查找并选择要保存的单条投稿。")
    output={}
    for url in urls:
        record=records.get(url)
        if not safe_target(base,url) or not isinstance(record,dict) or not record.get("title") or not record.get("owner"):
            _fail("publication_unconfirmed","原始选片资料不完整，请重新查找。")
        key=candidate_id(base,url)
        if key.startswith(('qq:','dwh:')):
            from combined_news import prepare_news
            output[url]=prepare_news(base,url,record)
            continue
        part="_p" in key
        entry=prepare_post(base,url) if is_news_page(base) else prepare_replay(base,url,selected_part=part)
        if part:
            seconds=record.get("seconds")
            no=int(entry['source_video_id'].split('_p')[-1])
            marker=f" p{no:02d} "
            title=record.get("title")
            if (type(seconds)!=int or seconds<=0 or not isinstance(title,str)
                    or marker not in title or "一直播" not in title.rsplit(marker,1)[-1]):
                _fail("work_mismatch","所选分段与目录不一致，请重新选择。")
            entry['selected_part_seconds']=seconds
            entry['replay_scope']=f"投稿者标注的一直播录像第 {no} 段，未核实是否为完整直播"
        entry.update(selected_title=record["title"],selected_owner=record["owner"])
        output[url]=entry
    return output
