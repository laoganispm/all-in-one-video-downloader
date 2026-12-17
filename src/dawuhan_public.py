"""核对大武汉正文中署名九派新闻的独立点播，跟随公开播放器声明。"""
import json
import re
import html
from urllib.parse import parse_qs, urlencode, urljoin

from yt_dlp.utils import clean_html, get_element_by_class, get_element_html_by_class

from common import AppError
from publisher_editions import _fail, _parts, read_public_text
from publisher_players import article_player, player_id


# 只作选片索引。下载时读取原稿和当前播放器，不缓存媒体地址。
STORIES = {
    '46876876': ('150204', '2025-12-17', 33, '抢险救灾车辆通行新规发布 ：个人等未获批自行前往灾区车辆不免费'),
    '46828138': ('141888', '2025-06-07', 901, '清华“搬砖男孩”林万东返乡现状：713分考上清华，毕业后作为定向选调生返回家乡，如今任驻村干部助力乡村振兴'),
    '46824442': ('141176', '2025-05-28', 125, '九月武汉见，武汉十所高校为高考生送上祝福'),
    '46802978': ('136704', '2025-03-26', 13, '雷军回武汉大学引围观，“雷军班”学生人手一个小米礼盒'),
    '46802410': ('136549', '2025-03-25', 10, '10名学生每人10万，雷军回母校给武大学生颁“雷军草越奖学金”'),
    '46801724': ('136424', '2025-03-23', 13, '程序员爸爸推3岁儿子跑完21公里，“今天2个半小时完赛，平常自己跑1个半小时”'),
    '46801693': ('136420', '2025-03-23', 10, '台湾男生2小时39分完赛武汉马拉松，“武汉樱花、黄鹤楼超赞的”'),
    '46801640': ('136403', '2025-03-23', 15, '武汉市民给马拉松选手送肉圆子藕夹，选手：美味，这不吃太亏了'),
    '46801627': ('136401', '2025-03-23', 32, '17岁男高中生汉马健康跑第一名冲线：没发挥到最好，看到黄鹤楼很亲切'),
    '46801619': ('136398', '2025-03-23', 7, '武汉马拉松连海绵都是“樱花”的形状，志愿者：用来给选手降温和擦汗'),
    '46801617': ('136397', '2025-03-23', 64, '安徽一教师脸上贴樱花贴纸跑汉马：希望享受赛道同时也拿好成绩，期待跑到黄鹤楼、沿江大道'),
    '46801613': ('136394', '2025-03-23', 11, '樱花季越江湖！2025年武汉马拉松4万名跑者开跑，起点洒下满天樱花花瓣'),
    '46801608': ('136391', '2025-03-23', 9, '满城樱花最美赛道，2025年武汉马拉松，4万名跑者开跑，一路生花，这是独属于武汉的浪漫'),
    '45809961': ('133023', '2025-01-29', 167, '九派vlog｜探班春晚武汉分会场彩排现场'),
    '45808185': ('133012', '2025-01-29', 71, '九派vlog | 跟着春晚逛武汉——武汉大学篇'),
    '45808161': ('133011', '2025-01-29', 43, '九派vlog | 跟着春晚逛武汉——长江大桥篇'),
    '45808107': ('133010', '2025-01-29', 69, '九派vlog | 跟着春晚逛武汉——黄鹤楼篇'),
    '45808044': ('133008', '2025-01-29', 71, '九派vlog | 跟着春晚逛武汉——江汉关篇'),
    '45808001': ('133009', '2025-01-29', 87, '九派vlog | 跟着春晚逛武汉——光谷广场、湖北省博物馆篇'),
    '45807901': ('133007', '2025-01-29', 49, '九派vlog | 跟着春晚逛武汉——江汉路篇'),
    '45807358': ('133005', '2025-01-29', 47, '九派vlog | 跟着春晚逛武汉——巴公房子篇'),
    '45795167': ('132960', '2025-01-28', 12, '消防员坚守“春晚武汉分会场”彩排现场，寒风中每天工作到凌晨四五点，“现场看彩排比在电视上更震撼”，在武汉祝大家新春快乐'),
    '45795154': ('132959', '2025-01-28', 10, '记者探班春晚武汉分会场，凌晨四点演员和工作人员仍在排练打磨细节，演员：也不可能说不累但值得'),
    '45785027': ('132907', '2025-01-28', 8, '朱一龙李现二搭春晚回到家乡湖北，登上春晚武汉分会场，5年前两人曾同台献唱《你好2020》'),
    '45785020': ('132906', '2025-01-28', 8, '李现杨紫新剧《国色芳华》收官，李现今晚将登春晚武汉分会场“祝大家经人间百态，见世间繁华仍守得希望不灭，信念不离，明月不弃”'),
    '45784989': ('132903', '2025-01-28', 9, '朱一龙杨恩又将登春晚武汉分会场，两人曾在武汉拍摄《人生大事》，杨恩又再现丸子头，朱一龙感叹“长高不少”'),
    '45199948': ('131999', '2025-01-10', 185, '九派Vlog：武汉两会现场听报告'),
    '11664289': ('64506', '2022-07-29', 83, '百花奖60年｜祝希娟：当年谢晋启用年轻人'),
}
BASE = "https://www.app.dawuhanapp.com"
CATALOG = BASE+"/s?"+urlencode({"wd":"九派新闻","app":"视频"})
PLAYER = "https://app.app.dawuhanapp.com/video/player/"
MEDIA = "video.app.dawuhanapp.com"
CREDIT = re.compile(r"(?:^|[（(\s])(?:视频来源|来源|视频)\s*[：:]\s*九派新闻(?=$|[）)\s])")


