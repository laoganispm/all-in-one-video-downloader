"""独立的本地语音推理进程，不创建界面或网络服务。"""
from __future__ import annotations
import os,sys,json,time,queue,threading,subprocess,tempfile,ctypes,math,wave
from pathlib import Path
from common import AppError,TaskContext,ROOT
def _pin_processor():
    if os.name=='nt':
        from ctypes import wintypes as wt
        k=ctypes.WinDLL('kernel32',use_last_error=True)
        k.GetCurrentProcess.restype=wt.HANDLE
        k.GetProcessAffinityMask.argtypes=[wt.HANDLE,ctypes.POINTER(ctypes.c_size_t),ctypes.POINTER(ctypes.c_size_t)]
        k.SetProcessAffinityMask.argtypes=[wt.HANDLE,ctypes.c_size_t]
        process=ctypes.c_size_t();system=ctypes.c_size_t()
        if not k.GetProcessAffinityMask(k.GetCurrentProcess(),ctypes.byref(process),ctypes.byref(system)) or not process.value:
            raise AppError('无法读取本地语音进程可用的处理器',str(ctypes.get_last_error()))
        mask=process.value&-process.value
        if not k.SetProcessAffinityMask(k.GetCurrentProcess(),mask):
            raise AppError('无法建立稳定的本地语音推理环境',str(ctypes.get_last_error()))
        return mask.bit_length()-1
    if hasattr(os,'sched_getaffinity'):
        cpu=min(os.sched_getaffinity(0));os.sched_setaffinity(0,{cpu});return cpu
    raise AppError('当前系统不支持稳定语音推理所需的处理器控制')
def _watch_owner(pid):
    if pid!=os.getppid():raise AppError('本地语音进程的所属程序不匹配')
    if os.name=='nt':
        from ctypes import wintypes as wt
        k=ctypes.WinDLL('kernel32',use_last_error=True)
        k.OpenProcess.argtypes=[wt.DWORD,wt.BOOL,wt.DWORD];k.OpenProcess.restype=wt.HANDLE
        k.WaitForSingleObject.argtypes=[wt.HANDLE,wt.DWORD]
        handle=k.OpenProcess(0x00100000,False,pid)
        if not handle:raise AppError('无法关联本次语音任务的所属程序')
        def watch():
            if k.WaitForSingleObject(handle,0xffffffff)==0:os._exit(3)
        threading.Thread(target=watch,daemon=True).start()
def _emit(data):
    text=json.dumps(data,ensure_ascii=False)+'\n'
    if sys.stdout is not None:
        if getattr(sys.stdout,'buffer',None) is not None:
            sys.stdout.buffer.write(text.encode('utf8'));sys.stdout.buffer.flush()
        else:
            sys.stdout.write(text);sys.stdout.flush()
        return
    # Windows 无控制台产物仍通过 CreateProcess 提供的管道发送进度。
    from ctypes import wintypes as wt
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.GetStdHandle.argtypes=[wt.DWORD];k.GetStdHandle.restype=wt.HANDLE
    k.WriteFile.argtypes=[wt.HANDLE,wt.LPCVOID,wt.DWORD,ctypes.POINTER(wt.DWORD),wt.LPVOID]
    handle=k.GetStdHandle(wt.DWORD(-11).value);data=text.encode('utf8');written=wt.DWORD()
    if not handle or not k.WriteFile(handle,data,len(data),ctypes.byref(written),None) or written.value!=len(data):
        raise AppError('本地语音进度管道不可用')
def _infer(request):
    processor=_pin_processor();_watch_owner(int(request['owner']))
    from transcribe import validate_model,_local_path
    model_path=validate_model(request['model_path'])
    audio=_local_path(request['audio'],'临时语音文件');language=request['language']
    duration=float(request['duration'])
    if language not in('zh','en','auto')or not math.isfinite(duration)or duration<0:
        raise AppError('本地语音任务参数无效')
    try:
        import numpy as np
        import ctranslate2
        from faster_whisper import WhisperModel
    except(ImportError,OSError)as exc:raise AppError('本地转录组件未安装或加载失败，请使用完整便携包',str(exc))from exc
    ctranslate2.set_random_seed(0)
    with wave.open(str(audio),'rb')as wav:
        if(wav.getnchannels(),wav.getsampwidth(),wav.getframerate())!=(1,2,16000):raise AppError('本地语音预处理格式不正确')
        waveform=np.frombuffer(wav.readframes(wav.getnframes()),dtype='<i2').astype(np.float32)/32768.0
    _emit(dict(type='progress',percent=5,message='正在加载本地语音模型（无需联网）'))
    model=WhisperModel(str(model_path),device='cpu',compute_type='int8',cpu_threads=1,num_workers=1,local_files_only=True)
    segments,info=model.transcribe(waveform,language=None if language=='auto'else language,task='transcribe',beam_size=5,temperature=0.0,vad_filter=True,condition_on_previous_text=False,word_timestamps=False)
    rows=[]
    for segment in segments:
        text=segment.text.strip()
        if text:rows.append(dict(start=float(segment.start),end=float(segment.end),text=text))
        _emit(dict(type='progress',percent=min(95,5+90*segment.end/max(duration,segment.end,.1)),message=f'正在本地转录，已处理 {segment.end:.1f} 秒'))
    if not rows:raise AppError('未识别到可用语音，请检查音轨、音量或尝试其他本地模型')
    return dict(segments=rows,language=info.language,confidence=float(info.language_probability),compute_type=model.model.compute_type,processor=processor,pid=os.getpid())
