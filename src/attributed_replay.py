"""核对公开投稿简介中明确标注的一直播或花椒原房间网址。"""
from dataclasses import dataclass
import html
import math
import re
from urllib.parse import parse_qs

from publisher_editions import _fail, _parts


@dataclass(frozen=True)
class Replay:
    bvid: str
    account: str
    seconds: float
    label: str
    scope: str


KNOWN = {
    "https://www.yizhibo.com/l/9aYbKs5u1jEFOY1i.html": Replay("BV1yx41147Wc","190159112",2990.241,
        "EXO 2017 年 9 月 12 日直播","投稿者标注的整场回放"),
    "https://www.huajiao.com/l/228725446": Replay("BV1gC4y1W7XR","212533621",195.568,
        "文艺芊儿《老爸》","投稿者标注的单曲现场"),
    "https://www.yizhibo.com/l/p-2Un6JNEOfMm9G1.html": Replay("BV1sW411i7b4","6335523",1190.842,
        "王源 · 冰雪大使挪威行","投稿者标注的活动录像"),
    "https://www.yizhibo.com/l/qLLF5R9hjbs-4bO0.html": Replay("BV1Gx41147sk","16979033",686.613,
        "赵丽颖 · 画出生命线公益活动","投稿者标注的公益直播录像"),
    "https://www.yizhibo.com/l/Wn0cVe0Upqj9cVQI.html": Replay("BV1DW411s7Mk","224792084",2177.566,
        "刘昊然 · 明星特别任务","投稿者标注的整场录像"),
    "https://www.yizhibo.com/l/b8GU2pkKwaY_EMHk.html": Replay("BV1Ks411a7W6","16968953",866.709,
        "张艺兴 · 明星特别任务 1 月 19 日","投稿者自行录屏，画面可能有卡顿"),
    "https://www.yizhibo.com/l/3vhC_6p9Mr4Vnalf.html": Replay("BV1et41147a9","23444103",4357.575,
        "Awaken-F · 明星特别任务","投稿者标注的直播录像"),
    "https://www.yizhibo.com/l/rlCbc-PrTg76ZGrS.html": Replay("BV1dx41177uw_p1","199180786",2720.169,
        "王青 · 明星特别任务","只保存直播录像，不含另附采访"),
    "https://www.yizhibo.com/l/UfAtWIPMTCYfIMfz.html": Replay("BV1wJ411g7mT_p1","1540664",1749.122,
        "王俊凯 · 9 月 21 日生日直播","投稿第一段，标注为全程"),
    'https://www.yizhibo.com/l/92Si0PfN89MYWWR1.html': Replay('BV1GW411v76k', '275412893', 2172.778, '魏巡 · 日本直播', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/MApT9TbP0PoeekwW.html': Replay('BV1E4411J7T7', '92999666', 2042.887, '宋祖儿 · 2019 年 5 月 15 日直播', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/NSP0kRwk6RJc5XX5.html': Replay('BV1cx411e75P', '37991610', 1142.476, '陈都灵 · 画出生命线公益活动', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/6CYWWlT2HIHRqn4U.html': Replay('BV1nx41147Sz', '37606835', 1201.942, '董璇 · 画出生命线公益活动', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/tmgBk89qqoHJYzDm.html': Replay('BV1Qx41147Q8', '3877843', 2071.223, '陈若轩 · 画出生命线公益活动', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/kuLQrZfdpPsls97O.html': Replay('BV11W411h7Aa', '20925715', 1540.385, '菅纫姿 · 猎场幕后聊天', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/YeNPXfoX1KiQf-VJ.html': Replay('BV1js411n7ij', '20303408', 2147.294, '朱一龙 · 2018 年 7 月 16 日直播', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/5hxDd6is95KgsTNv.html': Replay('BV16E41187HA_p1', '20303408', 2942.09, '朱一龙 · 云吃火锅', '投稿录像第一段'),
    'https://www.yizhibo.com/l/uY8RcCp-zdHtBBmY.html': Replay('BV1QA41187NH', '10106340', 2976.242, '魏千翔 · 2020 年 4 月 1 日直播', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/SVtxVPQhB1tOPaDA.html': Replay('BV1cb411H7wU', '23613150', 2876.173, '迪丽热巴 · 2018 年 12 月 18 日直播', '投稿者注明原房间的录像'),
    'https://www.yizhibo.com/l/cdp5BboBsDT0eRe4.html': Replay('BV1aW411N72J', '248745750', 1274.729, '迪丽热巴 · 生日直播', '投稿者注明原房间的录像'),
}

PROGRAMS = {
    "https://www.huajiao.com/l/229160768": (
        Replay("BV1qa4y1v7ck","212533621",236.089,"方艺谚《Waka Waka》","投稿者标注的单曲现场"),
        Replay("BV1HC4y1p7gK","212533621",268.689,"杨振宇《The Crush of Love》","投稿者标注的单曲现场"),
        Replay("BV175411x7v9","212533621",128.519,"涵涵儿《十面埋伏》","投稿者标注的单曲现场"),
        Replay("BV1SV411C795","212533621",174.489,"炫齐《菊次郎的夏天》","投稿者标注的单曲现场"),
        Replay("BV1CK411V7u2","212533621",306.337,"快嘴儿《新的每一天》","投稿者标注的单曲现场"),
        Replay("BV1c5411b7sQ","212533621",163.558,"雨泽音乐故事《三目童子》","投稿者标注的单曲现场"),
        Replay("BV1NK4y1k72f","212533621",164.138,"琵琶千千《昨夜小楼又东风》","投稿者标注的单曲现场"),
        Replay("BV1AQ4y1T72k","212533621",204.146,"艺海竹笛《翻身农奴把歌唱》","投稿者标注的单曲现场"),
        Replay("BV1ff4y1U7Az","212533621",165.740,"文艺芊儿《纸短情长》","投稿者标注的单曲现场"),
        Replay("BV1cQ4y1T7yf","212533621",796.281,"雨泽和文艺芊儿 · 现场选段","投稿者标注的节目选段"),
        Replay("BV15p4y1X79n","212533621",705.073,"炫齐 · 演奏与点评","投稿者标注的节目选段"),
        Replay("BV1kz411v7YD","212533621",781.675,"涵涵儿和杨振宇 · 现场选段","投稿者标注的节目选段"),
        Replay("BV1zz411B71g","212533621",984.270,"快嘴儿和艺海 · 现场选段","投稿者标注的节目选段"),
    ),
    "https://www.yizhibo.com/l/JrBg6Q80CZjjKGE-.html": (
        Replay("BV1ps411x7BU_p1","23211317",1573.591,"SNH48 双十一活动 · 第 1 段","投稿录像第 1 段，共 3 段"),
        Replay("BV1ps411x7BU_p2","23211317",1021.630,"SNH48 双十一活动 · 第 2 段","投稿录像第 2 段，共 3 段"),
        Replay("BV1ps411x7BU_p3","23211317",665.689,"SNH48 双十一活动 · 第 3 段","投稿录像第 3 段，共 3 段"),
    ),
    "https://www.yizhibo.com/l/9aYbKs5u1jEFOY1i.html": (
        KNOWN["https://www.yizhibo.com/l/9aYbKs5u1jEFOY1i.html"],
        Replay("BV1yx41147Zk_p1", "10710636", 1234.232, "EXO 2017 年 9 月 12 日直播 · 前半段", "柚宝ni 投稿第 1 段，共 2 段"),
        Replay("BV1yx41147Zk_p2", "10710636", 1957.023, "EXO 2017 年 9 月 12 日直播 · 后半段", "柚宝ni 投稿第 2 段，共 2 段"),
    ),
}

PROGRAMS["https://www.yizhibo.com/l/UUmhcBab25WXDwS_.html"] = (
    Replay("BV15x41157Nt_p1","198777542",3553.928,"潘粤明 · 明星特别任务 · 完整版","投稿者标注的完整版"),
    Replay("BV15x41157Nt_p2","198777542",1187.403,"潘粤明 · 明星特别任务 · 剪辑版","投稿者标注的剪辑版"),
)

VERIFIED_PARTS = {entry.bvid for entries in (*PROGRAMS.values(), KNOWN.values()) for entry in entries if "_p" in entry.bvid}


# 根据 0.6.59 目录的独立成片回执补入单集。下载时仍核对出处、作品编号、账号和片长。
RECOVERED = {
    'https://www.yizhibo.com/l/soimJ_8GY0OklJF7.html': Replay('BV1KW411a7Cs','32081362',1842.295,'【李沁】明星特别任务直播20170526',"已核验的单集投稿"),
    'https://www.yizhibo.com/l/VaCDOsPvzQ1pp0nC.html': Replay('BV16E411x7sp','88821228',1990.81,'【李一桐】2019.6.16 明星特别任务之微博电影之夜直播',"已核验的单集投稿"),
    'https://www.yizhibo.com/l/CLaqpp_S_hXLS_0L.html': Replay('BV1S4411N7EE','92999666',2931.482,'【宋祖儿】20190610直播-明星特别任务',"已核验的单集投稿"),
    'https://www.yizhibo.com/l/4UyZee8baqztVzNr.html': Replay('BV1QK411V7BK','27759073',4411.561,'4.15（完整版）张云龙一直播',"已核验的单集投稿"),
    'https://www.yizhibo.com/l/lQH8dRvSm8_AuXWp.html': Replay('BV1L4411P7t8','4192587',2932.576,'【高嘉朗】20190612 尖头皮鞋是我的使命 #明星特别任务#（一直播）',"已核验的单集投稿"),
    'https://www.yizhibo.com/l/CzRd8Y5qQZlREZ6c.html': Replay('BV1ZW411K75P','248449203',2123.023,'【查杰】2018.04.11 明星特别任务-一直播',"已核验的单集投稿"),
    'https://www.yizhibo.com/l/83GVKbX0NDryzbYn.html': Replay('BV1Us41167Bm','12711180',1650.581,'【宋茜】160903 一直播 芭莎公益慈善',"已核验的单集投稿"),
}


def reference(room,bvid):
    entries = PROGRAMS.get(room) or (KNOWN.get(room) or RECOVERED.get(room),)
    return next((entry for entry in entries if entry and entry.bvid==bvid),None)


def _old_mobile_share(url):
    # 部分旧分享在 .html 之后反复转义 &，并把 from 放到了第二个问号后。
    # 仅接收原站这种完整形式，丢弃两个分享参数，拒绝附带的路径或额外地址。
    if not isinstance(url,str) or len(url)>512:
        return None
    match=re.fullmatch(
        r"https?://m\.yizhibo\.com/l/([a-zA-Z0-9_-]{16})\.html&(?:amp;){0,6}"
        r"memberid=[a-zA-Z0-9_-]{16}\?from=[a-zA-Z0-9_.-]{1,48}",url)
    return "https://www.yizhibo.com/l/"+match[1]+".html" if match else None


def room_url(url):
    old = _old_mobile_share(url)
    if old:
        return old
    p = _parts(url)
    if not p or p.fragment:
        return None
    query = parse_qs(p.query, keep_blank_values=True)
    tracking = {"p_from", "from", "source", "platform", "qd"}
    if p.hostname == "h.huajiao.com" and p.path == "/l/index":
        values = query.get("liveid", [])
        owners = {"author", "userid"}
        if (set(query) <= tracking | owners | {"liveid"} and len(values) == 1
                and all(len(query[k]) == 1 and re.fullmatch(r"[0-9]{1,18}", query[k][0]) for k in owners & query.keys())
                and re.fullmatch(r"[1-9][0-9]{3,13}", values[0])):
            return "https://www.huajiao.com/l/" + values[0]
        return None
    if p.hostname in ("www.yizhibo.com","m.yizhibo.com","wb.yizhibo.com","new.yizhibo.com","yizhibo.com"):
        members = {"memberid", "share_memberid"}
        if set(query) - tracking - members:
            return None
        for k in members & query.keys():
            if len(query[k])!=1:return None
            if re.fullmatch(r"[A-Za-z0-9_-]{16}",query[k][0]):continue
            # 旧移动分享有时以两个点结束。只识别这组已观察到的双参数，丢弃分享身份。
            if (k!='share_memberid' or p.hostname!='m.yizhibo.com' or 'memberid' not in query
                    or not re.fullmatch(r"[A-Za-z0-9_-]{22}\.\.",query[k][0])):
                return None
        m = re.fullmatch(r"/l/([A-Za-z0-9_-]{16})\.html/?",p.path)
        return f"https://www.yizhibo.com/l/{m[1]}.html" if m else None
    if set(query) - tracking:
        return None
    if p.hostname in ("www.huajiao.com","huajiao.com"):
        m = re.fullmatch(r"/l/([1-9][0-9]{3,13})/?",p.path)
        return f"https://www.huajiao.com/l/{m[1]}" if m else None
    return None


def bili_id(address,*,selected_part=False):
    p = _parts(address)
    if not p or p.hostname not in ("www.bilibili.com","bilibili.com") or p.fragment:
        return None
    query = parse_qs(p.query, keep_blank_values=True)
    if set(query) - {"spm_id_from","vd_source","p"}:
        return None
    m = re.fullmatch(r"/video/(BV[0-9A-Za-z]{10})/?",p.path)
    if not m:
        return None
    if "p" not in query:
        return m[1]
    parts = query["p"]
    if len(parts) != 1 or not re.fullmatch(r"[1-9]\d{0,2}", parts[0], re.ASCII):
        return None
    key = m[1] + "_p" + parts[0]
    return key if selected_part or key in VERIFIED_PARTS else None


def video_page(bvid):
    base, _, part = bvid.partition("_p")
    return "https://www.bilibili.com/video/"+base+"/" + ("?p="+part if part else "")


def prepare_replay(original, video,*,selected_part=False):
    room, bvid = room_url(original), bili_id(video,selected_part=selected_part)
    if not room or not bvid:
        _fail("publication_unconfirmed","请使用一条原房间链接和一条哔哩哔哩单视频链接。")
    known = reference(room,bvid)
    if bvid in VERIFIED_PARTS and not known:
        _fail("publication_unconfirmed","这个投稿分段与所选原房间不匹配。")
    share = room if _old_mobile_share(original) or {"memberid", "share_memberid"} & parse_qs(_parts(original).query).keys() else original
    return dict(input_work_url=room, input_share_url=share, published_url=video_page(bvid), source_video_id=bvid, replay_bvid=bvid,
                public_route="attributed_replay", replay_scope=known.scope if known and known.bvid==bvid else "投稿者标注的回放或节目片段")


def matches_room(description,room):
    text = html.unescape(description or "")
    urls = re.findall(r'''https?://[^\s<>"'（）【】、。，；]+''', text)
    rooms = {value for url in urls if (value:=room_url(url.rstrip(").,;]")))}
    # 一个简介同时出现已识别和未识别的原站房间时，不能仅凭第一个匹配。
    room_ids=set(re.findall(r'https?://(?:[A-Za-z0-9-]+\.)?yizhibo\.com/l/([A-Za-z0-9_-]{16})\.html',text))
    ambiguous = "yizhibo.com/" in room and room_ids!={room.rsplit('/',1)[-1][:-5]}
    return not ambiguous and rooms=={room}


def extract_replay(ydl, edition, inspect_only):
    info = ydl.extract_info(edition["published_url"], download=False, process=False)
    bvid, room = edition["replay_bvid"], edition["input_work_url"]
    if (not isinstance(info,dict) or info.get("extractor_key")!="BiliBili" or info.get("id")!=bvid
            or info.get("_type","video")!="video" or info.get("is_live") or info.get("live_status") in ("is_live","is_upcoming","post_live")
            or bili_id(info.get("webpage_url"),selected_part=bool(edition.get('selected_part_seconds')))!=bvid):
        _fail("work_mismatch","未能确认这是一条独立的哔哩哔哩点播视频。")
    seconds = info.get("duration")
    account = str(info.get("uploader_id") or "")
    if edition.get("selected_owner"):
        from public_post_search import check_selected
        check_selected(edition,info)
    if not matches_room(info.get("description"),room) or not re.fullmatch("[1-9][0-9]{0,19}",account):
        _fail("publication_unconfirmed","投稿简介未唯一标注这条原房间链接，无法确认节目出处。")
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<=0:
        _fail("unconfirmed_video","该录像缺少可核对的片长。")
    known = reference(room,bvid)
    if known and known.bvid==bvid and (known.account!=account or abs(known.seconds-seconds)>2):
        _fail("work_mismatch","该投稿的账号或片长已变化，无法按已核对的录像保存。")
    edition.update(replay_owner=str(info.get("uploader") or account),replay_account=account,replay_seconds=seconds)
    info.update(_local_duration_validation="strict_bidirectional",_local_expected_duration=seconds,_local_duration_tolerance_seconds=2,
                _local_check_replay_tracks=bool((known or edition.get("selected_owner")) and room.startswith("https://www.yizhibo.com/")))
    return ydl.process_ie_result(info,download=not inspect_only)
