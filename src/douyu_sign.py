def run_probe(input_file,output_file):
    """在无网络、无持久会话的 Chromium 页面内执行公开播放器签名脚本。"""
    import json, sys
    from pathlib import Path
    from PySide6.QtCore import QTimer, QUrl, Qt
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEngineUrlRequestInterceptor, QWebEngineSettings
    from shiboken6 import delete
    
    request=Path(input_file)
    if request.stat().st_size>300*1024:raise ValueError('输入超过限制')
    payload=json.loads(request.read_text('utf-8'))
    if not isinstance(payload.get('script'),str) or len(payload['script'].encode('utf-8'))>256*1024 or len(payload.get('args',[]))!=3:raise ValueError('输入格式无效')
    output=Path(output_file);done=[False];blocked=[]
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app=QApplication(sys.argv[:1]);profile=QWebEngineProfile()
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.downloadRequested.connect(lambda d:d.cancel())
    class Block(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self,info):
            if info.requestUrl().scheme() not in ('about','data'):
                blocked.append(info.requestUrl().scheme());info.block(True)
    class Page(QWebEnginePage):
        def javaScriptConsoleMessage(self,*args):pass
        def createWindow(self,*args):return None
        def acceptNavigationRequest(self,url,nav_type,is_main):
            return url.toString() in ('about:blank','data:text/html;charset=UTF-8,%3Chtml%3E%3C/html%3E') or url.scheme()=='data'
    block=Block();profile.setUrlRequestInterceptor(block);page=Page(profile)
    page.permissionRequested.connect(lambda p:p.deny())
    for setting in (QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows):
        page.settings().setAttribute(setting,False)
    def finish(value):
        if done[0]:return
        done[0]=True
        try:
            if not isinstance(value,str) or len(value)>8192:raise ValueError('输出过大')
            result=json.loads(value)
        except Exception:result={'ok':False,'error':'签名脚本未返回有效结果'}
        result['blocked_request_schemes']=blocked
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8');app.quit()
    def loaded(ok):
        if not ok:finish('{}');return
        script='(()=>{try{'+payload['script']+';return JSON.stringify({ok:true,value:String(ub98484234('+','.join(json.dumps(str(x)) for x in payload['args'])+'))});}catch(e){return JSON.stringify({ok:false,error:String(e)});}})()'
        page.runJavaScript(script,finish)
    page.loadFinished.connect(loaded)
    page.setHtml('''<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"><title>隔离计算</title>''',QUrl('about:blank'))
    QTimer.singleShot(12000,lambda:finish(json.dumps({'ok':False,'error':'签名超时'})))
    app.exec();delete(page);delete(profile)
    return 0

if __name__=="__main__":
    import sys
    raise SystemExit(run_probe(sys.argv[1],sys.argv[2]))