def main(args=None):
    args=sys.argv[1:]if args is None else args
    if len(args)!=1:return 2
    file=Path(args[0]).resolve();response=file.parent/'response.json'
    try:
        request=json.loads(file.read_text('utf8'))
        if Path(request['audio']).resolve()!=file.parent/'audio.wav':raise AppError('临时语音文件不在本次任务目录')
        from engine import network_scope
        with network_scope(True)as audit:data=_infer(request)
        data['network_audit']=dict(python_connections=audit['events'],offline_enforced=True)
        response.write_text(json.dumps(dict(ok=True,data=data),ensure_ascii=False,allow_nan=False),'utf8')
        return 0
    except BaseException as exc:
        message=exc.message if isinstance(exc,AppError)else'本地语音推理失败，请检查音频、模型文件和可用内存'
        detail=exc.detail if isinstance(exc,AppError)else repr(exc)
        try:response.write_text(json.dumps(dict(ok=False,message=message,detail=detail),ensure_ascii=False),'utf8')
        except OSError:pass
        return 1
def run_inference(audio,model_path,language,duration,ctx:TaskContext):
    ctx.check_cancel();directory=Path(audio).parent;request=directory/'request.json';response=directory/'response.json'
    request.write_text(json.dumps(dict(audio=str(audio),model_path=str(model_path),language=language,duration=duration,owner=os.getpid()),ensure_ascii=False),'utf8')
    env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8',PYTHONHASHSEED='0',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
    if getattr(sys,'frozen',False):command=[sys.executable,'--speech-worker',str(request)]
    else:
        program=getattr(sys,'_base_executable',None)or sys.executable
        if os.name=='nt':env['__PYVENV_LAUNCHER__']=sys.executable
        command=[program,'-X','utf8','-u',str(ROOT/'speech_worker.py'),str(request)]
    flags=subprocess.CREATE_NO_WINDOW if os.name=='nt'else 0
    with tempfile.TemporaryFile()as errors:
        try:p=subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=errors,creationflags=flags)
        except OSError as exc:raise AppError('无法启动本地语音推理进程',str(exc))from exc
        ctx.diagnostics.append('本地语音推理子进程 PID='+str(p.pid))
        messages=queue.Queue()
        def reader():
            try:
                for line in p.stdout:messages.put(line)
            finally:messages.put(None)
        thread=threading.Thread(target=reader,daemon=True);thread.start();ended=False
        try:
            while not ended or p.poll()is None:
                ctx.check_cancel()
                try:line=messages.get(timeout=.05)
                except queue.Empty:continue
                if line is None:ended=True;continue
                try:event=json.loads(line.decode('utf8'))
                except(ValueError,UnicodeError):
                    ctx.diagnostics.append(line.decode('utf8',errors='replace')[-1200:]);continue
                if event.get('type')=='progress':ctx.progress(min(95,max(5,float(event['percent']))),str(event['message']))
            ctx.check_cancel()
            if response.is_file():payload=json.loads(response.read_text('utf8'))
            else:payload=dict(ok=False,message='本地语音进程未正常结束，请检查模型和可用内存',detail='')
            if p.returncode or not payload.get('ok'):
                errors.seek(0,2);errors.seek(max(0,errors.tell()-12000));diagnostic=errors.read().decode('utf8',errors='replace')
                raise AppError(payload.get('message','本地语音推理失败'),payload.get('detail','')+'\n'+diagnostic)
            data=payload['data']
            if not isinstance(data.get('segments'),list)or not data['segments']:raise AppError('本地语音进程未返回有效的文字稿')
            return data
        finally:
            if p.poll()is None:
                p.terminate()
                try:p.wait(3)
                except subprocess.TimeoutExpired:p.kill();p.wait()
                ctx.diagnostics.append('已停止本次语音推理子进程')
            thread.join(2)
            if p.stdout:p.stdout.close()
if __name__=='__main__':raise SystemExit(main())
