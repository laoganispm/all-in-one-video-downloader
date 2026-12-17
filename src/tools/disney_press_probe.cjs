// 普通临时Edge访问公开首页并点击用户指定新闻；不读取用户账号或处理验证。
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {chromium}=require('./playwright-core');
const input=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
const target=new URL(input.url);
if(target.protocol!=='https:'||target.host!=='press.disneyplus.com'||target.search||target.hash||!/^\/news\/[a-z0-9-]{1,180}\/?$/.test(target.pathname))throw Error('仅接受官方单篇公开新闻');
const out={hosts:[],errors:[],browser_closed:false};
const requested=target.pathname.replace(/\/$/,'');
const cancelled=()=>input.cancelFile&&fs.existsSync(input.cancelFile);
(async()=>{
 let context;
 const profile=fs.mkdtempSync(path.join(os.tmpdir(),'xuanji-disney-public-'));
 if(input.profileInfoFile)fs.writeFileSync(input.profileInfoFile,JSON.stringify({profile}),'utf8');
 try{
  context=await chromium.launchPersistentContext(profile,{executablePath:input.browser,headless:false,
   args:['--mute-audio','--disable-http2','--disable-quic',...(input.use_system_proxy===false?['--no-proxy-server']:[])],
   viewport:{width:1280,height:720},locale:'en-US',timezoneId:'UTC',serviceWorkers:'block',acceptDownloads:false});
  const page=context.pages()[0]||await context.newPage();
  page.on('request',r=>{try{const host=new URL(r.url()).hostname;if(!out.hosts.includes(host))out.hosts.push(host)}catch{}});
  page.on('response',r=>{if(r.request().isNavigationRequest()&&r.request().frame()===page.mainFrame()&&[401,403,429].includes(r.status())){out.blocked=true;out.blocked_status=r.status()}});
  try{await page.goto('https://press.disneyplus.com/',{waitUntil:'domcontentloaded',timeout:20000})}
  catch(e){out.errors.push(String(e).slice(0,500));if(/net::ERR_CERT_/.test(String(e)))out.certificate_error=true;}
  const end=Date.now()+30000;const homeReadyAt=Date.now();
  while(Date.now()<end&&!out.blocked&&!out.certificate_error){
   if(cancelled()){out.cancelled=true;break;}
   const text=await page.locator('body').innerText({timeout:2000}).catch(()=> '');
   if(/verify you are human|confirm you.?re not a bot|just a moment|access denied/i.test(text)){out.access_gate=true;break;}
   if(!out.clicked_article){
    const anchors=await page.locator('a[href]').evaluateAll((links,requested)=>links.map(a=>{try{const u=new URL(a.href);return u.origin==='https://press.disneyplus.com'&&u.pathname.replace(/\/$/,'')===requested&&!u.search&&!u.hash?{href:a.href,visible:!!a.getClientRects().length}:null}catch{return null}}).filter(Boolean),requested);
    const link=anchors.find(x=>x.visible);
    if(link){
     const candidates=page.locator('a[href="'+link.href+'"],a[href="'+requested+'"],a[href="'+requested+'/"]');
     let selected;for(let i=0;i<await candidates.count();i++)if(await candidates.nth(i).isVisible()){selected=candidates.nth(i);break;}
     if(selected){await selected.click({timeout:5000});out.clicked_article=requested;}
    }else if(!out.news_index_clicked&&Date.now()-homeReadyAt>3000){
     const news=page.locator('a[href="/news"],a[href="https://press.disneyplus.com/news"]');
     for(let i=0;i<await news.count();i++)if(await news.nth(i).isVisible()){
      await news.nth(i).click({timeout:5000});out.news_index_clicked=true;break;
     }
    }
   }else{
    out.snapshot=await page.evaluate(()=>{
     const bodies=document.querySelectorAll('main section.inc_rich_article .text-content');
     const headings=document.querySelectorAll('main h1');
     const paragraphs=[];
     function collect(element,line){
      for(const child of element.childNodes){
       if(child.nodeType===Node.TEXT_NODE){line.text+=child.textContent;continue;}
       if(!(child instanceof Element)||child.matches('script,style,template,noscript,[hidden],[aria-hidden="true"]'))continue;
       if(child.tagName==='BR'){paragraphs.push(line);line={text:'',links:[]};continue;}
       if(child.matches('a[href]'))line.links.push(child.href);
       line=collect(child,line);
      }
      return line;
     }
     if(bodies.length===1){
      for(const p of bodies[0].querySelectorAll('p'))paragraphs.push(collect(p,{text:'',links:[]}));
     }
     return {url:location.href,title:headings.length===1?headings[0].textContent.trim():'',
      article_scope:bodies.length===1&&document.querySelectorAll('main').length===1,paragraphs};
    });
    if(out.snapshot.title&&new URL(out.snapshot.url).pathname.replace(/\/$/,'')===requested&&out.snapshot.paragraphs.length)break;
   }
   await page.waitForTimeout(300);
  }
  if(!out.clicked_article&&!out.blocked&&!out.access_gate&&!out.certificate_error&&!out.cancelled)out.article_missing=true;
 }catch(e){out.error=String(e);}
 finally{
  if(context)try{await context.close();out.browser_closed=true}catch(e){out.close_error=String(e)}
  if(path.dirname(path.resolve(profile))===path.resolve(os.tmpdir())&&path.basename(profile).startsWith('xuanji-disney-public-')){
   try{fs.rmSync(profile,{recursive:true,force:true,maxRetries:5,retryDelay:100});out.profile_cleaned=true}catch{out.profile_cleaned=false}
  }
  fs.writeFileSync(process.argv[3],JSON.stringify(out,null,2),'utf8');
 }
})().catch(e=>{fs.writeFileSync(process.argv[3],JSON.stringify({...out,error:String(e)}),'utf8');process.exitCode=1});
