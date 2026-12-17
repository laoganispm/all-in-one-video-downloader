// 独立研究脚本：只观察用户明确请求的官方免费预告，不读取既有账号或许可证。
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {chromium}=require('./playwright-core');
const input=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
const target=new URL(input.url);
if(target.protocol!=='https:'||target.hostname!=='www.primevideo.com'||!/^\/detail\/[A-Z0-9]{10,32}\/?$/.test(target.pathname)||target.searchParams.get('autoplay')!=='trailer')throw Error('仅接受明确的官方公开预告链接');
const out={playback:[],manifest_responses:[],hosts:[],errors:[],browser_closed:false,failed_requests:[],page_errors:[]};
const findUrls=(value,at='',found=[])=>{
  if(typeof value==='string'&&/^https:\/\//.test(value)&&/\.mpd(?:\?|$)/.test(value))found.push({path:at,url:value});
  else if(Array.isArray(value))value.forEach((v,i)=>findUrls(v,at+'/'+i,found));
  else if(value&&typeof value==='object')Object.entries(value).forEach(([k,v])=>findUrls(v,at+'/'+k,found));
  return found;
};
(async()=>{
 let context;
 const profile=fs.mkdtempSync(path.join(os.tmpdir(),'xuanji-prime-public-'));
 out.profile=profile;if(input.profileInfoFile)fs.writeFileSync(input.profileInfoFile,JSON.stringify({profile}),'utf8');
 try{
  context=await chromium.launchPersistentContext(profile,{executablePath:input.browser,headless:false,args:['--mute-audio','--disable-http2','--disable-quic',...(input.use_system_proxy===false?['--no-proxy-server']:[])],viewport:{width:1280,height:720},locale:'en-US',timezoneId:'UTC',serviceWorkers:'block',acceptDownloads:false});
  const page=context.pages()[0]||await context.newPage();
  page.on('pageerror',e=>{if(out.page_errors.length<10)out.page_errors.push(String(e).slice(0,300))});
  page.on('requestfailed',r=>{const u=new URL(r.url()),error=r.failure()?.errorText;if(r.resourceType()==='script'&&error==='net::ERR_CONNECTION_CLOSED')out.script_tls_closed=true;if(out.failed_requests.length<20)out.failed_requests.push({host:u.hostname,path:u.pathname,error,type:r.resourceType()})});
  page.on('request',r=>{try{const u=new URL(r.url());if(!out.hosts.includes(u.hostname))out.hosts.push(u.hostname);}catch{}});
  page.on('response',async r=>{
   try{
    const u=new URL(r.url());
    if(u.hostname.endsWith('.primevideo.com')&&u.pathname==='/playback/prs/GetVodPlaybackResources'){
     const req=r.request();let body={};try{body=JSON.parse(req.postData()||'{}')}catch{}
     if([403,429].includes(r.status())){out.blocked=true;out.blocked_status=r.status();}
     const row={title_id:u.searchParams.get('titleId'),status:r.status(),request_keys:Object.keys(body),request_material:body.videoMaterialType||body.materialType||null};
     const fields=(v,at='',found=[])=>{if(v&&typeof v==='object')Object.entries(v).forEach(([k,x])=>{if(/materialType/i.test(k))found.push({path:at+'/'+k,value:x});fields(x,at+'/'+k,found)});return found};
     row.material_fields=fields(body);
     row.selected_request=Object.fromEntries(Object.entries(body).filter(([k])=>/material|consumption|resourceUsage|desiredResources/i.test(k)));
     const data=await r.json();row.response_keys=Object.keys(data);row.manifests=findUrls(data);
     out.playback.push(row);
    }
    const trailerHost=u.hostname.endsWith('.pv-cdn.net')||/^a[0-9]{1,4}avoddashs3ww-a\.akamaihd\.net$/.test(u.hostname);
    if(trailerHost&&u.protocol==='https:'&&!u.port&&!u.username&&!u.password&&/\.mpd$/.test(u.pathname)&&r.status()===200&&!out.manifest_responses.includes(r.url()))out.manifest_responses.push(r.url());
   }catch(e){out.errors.push(String(e).slice(0,250));}
  });
  const navigate=async()=>{
   delete out.main_navigation_error;
   delete out.main_status;
   try{
    const r=await page.goto(input.url,{waitUntil:'domcontentloaded',timeout:20000});
    out.main_status=r?.status();
    if([403,429].includes(out.main_status))out.blocked=true;
   }catch(e){
    const message=String(e);
    out.errors.push(message.slice(0,400));
    const network=message.match(/net::ERR_(?:CONNECTION_(?:CLOSED|RESET|ABORTED|TIMED_OUT)|TIMED_OUT|INTERNET_DISCONNECTED|NETWORK_CHANGED)\b/);
    if(/net::ERR_CERT_/.test(message)){out.certificate_error=true;out.blocked=true;}
    else if(network)out.main_navigation_error=network[0];
    else if(!message.includes('Timeout'))throw e;
   }
  };
  await navigate();const end=Date.now()+55000;let reload=false,first=0,clicked=false;const observedAt=Date.now();
  while(Date.now()<end){
   if(input.cancelFile&&fs.existsSync(input.cancelFile)){out.cancelled=true;break;}
   if(out.blocked)break;
   if(out.main_navigation_error){
    if(reload)break;
    reload=true;out.transport_reload_count=1;
    await page.waitForTimeout(2000);
    if(input.cancelFile&&fs.existsSync(input.cancelFile)){out.cancelled=true;break;}
    await navigate();continue;
   }
   try{out.snapshot=await page.evaluate(()=>({url:location.href,title:document.querySelector('h1')?.innerText,text:(document.body?.innerText||'').slice(-1500),videos:[...document.querySelectorAll('video')].map(v=>({duration:Number.isFinite(v.duration)?v.duration:null,currentTime:v.currentTime,readyState:v.readyState,media_keys:v.mediaKeys!==null})),gtis:[...new Set((document.documentElement.innerHTML.match(/amzn1\.dv\.gti\.[a-z0-9-]+/g)||[]))].slice(0,15)}));}catch(e){if(!/Execution context was destroyed|Cannot find context/.test(String(e)))throw e;}
   if(/Video Unavailable/i.test(out.snapshot?.text||'')){out.video_unavailable=true;break;}
   if(/verify you are human|confirm you.?re not a bot|access denied/i.test(out.snapshot?.text||'')){out.access_gate=true;break;}
   if(out.manifest_responses.length&&out.playback.length){
    if(!first)first=Date.now();
    const videos=out.snapshot?.videos||[];
    const playing=videos.filter(v=>!(v.readyState===0&&v.duration===null&&v.currentTime===0&&v.media_keys===false));
    if(Date.now()-first>6000&&videos.length<=2&&playing.length===1&&playing[0].readyState>=2)break;
   }
   if(!reload&&!out.manifest_responses.length&&(out.errors.some(x=>x.includes('ERR_CONNECTION_CLOSED'))||out.script_tls_closed)){reload=true;out.transport_reload_count=1;await page.waitForTimeout(2000);await navigate();}
   if(!clicked&&!out.manifest_responses.length&&Date.now()-observedAt>5000){
    const link=page.getByRole('link',{name:'Watch trailer',exact:true});
    if(await link.count()===1){const href=await link.getAttribute('href');if(href){const next=new URL(href,page.url());if(next.origin===target.origin&&next.pathname===target.pathname&&next.searchParams.get('autoplay')==='trailer'){clicked=true;out.public_trailer_clicked=true;await link.click({timeout:2000}).catch(e=>out.errors.push(String(e).slice(0,250)));}}}
   }
   await page.waitForTimeout(500);
  }
 }catch(e){out.error=String(e);}
 finally{
  if(context)try{await context.close();out.browser_closed=true}catch(e){out.close_error=String(e)}
  if(path.dirname(path.resolve(profile))===path.resolve(os.tmpdir())&&path.basename(profile).startsWith('xuanji-prime-public-')){
   try{fs.rmSync(profile,{recursive:true,force:true,maxRetries:5,retryDelay:100});out.profile_cleaned=true}catch{out.profile_cleaned=false}
  }
  fs.writeFileSync(process.argv[3],JSON.stringify(out,null,2),'utf8');
 }
})().catch(e=>{fs.writeFileSync(process.argv[3],JSON.stringify({...out,error:String(e)}),'utf8');process.exitCode=1});
