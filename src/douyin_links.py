"""识别抖音作品的标准地址、分享地址和网页弹窗地址。不得从推荐列表猜作品编号。"""
import re
from urllib.parse import parse_qs, urlsplit
from common import AppError

_PAGES = frozenset({'douyin.com','www.douyin.com','m.douyin.com','iesdouyin.com','www.iesdouyin.com'})
_SHORT = 'v.douyin.com'
_ID = re.compile(r'[1-9][0-9]{5,21}')

def _parts(url):
    try:
        p=urlsplit(url)
        if (p.scheme in ('http','https') and p.hostname in _PAGES|{_SHORT}
                and p.port is None and p.username is None and p.password is None):
            return p
    except (UnicodeError,ValueError):
        pass
    return None

def is_douyin_link(url):
    return _parts(url) is not None

def _reject():
    error=AppError('抖音作品编号无效或互相冲突。请打开目标视频，重新复制该作品的分享链接。')
    error.code='invalid_video_id'
    raise error

def work_id(url):
    p=_parts(url)
    if not p or p.hostname==_SHORT:
        return None
    found=re.fullmatch(r'/(?:share/)?video/([0-9]+)/?',p.path)
    if not found and not (p.path in ('','/','/discover','/discover/','/recommend','/recommend/')
                          or p.path.startswith(('/user/','/search/','/jingxuan/','/hot/'))):
        return None
    values=parse_qs(p.query,keep_blank_values=True).get('modal_id',[])
    if found:
        values.append(found[1])
    if not values:
        return None
    if len(set(values))!=1 or not _ID.fullmatch(values[0]):
        _reject()
    return values[0]

def canonical(url):
    number=work_id(url)
    return 'https://www.douyin.com/video/'+number if number else url

def redirected_id(source,final):
    """短链只有在最终地址仍是抖音且明确指向一部作品时才能使用。"""
    p=_parts(source)
    if not p:
        return None
    requested=work_id(source)
    observed=work_id(final) if final else None
    if requested and observed and requested!=observed:
        _reject()
    if requested:
        return requested
    if p.hostname==_SHORT and re.fullmatch(r'/[A-Za-z0-9_-]{3,80}/?',p.path):
        return observed
    return None