def is_catalog(url):
    page=_parts(url)
    return bool(page and page.scheme=="https" and page.hostname=="www.app.dawuhanapp.com"
                and page.path=="/s" and not page.fragment
                and parse_qs(page.query,keep_blank_values=True)=={"wd":["九派新闻"],"app":["视频"]})


def story_url(ident):
    path = "/p/" if ident == "46876876" else "/shipin/p/"
    return BASE + path + ident + ".html"


def canonical(url):
    p = _parts(url)
    if not p or p.hostname not in ("www.dawuhanapp.com","www.app.dawuhanapp.com","dawuhanapp.com"):
        return None
    if p.query or p.fragment or not re.fullmatch(r"/(?:shipin/)?p/[1-9][0-9]{1,12}\.html",p.path):
        return None
    return BASE + p.path


def _require(check, message):
    if not check:
        _fail("publisher_player_unavailable",message)


def identify(page, text, strict):
    selected = article_player(page,text)
    main = get_element_html_by_class("video-main",text) or ""
    body = (clean_html(get_element_by_class("description",main)) or "").strip()
    date = (clean_html(get_element_by_class("date",main)) or "").strip()
    byline = bool(CREDIT.search(body) or (
        re.search(r"(?:^|\s)拍摄[：:]\s*九派新闻记者\s+",body) and re.search(r"\s剪辑[：:]\s*九派新闻\s+",body)))
    if not byline:
        byline=bool(re.search(r"[（(]来源九派新闻\s+发布[\u4e00-\u9fff]{2,5}[）)]$",body))
    joint=bool(re.search(r"[（(]武汉发布\s+九派新闻\s+可视化实验室(?:\s+[\u4e00-\u9fff]{2,5}){1,5}[）)]$",body))
    article = page.rsplit("/",1)[1].split(".")[0]
    ref = STORIES.get(article)
    if not selected or not (byline or joint):
        if strict or ref:
            _fail("publication_unconfirmed","正文没有唯一的主播放器或明确的九派新闻署名，未切换到其他视频。")
        return None
    title,frame = selected
    query = parse_qs(_parts(frame).query,keep_blank_values=True)
    vid = player_id(frame)
    _require(vid and query.get("sid")==["10001"] and query.get("customid",["10001"])==["10001"]
             and re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?",date),
             "正文中的播放器或发布时间不完整。")
    if ref and (vid!=ref[0] or date[:10]!=ref[1] or title!=ref[3]):
        _fail("work_mismatch","大武汉正文的标题、日期或视频编号已变化，请重新核对报道。")
    return dict(page=page,article=article,vid=vid,date=date[:10],frame=frame,title=title,
                credit="武汉发布、九派新闻、可视化实验室" if joint else "九派新闻")


def check_config(config):
    _require(isinstance(config,dict) and config.get("videoPreview")==0 and config.get("isShowAd")==0
             and config.get("videoInfoPath")=="/video/player/video?sid=10001&type=video",
             "该播放器未提供可确认的公开完整版。")


def video_info(story, config, data):
    check_config(config)
    vid = story["vid"]
    _require(isinstance(data,dict) and data.get("status")==1 and str(data.get("vid"))==vid
             and not any(data.get(k) for k in ("preview","trial","drm","vip","pay","encrypted","isLive")),
             "原稿播放器没有返回所选节目的公开点播。")
    duration = data.get("time")
    files = data.get("file")
    _require(type(duration) is int and 0<duration<=86400 and isinstance(files,dict),"原稿播放器缺少片长或媒体信息。")
    ref = STORIES.get(story["article"])
    if ref and duration!=ref[2]:
        _fail("work_mismatch","所选节目的片长已经变化，未开始下载。")
    formats=[]
    for quality,key in enumerate(("url","sd","hd","ed")):
        item=_parts(files.get(key))
        if not item or item.hostname!=MEDIA or item.query or item.fragment:
            continue
        if not re.fullmatch(r"/fs/transcode/[0-9]{8}/[a-f0-9]+/[a-zA-Z0-9_-]+\.mp4",item.path):
            continue
        address="https://"+MEDIA+item.path
        if not any(f["url"]==address for f in formats):
            formats.append(dict(format_id=key,url=address,ext="mp4",quality=quality))
    _require(formats,"原稿播放器未给出可核对的普通视频文件。")
    return dict(id=vid,title=story["title"],webpage_url=story["page"],extractor="dawuhan:jiupai",
                extractor_key="DawuhanJiupai",uploader=story.get("credit","九派新闻"),duration=duration,formats=formats,
                _local_source_video_id=vid,_local_public_route="jiupai_article_player",
                _local_article_id=story["article"],_local_date=story["date"],
                _local_duration_validation="strict_bidirectional",_local_expected_duration=duration,
                _local_duration_tolerance_seconds=min(1,duration*.1))


