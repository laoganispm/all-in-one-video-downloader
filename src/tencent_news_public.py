"""腾讯新闻公开单条视频，核对新闻作品与主播放器后沿用现有腾讯视频下载器。"""
import math
import re

from yt_dlp.extractor.common import InfoExtractor

from browser_observation import observe_with_edge
from common import AppError, TaskContext
from media_choices import NEWS_CHANNEL, choice_result, news_video


ERRORS = {
    "missing_edge": "读取腾讯新闻的视频播放页需要 Microsoft Edge。请安装后重试。",
    "no_media": "这条腾讯新闻没有开始公开播放。请检查网页上的主视频能否播放。",
    "work_mismatch": "新闻编号与主视频未能对应。请从目标视频重新复制单条分享链接。",
    "protected_media": "当前视频采用受保护的播放格式。",
    "access_denied": "腾讯新闻未开放这条视频的匿名访问。",
    "rate_limited": "腾讯新闻暂时限制了请求次数，请稍后重试。",
    "connection_error": "连接腾讯新闻播放器失败，请检查网络后重试。",
}


def reject(code):
    code = code if code in ERRORS else "connection_error"
    error = AppError(ERRORS[code])
    error.code = code
    raise error


def video_metadata(article, record):
    if record.get("error"):
        reject(record["error"])
    if (record.get("article") != article or not re.fullmatch(r"[A-Za-z0-9]{11}", str(record.get("video", "")))
            or not all(isinstance(record.get(k), str) and record[k].strip() for k in ("title", "publisher"))):
        reject("work_mismatch")
    duration = record.get("duration")
    if (type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0
            or type(record.get("height")) is not int or record["height"] < 1):
        reject("no_media")
    return record


class TencentNewsPublicIE(InfoExtractor):
    IE_NAME = "腾讯新闻公开视频"
    _VALID_URL = r"https://(?:news\.qq\.com/rain/a/|view\.inews\.qq\.com/a/)(?P<id>\d{8}V[A-Z0-9]{7})/?(?:[?#]|$)"

    def __init__(self, ydl, ctx=None):
        super().__init__(ydl)
        self.ctx = ctx if ctx is not None else TaskContext(".")

    def _real_extract(self, url):
        article = self._match_id(url)
        source = "https://news.qq.com/rain/a/" + article
        self.ctx.progress(0, "正在核对腾讯新闻的发布者、主视频和公开播放时长")
        record = video_metadata(article, observe_with_edge(
            "tencent_news_public.cjs", source, self.ctx, self._downloader.params.get("proxy") == ""))
        video = record["video"]
        # 标准腾讯作品页只接收当前实际播放的编号。标题、发布者和时长以新闻原文为准。
        resolver = self._downloader.get_info_extractor("VQQVideo")
        info = resolver.extract(f"https://v.qq.com/x/page/{video}.html")
        if not info or info.get("id") != video:
            reject("work_mismatch")
        formats = [f for f in info.get("formats") or [] if not f.get("has_drm")
                   and isinstance(f.get("height"), (int, float)) and 0 < f["height"] <= record["height"]]
        if not formats:
            reject("no_media")
        info.update(formats=formats, title=record["title"].strip(), uploader=record["publisher"].strip(),
                    webpage_url=source, duration=record["duration"], _local_source_video_id=video,
                    _local_public_route="tencent_news_video", _local_expected_duration=record["duration"],
                    _local_duration_validation="strict_bidirectional", _local_duration_tolerance_seconds=1)
        return info


class TencentNewsChannelIE(TencentNewsPublicIE):
    IE_NAME = "腾讯新闻认证作者的视频栏目"
    _VALID_URL = NEWS_CHANNEL

    def _real_extract(self, url):
        author_id = self._match_id(url)
        if not self.get_param("xj_select"):
            raise AppError("请单独粘贴腾讯新闻作者主页，点击“选择节目”，再勾选要下载的视频。")
        address = "https://news.qq.com/omn/author/" + author_id
        author,choices=channel_items(address,self.ctx,self._downloader.params.get("proxy")=="")
        self._downloader.params["playlistend"] = len(choices)
        return self.playlist_result([choice_result(self,u,t) for u,t in choices.items()],author_id,author+"的视频")


def channel_items(address,ctx,direct):
    ctx.progress(0,"正在读取认证作者主页中公开显示的视频")
    data = observe_with_edge("tencent_news_public.cjs",address,ctx,direct)
    if data.get("error"):
        reject(data["error"])
    from jiupai_editions import PUBLIC_CHANNEL, PUBLISHER, CERTIFICATION
    if address == PUBLIC_CHANNEL:
        certification = re.sub(r'^认证[：:]\s*', '', str(data.get("certification") or ""))
        if data.get("author") != PUBLISHER or certification != CERTIFICATION:
            reject("work_mismatch")
    items = data.get("items")
    if (data.get("channel")!=address or not data.get("author") or not data.get("certification")
            or not isinstance(items,list) or not 1<=len(items)<=100):
        reject("work_mismatch")
    choices = {}
    for item in items:
        if (not isinstance(item,dict) or not item.get("id") or news_video(item.get("url"))!=item["id"]
                or not isinstance(item.get("title"),str) or not item["title"].strip() or item["url"] in choices):
            reject("work_mismatch")
        choices[item["url"]] = item["title"].strip()
    return data["author"],choices
