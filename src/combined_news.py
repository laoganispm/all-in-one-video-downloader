"""合并九派机构投稿、认证频道和已核对的大武汉报道目录。"""
from common import AppError,Cancelled
from media_choices import news_video
from publisher_editions import _fail
from jiupai_editions import PUBLISHER,PUBLIC_CHANNEL,_words
from dawuhan_public import STORIES,canonical,story_url


def identifier(address):
    article=news_video(address)
    if article:return 'qq:'+article
    if isinstance(address,str) and canonical(address)==address:
        key=address.rsplit('/',1)[-1].split('.')[0]
        if key in STORIES and story_url(key)==address:return 'dwh:'+key
    return None


def _other(address,title,source,local):
    return dict(url=address,select_url=address,title=title,source_video_id=identifier(address),
                publisher=PUBLISHER,search_owner=PUBLISHER,search_source=source,title_match=True,
                local_reference=local,public_route='post_search')


def combine(entries,query,route,ctx,notice=''):
    from tencent_news_public import channel_items
    terms=[_words(t) for t in query.replace(PUBLISHER,' ').split() if _words(t)]
    if not terms:_fail('search_term_invalid','请填写新闻关键词。')
    def matches(title):
        words=_words(title)
        return all(term in words for term in terms)
    found=[]
    if not notice and entries:notice=entries[0].get('lookup_note','')
    for row in entries:
        item=dict(row,search_source='哔哩哔哩')
        item.pop('lookup_note',None)
        found.append(item)
    ctx.check_cancel()
    try:
        author,items=channel_items(PUBLIC_CHANNEL,ctx,route=='direct')
        if author!=PUBLISHER:_fail('work_mismatch','机构认证发生变化。')
        for target,title in items.items():
            if news_video(target) and matches(title):
                found.append(_other(target,title,'腾讯新闻',False))
    except Cancelled:raise
    except (OSError,AppError,ValueError,TimeoutError) as exc:
        ctx.diagnostics.append('九派认证频道查询未完成。'+str(exc)[:150])
        notice+='腾讯新闻频道暂不可用。'
    ctx.check_cancel()
    for key,(_,_,_,title) in STORIES.items():
        if matches(title):
            found.append(_other(story_url(key),title,'大武汉',True))
    if not found:
        _fail('no_public_match',notice+'未找到相符的九派新闻视频，可尝试缩短关键词。')
    def score(row):
        title=_words(row['title'])
        return (-sum(term in title for term in terms),not title.startswith(terms[0]),bool(row.get('local_reference')))
    relevant=[row for row in found if matches(row['title'])]
    if not relevant:notice+='标题未匹配所有关键词，以下为九派新闻的其他投稿。'
    candidates=sorted(relevant or found,key=score)
    result=candidates[:40]
    if len(candidates)>40:notice+='仅显示前 40 项。'
    if notice:result[0]['lookup_note']=notice
    return result


def prepare_news(base,address,record):
    key=identifier(address)
    if not key or record.get('owner')!=PUBLISHER or not isinstance(record.get('title'),str) or not _words(record['title']):
        _fail('publication_unconfirmed','该项缺少机构或标题信息，请重新搜索。')
    if key.startswith('dwh:') and _words(STORIES[key[4:]][3])!=_words(record['title']):
        _fail('work_mismatch','大武汉原稿编号与所选标题不符。')
    return dict(input_share_url=base,published_url=address,selected_title=record['title'],
                selected_owner=PUBLISHER,selected_article=key,
                public_route='jiupai_article_player' if key.startswith('dwh:') else 'tencent_news_video')


def verify_news(edition,info):
    key=edition.get('selected_article')
    address=edition.get('published_url')
    if (not key or key!=identifier(address) or not isinstance(info,dict)
        or info.get('webpage_url')!=address or info.get('_local_public_route')!=edition['public_route']
        or not info.get('_local_source_video_id') or info.get('id')!=info.get('_local_source_video_id')
        or info.get('uploader')!=PUBLISHER or not isinstance(info.get('title'),str)
        or _words(info['title'])!=_words(edition['selected_title'])
        or info.get('is_live') or info.get('entries') is not None):
        _fail('work_mismatch','原文、发布者或标题已变化，未下载这条报道。')
    if key.startswith('dwh:') and (info.get('_local_article_id')!=key[4:] or info['id']!=STORIES[key[4:]][0]):
        _fail('work_mismatch','所选报道的正文播放器编号不匹配。')
