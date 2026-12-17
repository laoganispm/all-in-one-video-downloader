"""核对九派新闻在大武汉发布的署名稿和其机构账号发行的同一节目。"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import re
import unicodedata
from urllib.parse import parse_qs

from yt_dlp.utils import clean_html, get_element_by_class, get_element_html_by_class

from attributed_replay import bili_id, video_page
from common import AppError
from publisher_editions import _fail, _parts, read_public_text
from publisher_players import article_player, player_id


@dataclass(frozen=True)
class Edition:
    article_id: str
    title: str
    date: str
    editor: str
    wording: str
    vid: str
    article_cover: str
    bvid: str
    post_title: str
    post_cover: str
    seconds: float

    @property
    def article_url(self):
        return f"https://www.app.dawuhanapp.com/shipin/p/{self.article_id}.html"


# 两处公开海报的实际构图及裁切、文章全文和单集投稿资料见 2026-12-14 发行页核验记录。
WORKS = (
    Edition(
        "46824442", "九月武汉见，武汉十所高校为高考生送上祝福", "2025-05-28", "周琛",
        "高考倒计时十天，九派新闻联合武汉十所高校为考生送上祝福！祝所有考生落笔生花，圆梦今夏，九月我们武汉见！",
        "141176", "/c/10001/202505/0065a9ebbbb0f6bf8f23c6c3f815378f.jpeg",
        "BV1D1jizLENZ", "九月武汉见！武汉十所高校为高考生送上祝福",
        "5b9531d20d4c2764f230b7521d9682a81a7b16c2.jpg", 125.341,
    ),
    Edition(
        "45809961", "九派vlog｜探班春晚武汉分会场彩排现场", "2025-01-29", "郑慧",
        "春晚武汉分会场开场表演的气势是如何展现的？是凌晨4点的排练，是导演一句句的“再来一条”。来和九派新闻记者一起探班春晚彩排现场！",
        "133023", "/c/10001/202501/021996f4e086baffa7eb4648e674187c.png",
        "BV1gHFheFEE5", "春晚武汉分会场开场表演的气势是如何展现的？是凌晨4点的排练、是导演一句句的“再来一条”···来和九派新闻记者一起探班春晚彩排现场！",
        "cdb9197175a2cbff029ee858b57b269c3c060227.jpg", 166.622,
    ),
    Edition(
        "45808185", "九派vlog | 跟着春晚逛武汉——武汉大学篇", "2025-01-29", "郑慧",
        "跟着春晚逛武汉，这一期我们走进武汉大学。武汉大学出现在央视蛇年春晚武汉分会场，曾经获得过国家最高科学技术奖的李德仁院士和他的夫人，还有武汉大学的学生们也在春晚上给观众朋友们拜年。",
        "133012", "/c/10001/202501/e12ce6d45f49d94b0b37da46bf0f8c80.png",
        "BV1MWFheZEFZ", "跟着春晚游武汉——武汉大学篇",
        "e44824eb20faa256423f5677cafc88d8e8e49244.png", 71.342,
    ),
)
BY_ARTICLE = {work.article_id: work for work in WORKS}
ACCOUNT = "1955655610"
PUBLISHER = "九派新闻"
PUBLIC_CHANNEL = "https://news.qq.com/omn/author/8QMf1nla7YwVujre"
CERTIFICATION = "武汉晨报九派新闻官方账号"
SHANGHAI = timezone(timedelta(hours=8))

# 公开机构主页的选片索引。与原站 oakId 无对应关系。来源见两站媒体发行复核-20261215。
POSTS = {
    'BV1EmUAzmEhx': ('2026-12-15', 18.32, '武汉大雪下了一夜，武汉交警清晨5点半铲除积雪，保障早高峰交通'),
    'BV1pHUPzsE5Y': ('2026-12-15', 18.715, '武汉大雪下了一夜，记者直击清晨6点武汉大雪 ：地面已有积雪，交警、环卫连夜铲雪'),
    'BV11jCDz1Eos': ('2026-12-14', 18.784, '武汉清凉寨积雪已有3厘米厚 ，银装素裹、白茫茫一片'),
    'BV1K2kSzVECk': ('2026-12-07', 3438.712, '对话孙文竹：一个人的长江漂流'),
    'BV1A4CuzZESk': ('2026-12-06', 14.419, '张雪叮嘱小朋友玩机车要戴头盔 ：不戴头盔，喊你爸爸来打屁股'),
    'BV1dxk4ztEiQ': ('2026-12-04', 7.221, '中国女足4比0马拉维斩获三连胜，中国女足夺得永川女足赛冠军。'),
    'BV1e915zaEhn': ('2026-11-29', 5.944, '史上最强厄尔尼诺来袭 ！11月29日报道，下周全国部分地区回暖，武汉直冲26℃'),
    'BV1Jr15z6E5a': ('2026-11-29', 278.755, '亚洲最长地铁环线——武汉地铁12号线运行满月！'),
    'BV1My1PzZEDm': ('2026-11-28', 27.12, '女孩回应跪地10分钟心肺复苏救回同学  ：爸爸妈妈都是医生，妈妈心内科，爸爸神经内科'),
    'BV1EgW26xEeG': ('2026-11-11', 39.45, '励志！武汉一大学生抬钢筋赚生活费，还练出腹肌，带动同学找兼职'),
    'BV14gxv6CEGW': ('2026-10-30', 35.712, '29岁程序员三天做出的小程序火了 ：给对象做的玩具，起名“还买么”'),
    'BV1YNhb6nEXp': ('2026-09-23', 37.337, '11岁男孩用流利英语帮摊主谈生意，妈妈：我和他爸爸初高中学历，都不懂英语'),
    'BV1EmTX6iEqS': ('2026-07-06', 32.577, '景德镇狂风暴雨打碎大量瓷器 ：有摊主损失了100多件作品 ，是三四个月的心血'),
    'BV1g4AuzqEeT': ('2026-03-22', 11.609, '汉马半马冠军出炉——房博：汉马很好樱花很美，想成为女儿的骄傲'),
    'BV1gRBWB7E3m': ('2025-12-22', 57.933, '广州动物园保安飙英语讲解走红，网友亲切称他为“广动外交官”'),
    'BV1MpnqzRE6j': ('2025-09-29', 19.25, '老外带机器人旅游搭子错峰游武汉，美国老外cos李白给黄鹤楼写Rap'),
    'BV1bQ8FzkEPu': ('2025-07-23', 36.857, '景德镇陶阳里步行街从门票53元到免费开放：此前门票不退款，以后都不会再收费'),
    'BV1MwTQzbEnS': ('2025-06-08', 561.34, '713分考入清华，林万东回应毕业后投身基层服务：把个人选择融入国家需要'),
    'BV1662ZY9EEH': ('2024-10-15', 137.368, '见“郑”武网：武汉网球再次焕发光彩'),
    'BV17m411o7Qc': ('2024-03-19', 42.879, '武汉赏樱花期地图出炉：全市百株以上的樱花林有78处'),
}


# 保留原始目录，补入有正式程序完整回执的同一机构投稿，按发布日排序。
VERIFIED_POSTS = dict(sorted({**POSTS,
    'BV1ZhUPz7EzE': ('2026-12-15', 14.303, '湖北武汉警方5点半上岗除雪，与城管、环卫工人共同铲雪撒盐。天还没亮主要道路已通畅'),
    'BV1MGUKzuEBQ': ('2026-12-15', 18.018, '武汉大雪纷飞，广西小伙在雪地搭帐篷引市民围观羡慕 ，市民当场邀约组局烤肉'),
    'BV1anUAzKE6g': ('2026-12-15', 27.84, '武汉站雪中为旅客铺出麻袋路，交警雪中小跑帮乘客抱小孩进车站 ：刚刚一会抱了6个小孩'),
    'BV1cpUPz9EdL': ('2026-12-15', 6.013, '武汉市幼儿园小学初中紧急停课 ：因雨雪较大，停课一天'),
    'BV1zykDzYEFC': ('2026-12-07', 24.984, '武汉一餐厅倒饮料意外走红，每天上百桌顾客拍武汉落地签，餐厅员工回应倒饮料意外走红'),
    'BV1nWAMzSEhP': ('2026-03-22', 16.276, '天津选手在汉马吃饱了:  吃了热干面、小龙虾、樱花糕、牛排'),
    'BV1FhwLzNEyF': ('2026-03-16', 15.51, '用胡萝卜啃出黄鹤楼女孩回应赛道竞争小：要美术功底，还要有耐心'),
    'BV1D1jizLENZ': ('2025-05-28', 125.341, '九月武汉见！武汉十所高校为高考生送上祝福'),
    'BV1gHFheFEE5': ('2025-01-29', 166.622, '春晚武汉分会场开场表演的气势是如何展现的？是凌晨4点的排练、是导演一句句的“再来一条”···来和九派新闻记者一起探班春晚彩排现场！'),
    'BV1rCcEeJEXQ': ('2025-01-10', 176.842, '武汉市人大代表、汉阳区区长郭笑撰： 把钱找好，把人找到，继续发力科技创新'),
}.items(),key=lambda p:p[1][0],reverse=True))


def is_news_page(url):
    page = _parts(url)
    return bool(page and page.hostname in ('jiupainews.com', 'www.jiupainews.com')
                and page.path.rstrip('/') in ('', '/app/news/detail'))


def lookup(url):
    address = _parts(url)
    if not address or address.hostname not in ("www.app.dawuhanapp.com", "www.dawuhanapp.com", "dawuhanapp.com"):
        return None
    if address.query or address.fragment:
        return None
    article = re.fullmatch(r"/(?:shipin/)?p/([1-9][0-9]{1,12})\.html", address.path)
    return BY_ARTICLE.get(article[1]) if article else None


def _words(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value or "").casefold() if c.isalnum())


def _check_article(ref, markup):
    selected = article_player(ref.article_url, markup)
    article = get_element_html_by_class("video-main", markup) or ""
    date = clean_html(get_element_by_class("date", article)) or ""
    description = clean_html(get_element_by_class("description", article)) or ""
    credit = re.fullmatch(r"(.+?)[（(]\s*(?:视频)?来源\s*[：:]\s*九派新闻\s+发布\s*[：:]\s*([^()（）\s]+)\s*[)）]", description, re.S)
    if (not selected or _words(selected[0]) != _words(ref.title)
            or not re.fullmatch(re.escape(ref.date) + r"\s+\d{2}:\d{2}(?::\d{2})?", date)
            or not credit or credit[2] != ref.editor or _words(credit[1]) != _words(ref.wording)):
        _fail("publication_unconfirmed", "署名报道的题名、摘要、日期或编辑信息与已核对的作品不符。")
    frame = selected[1]
    thumbnail = parse_qs(_parts(frame).query).get("thumb", [])
    image = _parts(thumbnail[0]) if len(thumbnail) == 1 else None
    if (player_id(frame) != ref.vid or not image or image.hostname != "img.app.dawuhanapp.com"
            or image.path != ref.article_cover or image.query or image.fragment):
        _fail("work_mismatch", "署名报道所列的播放器或节目海报已变化，无法确认同一作品。")


def prepare_edition(original_url, network_route, ctx):
    ref = lookup(original_url)
    if not ref:
        _fail("publication_unconfirmed", "该链接尚无已核对的九派新闻机构发行版。")
    if network_route not in ("system", "direct"):
        _fail("publication_unavailable", "网络连接方式无效，请重新选择。")
    ctx.check_cancel()
    ctx.progress(0, "正在核对九派新闻署名报道和公开发行信息")
    try:
        body, digest = read_public_text(ref.article_url, network_route, ctx, limit=1024 * 1024)
    except AppError as exc:
        if getattr(exc, "code", None) != "publication_unavailable":
            raise
        status = re.search(r"HTTP \d{3}", exc.message)
        suffix = f"（{status[0]}）" if status else ""
        _fail("publication_unavailable", f"暂时无法读取九派新闻的署名报道{suffix}。", exc.detail)
    _check_article(ref, body)
    return dict(
        input_work_url=ref.article_url, input_share_url=original_url, published_url=video_page(ref.bvid),
        public_route="jiupai_publisher_edition", source_video_id=ref.bvid, jiupai_article_id=ref.article_id,
        publisher=PUBLISHER, publisher_account=ACCOUNT, publisher_article_title=ref.title, publisher_date=ref.date,
        publisher_article_sha256=digest, publisher_original_player_id=ref.vid, publisher_seconds=ref.seconds,
        publisher_scope="九派新闻机构账号的同一节目发行版",
    )


def prepare_post(original, post):
    bvid = bili_id(post) if isinstance(post, str) else None
    if not is_news_page(original) or not bvid or "_p" in bvid:
        _fail("publication_unconfirmed", "请从九派新闻往期报道中选片，或粘贴该机构在哔哩哔哩发布的单条视频网址。")
    return dict(input_share_url=original, published_url=video_page(bvid), source_video_id=bvid,
                public_route="jiupai_selected_post", publisher=PUBLISHER, publisher_account=ACCOUNT,
                publisher_scope="手动选择的九派新闻机构投稿，未核对与原文的对应关系")


def _public_post(ydl, edition, bvid):
    info = ydl.extract_info(edition["published_url"], download=False, process=False)
    if (not isinstance(info, dict) or info.get("extractor_key") != "BiliBili"
            or info.get("id") != bvid or bili_id(info.get("webpage_url")) != bvid
            or info.get("_type", "video") != "video" or info.get("entries") is not None
            or info.get("playlist_count") not in (None, 1) or info.get("is_live")
            or info.get("live_status") not in (None, "not_live", "was_live")
            or info.get("availability") not in (None, "public")):
        _fail("work_mismatch", "机构投稿未返回该作品的公开单集点播。")
    if str(info.get("uploader_id")) != ACCOUNT or info.get("uploader") != PUBLISHER:
        _fail("publication_unconfirmed", "投稿的发行账号与九派新闻机构账号不符。")
    timestamp = info.get("timestamp")
    if type(timestamp) is not int or not 0 < timestamp < 253402214400:
        _fail("publication_unconfirmed", "机构投稿缺少可核对的发布日期。")
    return info, datetime.fromtimestamp(timestamp, SHANGHAI).date().isoformat()


def extract_post(ydl, edition, inspect_only):
    checked = prepare_post(edition.get("input_share_url"), edition.get("published_url"))
    if any(edition.get(k) != v for k, v in checked.items()):
        _fail("publication_unconfirmed", "所选九派新闻投稿地址已变化，请重新选片。")
    bvid = checked["source_video_id"]
    info, date = _public_post(ydl, edition, bvid)
    if edition.get("selected_owner"):
        from public_post_search import check_selected
        check_selected(edition,info)
    seconds = info.get("duration")
    title = info.get("title")
    if (type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0
            or not isinstance(title, str) or not _words(title)):
        _fail("unconfirmed_video", "九派新闻投稿缺少有效的标题或片长，无法确认所选报道。")
    if bvid in VERIFIED_POSTS:
        day, duration, headline = VERIFIED_POSTS[bvid]
        if date != day or abs(seconds-duration) > 2 or _words(headline) != _words(title):
            _fail("work_mismatch", "所选报道的标题、日期或片长已变化，请重新核对。")
    edition.update(publisher_date=date, publisher_seconds=seconds, publisher_post_title=title)
    info.update(_local_duration_validation="strict_bidirectional", _local_expected_duration=seconds,
                _local_duration_tolerance_seconds=2)
    return ydl.process_ie_result(info, download=not inspect_only)


def extract_edition(ydl, edition, inspect_only):
    ref = lookup(edition.get("input_work_url"))
    if (not ref or ref.bvid != edition.get("source_video_id") or edition.get("jiupai_article_id") != ref.article_id
            or edition.get("published_url") != video_page(ref.bvid)):
        _fail("publication_unconfirmed", "署名报道与所选发行地址不匹配。")
    info, date = _public_post(ydl, edition, ref.bvid)
    cover = _parts(info.get("thumbnail"))
    if (_words(info.get("title")) != _words(ref.post_title)
            or date != ref.date
            or not cover or not re.fullmatch(r"i\d+\.hdslb\.com", cover.hostname)
            or cover.path != "/bfs/archive/" + ref.post_cover or cover.query or cover.fragment):
        _fail("work_mismatch", "机构投稿的标题、发布日期或节目海报已变化，无法确认同一作品。")
    seconds = info.get("duration")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or abs(ref.seconds - seconds) > 2:
        _fail("work_mismatch", "机构投稿的片长与核对记录不符，无法确认节目的完整性。")
    edition.update(publisher_seconds=seconds, publisher_post_title=info["title"])
    info.update(_local_duration_validation="strict_bidirectional", _local_expected_duration=seconds,
                _local_duration_tolerance_seconds=2)
    return ydl.process_ie_result(info, download=not inspect_only)
