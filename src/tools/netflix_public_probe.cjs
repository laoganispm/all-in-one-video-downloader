// 只读取Netflix官方公开单视频；空临时浏览器，不导入账号或处理访问验证。
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('./playwright-core');
const request = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const target = new URL(request.url);
if (target.hostname !== 'www.netflix.com' || !target.pathname.startsWith('/tudum/videos/')) throw Error('目标必须是官方公开单视频');
const output = {headers: [], manifest_ids: [], hosts: [], media_paths: [], page_errors: [], failed_requests: [], browser_closed: false};
(async () => {
  let browser;
  const profile = fs.mkdtempSync(path.join(os.tmpdir(),'xuanji-netflix-playwright-'));
  if (request.profileInfoFile) fs.writeFileSync(request.profileInfoFile,JSON.stringify({profile}),'utf8');
  try {
    const args = ['--mute-audio','--disable-http2','--disable-quic'];
    if (!request.use_system_proxy) args.push('--no-proxy-server');
    const context = await chromium.launchPersistentContext(profile,{executablePath: request.browser, headless: false, args,env:process.env,
      viewport:{width:1280,height:720},deviceScaleFactor:1,locale:'en-US',timezoneId:'UTC',colorScheme:'light',reducedMotion:'reduce',serviceWorkers:'block',acceptDownloads:false});
    browser = context;
    const page = context.pages()[0] || await context.newPage();
    page.on('pageerror',e=>{if(output.page_errors.length<12)output.page_errors.push(String(e).slice(0,700));});
    page.on('requestfailed',r=>{const u=new URL(r.url()),error=r.failure()?.errorText;if(u.hostname==='assets.nflxext.com'&&u.pathname.includes('/cadmium-playercore-')&&error==='net::ERR_CONNECTION_CLOSED')output.critical_sdk_closed=true;if(output.failed_requests.length<20)output.failed_requests.push({host:u.hostname,path:u.pathname,error});});
    page.on('response',r=>{const u=new URL(r.url());if(u.hostname==='assets.nflxext.com'&&u.pathname.includes('/cadmium-playercore-')&&[403,429].includes(r.status()))output.blocked_status=r.status();});
    let lastHeader = 0, firstHeader = 0;
    page.on('request', r => {
      const u = new URL(r.url());
      if (['http:','https:'].includes(u.protocol) && !output.hosts.includes(u.hostname)) output.hosts.push(u.hostname);
      if (u.hostname.endsWith('.nflxvideo.net') && output.media_paths.length<40) {
        const item={path:u.pathname,range:r.headers()['range']||null};
        if (!output.media_paths.some(x=>x.path===item.path&&x.range===item.range)) output.media_paths.push(item);
      }
      if (u.hostname === 'www.netflix.com' && u.pathname.startsWith('/playapi/cadmium/manifest/')) {
        const id = u.searchParams.get('mainContentViewableId');
        if (id && !output.manifest_ids.includes(id)) output.manifest_ids.push(id);
      }
      const initRange=u.pathname.match(/\/range\/0-(\d+)$/);
      if (u.protocol === 'https:' && u.hostname.endsWith('.nflxvideo.net') && !u.pathname.includes('/speedtest/') && initRange && Number(initRange[1])<=65535 && !output.headers.includes(r.url()) && output.headers.length < 24) {
        output.headers.push(r.url()); lastHeader = Date.now(); if (!firstHeader) firstHeader=lastHeader;
      }
    });
    let reloaded=false, navigatedAt=Date.now(), navigationClosed=false;
    const end=Date.now()+80000;
    const navigate=async()=>{
      navigationClosed=false;
      delete output.main_navigation_error;
      delete output.main_status;
      try {
        const response=await page.goto(request.url,{waitUntil:'domcontentloaded',timeout:20000});
        output.main_status=response?.status();
        if([403,429].includes(output.main_status))output.blocked_status=output.main_status;
      } catch(error) {
        const message=String(error);
        output.navigation_errors=output.navigation_errors||[];output.navigation_errors.push(message.slice(0,1000));
        const network=message.match(/net::ERR_(?:CONNECTION_(?:CLOSED|RESET|ABORTED|TIMED_OUT)|TIMED_OUT|INTERNET_DISCONNECTED|NETWORK_CHANGED)\b/);
        navigationClosed=!!network;
        if(network)output.main_navigation_error=network[0];
        if(message.includes('net::ERR_CERT_')){output.certificate_error=true;output.error=message;}
        else if(!navigationClosed&&!message.includes('Timeout'))throw error;
      }
      navigatedAt=Date.now();
    };
    await navigate();
    while (Date.now() < end) {
      if (request.cancelFile && fs.existsSync(request.cancelFile)) {output.cancelled=true;break;}
      if(output.blocked_status||output.certificate_error)break;
      if(navigationClosed&&reloaded)break;
      if(navigationClosed&&!reloaded) {
        reloaded=true;output.transport_reload_count=1;navigationClosed=false;
        await page.waitForTimeout(2000);
        if(request.cancelFile&&fs.existsSync(request.cancelFile)){output.cancelled=true;break;}
        await navigate();continue;
      }
      try { output.snapshot = await page.evaluate(() => {
        const data = window.netflix?.reactContext?.models?.graphql?.data || {};
        const players = Object.values(data).filter(x => x?.__typename === 'PulseVideoPlayerEntity').map(x => ({id:String(x.videoID), title:x.displayHeadline}));
        const jsonld = [...document.querySelectorAll('script[type="application/ld+json"]')].flatMap(s => {try{return [JSON.parse(s.textContent)]}catch{return []}});
        return {url:location.href, players, jsonld, ua:navigator.userAgent, text:(document.body?.innerText||'').slice(0,1200)};
      }); } catch(error) {
        if(/Execution context was destroyed|Cannot find context with specified id/i.test(String(error))) {
          output.observation_navigation_waits=(output.observation_navigation_waits||0)+1;
          await page.waitForTimeout(250);continue;
        }
        throw error;
      }
      if(/verify you are human|confirm you.?re not a bot|access denied|完成安全验证/i.test(output.snapshot.text)){output.access_gate=true;break;}
      if (output.snapshot.players.length === 1 && output.manifest_ids.includes(output.snapshot.players[0].id) && output.headers.length && Date.now()-lastHeader>1800 && Date.now()-firstHeader>8000) break;
      const criticalFailure=output.critical_sdk_closed===true;
      if(!reloaded&&!output.headers.length&&(navigationClosed||criticalFailure)&&Date.now()-navigatedAt>3000) {
        reloaded=true;output.transport_reload_count=1;navigationClosed=false;
        await page.waitForTimeout(2000);await navigate();continue;
      }
      const play = page.getByRole('button',{name:/^play /i});
      if (await play.count() === 1 && await play.isVisible()) await play.click({timeout:1000}).catch(()=>{});
      await page.waitForTimeout(750);
    }
  } catch (error) { output.error = String(error); }
  finally {
    if (browser) { try { await browser.close(); output.browser_closed = true; } catch(error) {output.close_error=String(error);} }
    if (path.dirname(path.resolve(profile)) === path.resolve(os.tmpdir()) && path.basename(profile).startsWith('xuanji-netflix-playwright-')) {
      try { fs.rmSync(profile,{recursive:true,force:true,maxRetries:5,retryDelay:100}); output.profile_cleaned=true; } catch(error) {output.profile_cleaned=false;}
    }
    fs.writeFileSync(process.argv[3],JSON.stringify(output),'utf8');
  }
})().catch(error=>{fs.writeFileSync(process.argv[3],JSON.stringify({...output,error:String(error)}),'utf8');process.exitCode=1;});
