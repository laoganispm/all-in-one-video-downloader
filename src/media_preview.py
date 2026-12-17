"""后台读取本地媒体信息，复用处理引擎生成主体画面单帧预览。"""
import tempfile,threading
from pathlib import Path
from PySide6.QtCore import QThread,Signal
from PySide6.QtGui import QImage
from common import TaskContext,probe,duration_of,ffmpeg_args,AppError,Cancelled

class PreviewWorker(QThread):
    ready=Signal(object)
    failed=Signal(str)
    def __init__(self,path,params=None,parent=None):
        super().__init__(parent);self.path=path;self.params=params;self.cancel=threading.Event()
    def run(self):
        try:
            with tempfile.TemporaryDirectory(prefix='xuanji-preview-') as directory:
                ctx=TaskContext(directory,cancel_event=self.cancel);info=probe(self.path,ctx)
                video=next((s for s in info.get('streams',[]) if s.get('codec_type')=='video'),{})
                result={'path':self.path,'duration':duration_of(info),'width':video.get('width',0),'height':video.get('height',0),
                        'audio_tracks':sum(s.get('codec_type')=='audio' for s in info.get('streams',[]))}
                if self.params is not None:
                    if not video:raise AppError('所选文件没有视频画面，无法预览')
                    from media import run_media
                    start=float(self.params.get('trim_start',0));duration=result['duration']
                    if start>=duration:raise AppError('去除片头不能达到或超过视频总时长')
                    params=dict(self.params,files=[self.path],intro='',outro='',remove_silence=False,mute=True,speed=1,
                                trim_end=max(0,duration-start-min(.5,duration-start)))
                    processed=run_media('edit',params,ctx)['outputs'][0]
                    png=Path(directory)/'preview.png'
                    ctx.run(ffmpeg_args(['-i',processed,'-frames:v','1','-vf','scale=640:360:force_original_aspect_ratio=decrease',str(png)]),timeout=40)
                    ctx.check_cancel();result['image']=QImage(str(png)).copy();result['preview_params']=self.params
                    if result['image'].isNull():raise AppError('无法读取预览画面')
                self.ready.emit(result)
        except Cancelled:pass
        except AppError as exc:self.failed.emit(exc.message)
        except Exception:self.failed.emit('无法读取预览，请检查文件格式和媒体组件')
