"""斗鱼公开录播：复用上游网页协议，以临时 Chromium 替代 PhantomJS。"""
import json, os, subprocess, sys, tempfile, time, uuid
from pathlib import Path
from urllib.parse import parse_qs
from yt_dlp.extractor.douyutv import DouyuShowIE
from common import AppError


def calculate_sign(script, args, ctx, timeout=20):
    from process_scope import ProcessScope
    if not isinstance(script,str) or len(script.encode('utf-8')) > 256*1024:
        raise AppError('斗鱼播放器脚本超出处理范围，未执行')
    if len(args)!=3:raise AppError('斗鱼播放器签名参数不完整')
    ctx.check_cancel()
    with tempfile.TemporaryDirectory(prefix='xuanji-douyu-sign-') as name:
        folder=Path(name);request=folder/'request.json';response=folder/'response.json'
        request.write_text(json.dumps({'script':script,'args':[str(x) for x in args]},ensure_ascii=False),'utf-8')
        if getattr(sys,'frozen',False):command=[sys.executable,'--douyu-sign']
        else:command=[sys.executable,'-X','utf8',str(Path(__file__).with_name('douyu_sign.py'))]
        env=os.environ.copy();env['QT_QPA_PLATFORM']='offscreen';env['LOCAL_MEDIA_DATA']=str(folder/'isolated-data')
        env['PYTHONIOENCODING']='utf-8';env.pop('QTWEBENGINE_DISABLE_SANDBOX',None)
        env['QTWEBENGINE_CHROMIUM_FLAGS']='--disable-background-networking --disable-sync --no-first-run'
        flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
        started=time.monotonic()
        with (folder/'helper.log').open('wb') as log:
            # Chromium 子进程退出是异步的；不让子进程继承临时日志句柄，避免取消时目录清理覆盖原始异常。
            proc=subprocess.Popen(command+[str(request),str(response)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,creationflags=flags)
            scope=ProcessScope(proc)
            try:
                while proc.poll() is None:
                    ctx.check_cancel()
                    if time.monotonic()-started>timeout:raise AppError('斗鱼播放器参数计算超时，请稍后重试')
                    time.sleep(.05)
                if not response.is_file() or response.stat().st_size>16384:
                    raise AppError('斗鱼播放器参数计算未返回有效结果')
                data=json.loads(response.read_text('utf-8'))
                if not data.get('ok'):
                    raise AppError('斗鱼播放器参数计算失败',str(data.get('error','未知脚本错误')))
                value=data.get('value')
                if not isinstance(value,str) or len(value)>4096:
                    raise AppError('斗鱼播放器返回的参数格式无效')
                values=parse_qs(value,strict_parsing=True)
                # 不允许网页脚本覆盖视频编号或注入额外下载参数。
                if set(values)!={'v','did','tt','sign'} or any(len(v)!=1 or len(v[0])>256 for v in values.values()):
                    raise AppError('斗鱼播放器参数发生变化，未继续请求媒体')
                ctx.diagnostics.append('斗鱼公开参数计算：临时无网络 Chromium 页面；未使用 PhantomJS 或账号；耗时 %.2f 秒'%(time.monotonic()-started))
                return {k:v[0] for k,v in values.items()}
            finally:
                scope.close()
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)


class LocalDouyuShowIE(DouyuShowIE):
    IE_NAME='本地斗鱼公开录播'
    def __init__(self,downloader=None,ctx=None):
        super().__init__(downloader);self._task_context=ctx
    def _calc_sign(self,sign_func,video_id,a):
        if self._task_context is None:raise AppError('斗鱼解析缺少任务上下文')
        script=self._get_cryptojs_md5(video_id)+';'+sign_func
        return calculate_sign(script,[a,uuid.uuid4().hex,round(time.time())],self._task_context)
    def _real_extract(self,url):
        info=super()._real_extract(url)
        # 上游按格式名硬编码的尺寸与真实文件不符；不将 normal=480p 当作来源声明。
        # 保留上游格式排序，未知分辨率不冒充符合用户设置的最高像素值。
        for fmt in info.get('formats') or []:
            fmt.pop('width',None);fmt.pop('height',None)
        return info
