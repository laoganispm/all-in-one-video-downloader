"""基于第一方公开播放器响应的兼容修复；不改变内容访问权限。"""
from yt_dlp.extractor.odnoklassniki import OdnoklassnikiIE


class LocalOKVideoIE(OdnoklassnikiIE):
    IE_NAME = '本地OK.ru公开视频'

    def _parse_json(self, json_string, video_id, *args, **kwargs):
        # 2026.08.19将flashvars.metadata再次json.loads；目前服务器已可直接返回对象。
        # 同时保留旧字符串响应，沿用上游全部可见性、媒体和外部嵌入检查。
        if isinstance(json_string, dict):
            return json_string
        return super()._parse_json(json_string, video_id, *args, **kwargs)


def register_international(ydl):
    ydl.add_info_extractor(LocalOKVideoIE(ydl))