def resolve(page,route,ctx,*,strict=False):
    url=canonical(page)
    if not url:
        _fail("publication_unconfirmed","请选择一条大武汉刊发的九派新闻视频报道。")
    def read(address,limit=512*1024):
        try:
            return read_public_text(address,route,ctx,limit=limit)[0]
        except AppError as exc:
            if getattr(exc,"code",None)!="publication_unavailable":
                raise
            _fail("publication_unavailable","大武汉的原稿或播放器暂时无法读取，请稍后重试。",str(exc))
    def obj(address):
        try:
            return json.loads(read(address,65536))
        except (ValueError,RecursionError):
            _fail("publisher_player_unavailable","大武汉播放器未返回有效的节目资料。")
    ctx.progress(0,"正在核对九派新闻署名和正文主播放器")
    story=identify(url,read(url),strict)
    if not story:
        return None
    markup=read(story["frame"])
    for name,value in (("sid","10001"),("vid",story["vid"]),("type","video")):
        _require(re.findall(r"var\s+php_"+name+r"\s*=\s*'([^']*)';",markup)==[value],
                 "正文主播放器中的视频编号或类型不匹配。")
    config=obj(PLAYER+"config?sid=10001&type=video")
    check_config(config)
    data=obj(PLAYER+f"video?sid=10001&vid={story['vid']}&type=video")
    return video_info(story,config,data)


def catalog_page(text,number):
    listing=get_element_html_by_class("dwh-search-results",text) or ""
    result={}
    for link,title in re.findall(r'<h3>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>\s*</h3>',listing,re.S|re.I):
        page=canonical(urljoin(BASE,html.unescape(link)))
        name=" ".join((clean_html(title) or "").split())
        if page and name and len(name)<=300:
            result.setdefault(page,name)
    expected=CATALOG+"&page="+str(number+1)
    more=any(urljoin(CATALOG,html.unescape(s))==expected for s in
             re.findall(r'<a href="([^"]+)" data-home-load-more\b',text))
    return result,more


def catalog(route,ctx):
    """顺序读取发布方展示的分页。已核对标题用于加速，点击下载时仍需复核原稿。"""
    found={};unknown=0;limited=False;unavailable=0
    for number in range(1,8):
        ctx.check_cancel()
        ctx.progress(min(75,number*12),f"正在读取大武汉的九派新闻视频栏目，第 {number} 页")
        u=CATALOG if number==1 else CATALOG+"&page="+str(number)
        try:
            body,_=read_public_text(u,route,ctx,limit=512*1024)
        except AppError as exc:
            if getattr(exc,"code",None)!="publication_unavailable":raise
            if found:
                limited=True
                break
            _fail("publication_unavailable","暂时无法读取大武汉视频栏目。可改用本地列表或直接粘贴报道原文。")
        cards,more=catalog_page(body,number)
        for page,title in cards.items():
            if page in found:continue
            if len(found)>=100:
                limited=True
                break
            article=page.rsplit("/",1)[1].split(".")[0]
            ref=STORIES.get(article)
            if ref:
                if ref[3]!=title:continue
                credit="九派新闻"
            else:
                if unknown>=25:
                    limited=True
                    continue
                unknown+=1
                ctx.check_cancel()
                ctx.progress(min(90,number*12+6),"正在核对新报道的署名和正文播放器")
                try:
                    markup,_=read_public_text(page,route,ctx,limit=512*1024)
                    record=identify(page,markup,False)
                except AppError as exc:
                    if getattr(exc,"code",None) not in ("publication_unavailable","publisher_player_unavailable","work_mismatch"):raise
                    unavailable+=1
                    continue
                if not record or record["title"]!=title:continue
                credit=record["credit"]
            found[page]=dict(url=page,select_url=page,title=title if credit=="九派新闻" else "【联合署名】"+title,
                             publisher=credit,public_route="dawuhan_catalog")
        if not more or not cards or len(found)>=100:break
    else:
        limited=True
    if not found:
        _fail("publication_unconfirmed","本次没有找到能确认署名及正文播放器的九派视频报道。")
    note="仅展示本次已核实的部分条目。" if limited or unavailable else ""
    return list(found.values()),note
