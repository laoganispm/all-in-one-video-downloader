"""独立临时浏览器：只访问公开页面，不读取用户浏览器或已保存授权。"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import urlsplit
from common import AppError

def discover(url, ctx, timeout=40, use_system_proxy=True):
    if urlsplit(url).scheme not in ('http','https'):
        raise AppError('匿名页面解析只接受 HTTP 或 HTTPS 链接')
    with tempfile.TemporaryDirectory(prefix='xuanji-public-') as temporary:
        folder=Path(temporary);request=folder/'request.json';response=folder/'response.json'
        request.write_text(json.dumps({'url':url,'timeout':timeout,'use_system_proxy':use_system_proxy},ensure_ascii=False),'utf-8')
        command=([sys.executable,'--anonymous-probe'] if getattr(sys,'frozen',False)
                 else [sys.executable,'-X','utf8',str(Path(__file__))])
        env=os.environ.copy();env['QT_QPA_PLATFORM']='offscreen'
        env['LOCAL_MEDIA_DATA']=str(folder/'isolated-data')
        env['PYTHONIOENCODING']='utf-8'
        flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
        started=time.monotonic()
        with (folder/'runtime.log').open('wb') as log:
            proc=subprocess.Popen(command+[str(request),str(response)],stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,creationflags=flags)
            scope=None
            try:
                from process_scope import ProcessScope
                scope=ProcessScope(proc)
                while proc.poll() is None:
                    ctx.check_cancel()
                    if time.monotonic()-started>timeout+12:raise AppError('匿名页面加载超时，未取得可用媒体')
                    time.sleep(.1)
            finally:
                if scope:scope.close()
                if proc.poll() is None:
                    if os.name=='nt':subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],stdout=log,stderr=log,creationflags=flags)
                    else:proc.terminate()
                    proc.wait(timeout=10)
        if not response.is_file():raise AppError('匿名浏览器未返回页面结果')
        result=json.loads(response.read_text('utf-8'))
        evidence=os.environ.get('LOCAL_MEDIA_BROWSER_EVIDENCE')
        if evidence:
            import hashlib
            destination=Path(evidence);destination.mkdir(parents=True,exist_ok=True)
            (destination/(hashlib.sha256(url.encode()).hexdigest()[:16]+'.json')).write_text(
                json.dumps({k:v for k,v in result.items() if k!='cookies'},ensure_ascii=False,indent=2),'utf-8')
        ctx.diagnostics.append('匿名页面观察：'+json.dumps({k:result.get(k) for k in ('loaded','error','request_count','hosts')},ensure_ascii=False))
        for host in result.get('hosts',[]):sys.audit('video_downloader.request','https://'+host+'/')
        return result

def run_probe(input_file,output_file):
    from network_config import configure_network
    configure_network()
    from PySide6.QtCore import QTimer,QUrl,Qt
    from PySide6.QtWidgets import QApplication
    from PySide6.QtNetwork import QNetworkProxy,QNetworkProxyFactory
    from PySide6.QtWebEngineCore import QWebEngineProfile,QWebEnginePage,QWebEngineUrlRequestInterceptor,QWebEngineSettings,QWebEngineScript
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from shiboken6 import delete
    import re
    config=json.loads(Path(input_file).read_text('utf-8'));url=config['url']
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app=QApplication(sys.argv[:1])
    proxy=os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or os.environ.get('HTTP_PROXY')
    if not config.get('use_system_proxy',True):
        QNetworkProxyFactory.setUseSystemConfiguration(False)
        QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
    elif proxy:
        p=urlsplit(proxy if '://' in proxy else 'http://'+proxy)
        kind=QNetworkProxy.ProxyType.Socks5Proxy if p.scheme.startswith('socks') else QNetworkProxy.ProxyType.HttpProxy
        QNetworkProxy.setApplicationProxy(QNetworkProxy(kind,p.hostname or '',p.port or 8080,p.username or '',p.password or ''))
    else:QNetworkProxyFactory.setUseSystemConfiguration(True)
    profile=QWebEngineProfile()
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.downloadRequested.connect(lambda d:d.cancel())
    requests=[];hosts=set();media=[];cookies={};result={'url':url,'loaded':False};finished=[False]
    class Watch(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self,info):
            u=info.requestUrl()
            if u.scheme() not in ('http','https','blob','data','about'):
                info.block(True);return
            if u.scheme() not in ('http','https'):return
            hosts.add(u.host())
            if len(requests)<2000:requests.append((u.host(),u.path()))
            if re.search(r'\.(mp4|webm|m3u8|mpd)(?:$|[?/])',u.path(),re.I):
                entry={'url':u.toString(),'first_party':info.firstPartyUrl().toString(),
                       'resource_type':str(info.resourceType())}
                if entry not in media and len(media)<100:media.append(entry)
    watch=Watch();profile.setUrlRequestInterceptor(watch)
    def cookie_added(c):
        key=(c.domain(),c.path(),bytes(c.name()).decode('latin1'))
        if len(cookies)<200:cookies[key]={'domain':c.domain(),'path':c.path(),'name':key[2],'value':bytes(c.value()).decode('latin1'),'secure':c.isSecure()}
    profile.cookieStore().cookieAdded.connect(cookie_added)
    class Page(QWebEnginePage):
        def javaScriptConsoleMessage(self,*args):pass
        def createWindow(self,*args):return None
    view=QWebEngineView();view.resize(1280,900);page=Page(profile,view);view.setPage(page)
    page.permissionRequested.connect(lambda p:p.deny())
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture,False)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,False)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,False)
    page.setAudioMuted(True);page.setVisible(True)
    observer=QWebEngineScript();observer.setName('公开页面响应观察');observer.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    observer.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld);observer.setRunsOnSubFrames(False)
    observer.setSourceCode("""(()=>{window.__xuanjiPublicResponses=[];const keep=(u,t)=>{if(/oauth|token|passport|privacy|dm-event|adsystem|mcs.zijieapi|mon.zijieapi|vcs.zijieapi/i.test(u.split('?')[0]))return;if(t.length<1500000&&window.__xuanjiPublicResponses.length<20){try{const v=JSON.parse(t);window.__xuanjiPublicResponses.push({url:u,data:v});}catch{}}};const f=window.fetch;window.fetch=function(...a){return f.apply(this,a).then(r=>{if((r.headers.get('content-type')||'').includes('json'))r.clone().text().then(t=>keep(r.url,t)).catch(()=>{});return r;});};const s=XMLHttpRequest.prototype.send;XMLHttpRequest.prototype.send=function(...a){this.addEventListener('load',()=>{try{if(!this.responseType||this.responseType==='text')keep(this.responseURL,this.responseText);else if(this.responseType==='json')keep(this.responseURL,JSON.stringify(this.response));}catch{}});return s.apply(this,a);};})()""")
    page.scripts().insert(observer)
    page.loadFinished.connect(lambda ok:result.update(loaded=ok))
    page.loadingChanged.connect(lambda info:result.update(error=info.errorString()) if info.errorCode() else None)
    script="""(()=>{const vs=[...document.querySelectorAll('video')];for(const v of vs){v.muted=true;v.play().catch(()=>{});}return JSON.stringify({title:document.title,url:location.href,text:(document.body?.innerText||'').slice(0,1500),html:document.documentElement.outerHTML.slice(0,3000000),nextData:document.getElementById('__NEXT_DATA__')?.textContent||'',responses:window.__xuanjiPublicResponses||[],videos:vs.map(v=>({url:v.currentSrc||v.src,duration:Number.isFinite(v.duration)?v.duration:null,width:v.videoWidth,height:v.videoHeight,paused:v.paused})),jsonld:[...document.querySelectorAll('script[type="application/ld+json"]')].map(x=>x.textContent)});})()"""
    last_snapshot=[{}]
    def snapshot(value):
        if finished[0]:return
        try:last_snapshot[0]=json.loads(value or '{}')
        except ValueError:pass
        try:
            from public_fallback import select_media
            select_media({'snapshot':last_snapshot[0]},url)
        except (AppError,ValueError,TypeError,KeyError):return
        # 已确认主视频身份后立即结束，不再等待页面的广告与统计资源。
        finish()
    def finish():
        if finished[0]:return
        finished[0]=True;timer.stop()
        result.update(snapshot=last_snapshot[0],media=media,cookies=list(cookies.values()),user_agent=profile.httpUserAgent(),
                      hosts=sorted(hosts),request_count=len(requests),authorization='独立匿名浏览器，无用户账号或导入 Cookie')
        Path(output_file).write_text(json.dumps(result,ensure_ascii=False),'utf-8')
        page.triggerAction(QWebEnginePage.WebAction.Stop);app.quit()
    timer=QTimer();timer.timeout.connect(lambda:page.runJavaScript(script,snapshot));timer.start(3000)
    page.setUrl(QUrl(url));QTimer.singleShot(int(config.get('timeout',40)*1000),finish)
    app.exec();delete(page);delete(view);delete(profile);return 0

if __name__=='__main__':raise SystemExit(run_probe(sys.argv[1],sys.argv[2]))
