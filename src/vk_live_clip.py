"""读取 VK Video Live 单条精彩片段在公开页面中声明的播放器。"""
from urllib.parse import urlsplit
import re

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, int_or_none, traverse_obj

HOST = "live.vkvideo.ru"
CLIP_ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
HEIGHTS = {"tiny": 144, "lowest": 240, "low": 360, "medium": 480,
           "high": 720, "full_hd": 1080, "quad_hd": 1440, "ultra_hd": 2160}


def verified_formats(clip, channel, clip_id):
    if not isinstance(clip, dict) or clip.get("id") != clip_id or traverse_obj(clip, ("blog", "blogUrl")) != channel:
        raise ExtractorError("页面里的片段与链接不一致，请重新复制单条精彩片段链接。", expected=True)
    if (clip.get("state") != "active" or clip.get("isHidden") is not False or clip.get("deletedAt")
            or clip.get("isPrivate") or clip.get("isPaid") or clip.get("subscribersOnly")):
        raise ExtractorError("来源网站目前没有公开提供这个精彩片段。", expected=True)
    players = clip.get("data")
    if not isinstance(players, list) or len(players) != 1 or not isinstance(players[0], dict):
        raise ExtractorError("来源网站没有提供可核对的片段播放器。", expected=True)
    player = players[0]
    duration = int_or_none(clip.get("duration"))
    video_id = clip.get("videoId")
    if (not duration or duration < 0 or duration != int_or_none(player.get("duration"))
            or not video_id or str(video_id) != str(player.get("vid"))):
        raise ExtractorError("播放器的作品编号或时长与当前片段不符。", expected=True)
    if clip.get("drm") or player.get("drm") or player.get("has_drm"):
        raise ExtractorError("这个片段的播放资料标有内容保护。", expected=True)
    formats = {}
    for stream in player.get("playerUrls") or []:
        if not isinstance(stream, dict):
            continue
        quality, media_url = stream.get("type"), stream.get("url")
        if quality not in HEIGHTS or not isinstance(media_url, str) or not media_url or stream.get("drm"):
            continue
        try:
            endpoint = urlsplit(media_url)
            allowed = (endpoint.scheme == "https" and endpoint.port in (None, 443)
                       and not endpoint.username and not endpoint.password
                       and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.okcdn\.ru", endpoint.hostname or ""))
        except ValueError:
            continue
        if allowed:
            formats[quality] = {"format_id": quality, "height": HEIGHTS[quality], "ext": "mp4", "url": media_url}
    if not formats:
        raise ExtractorError("这个片段没有提供可识别的普通视频文件。", expected=True)
    return list(formats.values())


class LocalVKLiveClipIE(InfoExtractor):
    IE_NAME = "VK Video Live 精彩片段"
    _VALID_URL = rf"https?://live\.vkvideo\.ru/(?:app/embed/)?(?P<channel>[a-zA-Z0-9_-]+)/clip/(?P<id>{CLIP_ID})/?(?:[?#].*)?$"

    def _real_extract(self, url):
        channel, clip_id = self._match_valid_url(url).group("channel", "id")
        canonical = f"https://{HOST}/{channel}/clip/{clip_id}"
        webpage = self._download_webpage(canonical, clip_id)
        if (self._og_search_url(webpage, default=None) != canonical
                or self._html_search_meta("ya:ovs:allow_embed", webpage, default="").lower() != "true"):
            raise ExtractorError("此页没有提供该精彩片段的公开播放器，请确认链接仍可播放。", expected=True)
        state = self._search_json(r"""<script\b[^>]*\bid=['"]initial-state['"][^>]*>""", webpage,
                                  "片段播放资料", clip_id, default={})
        clip = traverse_obj(state, ("videoClips", "currentVideoClip", "data", {dict}))
        formats = verified_formats(clip, channel, clip_id)
        title = clip.get("title") or self._og_search_title(webpage, default=None)
        return {"id": clip_id, "title": title or "VK 精彩片段", "duration": int_or_none(clip["duration"]),
                "uploader": traverse_obj(clip, ("blog", "owner", "name")), "uploader_id": channel,
                "age_limit": 18 if self._html_search_meta("ya:ovs:adult", webpage, default="").lower() == "true" else None,
                "webpage_url": canonical, "formats": formats}
