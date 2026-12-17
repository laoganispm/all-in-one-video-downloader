"""优酷国际站自己标注的公开预告片，使用播放器实际取得的普通 HLS 点播清单。"""
import math
import re
from urllib.parse import parse_qs, unquote, urlsplit

from yt_dlp.extractor.common import InfoExtractor

from common import AppError
from browser_observation import observe_with_edge


PLAYER_HOST = "www.youku.tv"
MEDIA_HOST = "valipl.cp31.ott.cibntv.net"
WORK_PATH = re.compile(r"/v/v_show/id_(X[A-Za-z0-9]+={0,2})\.html")
MESSAGES = {
    "missing_edge": "读取优酷国际站公开预告需要 Microsoft Edge。请安装后再试。",
    "not_trailer": "这条作品未被优酷国际站标为预告片。请打开官网标有“Trailer（预告）”的单条作品。",
    "restricted": "优酷国际站未向本次公开会话提供这条作品。",
    "protected_media": "播放器报告这条媒体受到保护，未取得普通公开视频。",
    "rate_limited": "优酷国际站限制了本次请求，请稍后再试。",
    "work_mismatch": "页面、播放器和预告片编号未能对应。请重新复制官网的单条预告链接。",
    "no_media": "官网未返回可核实的完整预告片。请确认该作品目前能在国际站公开播放。",
    "connection_error": "连接优酷国际站播放器失败，请检查网络后重试。",
}


def reject(code):
    error = AppError(MESSAGES[code])
    error.code = code
    raise error


def work_url(url):
    parsed = urlsplit(url)
    match = WORK_PATH.fullmatch(unquote(parsed.path))
    if parsed.scheme != "https" or parsed.netloc != PLAYER_HOST or not match:
        reject("work_mismatch")
    series = parse_qs(parsed.query, keep_blank_values=True).get("s")
    if series is not None and (len(series) != 1 or not re.fullmatch("[a-f0-9]{20}", series[0])):
        reject("work_mismatch")
    clean = f"https://{PLAYER_HOST}/v/v_show/id_{match[1]}.html"
    return match[1], clean + ("?s=" + series[0] if series else "")


def media_for_work(address, identifier, extension):
    parsed = urlsplit(address)
    ids = parse_qs(parsed.query, keep_blank_values=True).get("vid", [])
    return (parsed.scheme == "https" and parsed.netloc == MEDIA_HOST and not parsed.fragment
            and parsed.path.lower().endswith(extension) and len(ids) == 1
            and ids[0].rstrip("=") == identifier.rstrip("="))


def clear_playlist(candidate, identifier, duration):
    address = candidate.get("url", "")
    text = candidate.get("playlist", "")
    if not media_for_work(address, identifier, ".m3u8") or not isinstance(text, str) or len(text) > 512000:
        reject("work_mismatch")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U" or lines[-1] != "#EXT-X-ENDLIST":
        reject("no_media")
    if any(line.startswith(("#EXT-X-KEY", "#EXT-X-SESSION-KEY")) for line in lines):
        reject("protected_media")
    seconds = 0.0
    count = 0
    pending = False
    for line in lines[1:-1]:
        if line.startswith("#EXTINF:"):
            value = re.fullmatch(r"#EXTINF:(\d+(?:\.\d+)?),[^,\r\n]*", line)
            if pending or not value or not 0 < float(value[1]) <= 120:
                reject("no_media")
            seconds += float(value[1])
            pending = True
        elif line.startswith("#"):
            if not re.fullmatch(r"#EXT-X-(?:(?:VERSION|TARGETDURATION|MEDIA-SEQUENCE):\d+|PRIVINF:FILESIZE=\d+)", line):
                reject("no_media")
        else:
            if not pending or not media_for_work(line, identifier, ".ts"):
                reject("work_mismatch")
            count += 1
            pending = False
    if not count or pending or abs(seconds - duration) > 1:
        reject("no_media")
    return address, text


def observe(url, ctx, direct):
    ctx.progress(0, "正在核对优酷国际站的作品编号、公开状态和预告片时长")
    result = observe_with_edge("youku_trailer.cjs", url, ctx, direct)
    if result.get("error"):
        code = result["error"]
        reject(code if code in MESSAGES else "connection_error")
    return result


def trailer_info(url, result):
    identifier, page = work_url(url)
    if result.get("kind") != "预告片":
        reject("not_trailer")
    if result.get("id") != identifier or not result.get("title") or not result.get("show"):
        reject("work_mismatch")
    requested_series = parse_qs(urlsplit(page).query).get("s")
    if requested_series and requested_series != [result.get("series")]:
        reject("work_mismatch")
    duration, actual = result.get("expected"), result.get("duration")
    if not all(type(x) in (int, float) and math.isfinite(x) and 0 < x <= 1800 for x in (duration, actual)) or abs(duration-actual) > 1:
        reject("no_media")
    if not all(type(result.get(k)) is int and result[k] > 0 for k in ("height", "width")):
        reject("no_media")
    candidates = result.get("candidates") or []
    if len(candidates) != 1:
        reject("work_mismatch")
    address, playlist = clear_playlist(candidates[0], identifier, duration)
    return {
        "id": identifier, "title": f"{result['show']} · {result['title']}", "duration": duration, "webpage_url": page,
        "_local_duration_validation": "strict_bidirectional", "_local_expected_duration": duration,
        "_local_duration_tolerance_seconds": 1,
        "formats": [{"format_id": "public-trailer", "url": address, "hls_media_playlist_data": playlist,
                     "protocol": "m3u8_native", "ext": "mp4", "width": result["width"], "height": result["height"]}],
        "http_headers": {"Referer": page},
    }


class YoukuInternationalTrailerIE(InfoExtractor):
    IE_NAME = "优酷国际站官方预告"
    _VALID_URL = r"https://www\.youku\.tv/v/v_show/id_(?P<id>X[A-Za-z0-9]+(?:=|%3[Dd]){0,2})\.html(?:[?#]|$)"

    def __init__(self, ydl, ctx):
        super().__init__(ydl)
        self.ctx = ctx

    def _real_extract(self, url):
        _, page = work_url(url)
        return trailer_info(page, observe(page, self.ctx, self._downloader.params.get("proxy") == ""))
