/* 读取优酷国际站已经公开播放的单条预告。输出仅经管道交给本次下载任务。 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('./playwright-core');
const target = new URL(process.argv[2]);
const pagePattern = /^\/v\/v_show\/id_(X[A-Za-z0-9]+={0,2})\.html$/;
const id = pagePattern.exec(target.pathname)?.[1];
const cdn = 'valipl.cp31.ott.cibntv.net';
const fail = code => { const e = new Error(code); e.code = code; throw e; };
function isWork(url) {
  try {
    const u = new URL(url);
    return u.origin === 'https://www.youku.tv' && !u.username && !u.password && pagePattern.exec(u.pathname)?.[1] === id;
  } catch { return false; }
}
function leafForWork(url) {
  const values = url.searchParams.getAll('vid');
  return url.origin === 'https://' + cdn && !url.username && !url.password &&
    /\.m3u8$/i.test(url.pathname) && values.length === 1 && values[0].replace(/=+$/, '') === id.replace(/=+$/, '');
}
async function observe() {
  if (!id || !isWork(target.href)) fail('work_mismatch');
  const browserPath = [process.env['ProgramFiles(x86)'],process.env.ProgramFiles,process.env.LOCALAPPDATA]
    .filter(Boolean).map(p => path.join(p,'Microsoft/Edge/Application/msedge.exe')).find(fs.existsSync);
  if (!browserPath) fail('missing_edge');
  const args = ['--disable-background-networking','--disable-sync'];
  if (process.argv[3] === 'direct') args.push('--no-proxy-server');
  const browser = await chromium.launch({executablePath:browserPath,headless:true,args});
  try {
    const ctx = await browser.newContext({locale:'en-US',acceptDownloads:false});
    const page = await ctx.newPage();
    await page.addInitScript(() => document.addEventListener('encrypted',() => { window.__localTrailerEncrypted = true; },true));
    const received = new Map();
    let terminal = null;
    page.on('response',async response => {
      try {
        const u = new URL(response.url());
        if (!leafForWork(u) || response.frame() !== page.mainFrame()) return;
        if ([401,403,429,451].includes(response.status())) {
          terminal = response.status() === 429 ? 'rate_limited' : 'restricted';
          return;
        }
        if (response.status() !== 200 || !/mpegurl/i.test(response.headers()['content-type'] || '')) return;
        if (Number(response.headers()['content-length'] || 0) > 512000) return;
        const text = await response.text();
        if (text.length > 512000 || !text.startsWith('#EXTM3U') || !text.includes('#EXTINF:')) return;
        if (/#EXT-X-(?:SESSION-)?KEY|SAMPLE-AES|ContentProtection/i.test(text)) { terminal='protected_media'; return; }
        received.set(u.href,text);
      } catch { /* 页面关闭时结束本次观察。 */ }
    });
    const nav = await page.goto(target.href,{waitUntil:'domcontentloaded',timeout:22000});
    if (nav && [401,403,429,451].includes(nav.status())) fail(nav.status()===429?'rate_limited':'restricted');
    for(let i=0;i<50;i++) {
      if(terminal) fail(terminal);
      const state = await page.evaluate(() => {
        const root=window.__INITIAL_DATA__, e=root?.data?.data?.data?.extra;
        const v=document.querySelectorAll('video');
        return {
          page:location.href,canonical:document.querySelector('meta[property="og:url"]')?.content,
          rootId:root?.videoId,series:root?.showId,id:e?.videoId,workSeries:e?.showId,kind:e?.videoType,
          autoPay:e?.autoPay,risk:e?.videoRiskMark,expected:e?.duration,show:e?.showName,title:e?.videoTitle,
          restricted:/该视频暂无播放权限|请验证后继续|video (?:is )?not available in your (?:country|region)|subscribe to watch|sign in to (?:watch|continue)/i.test(document.body?.innerText?.slice(0,600) || ''),
          encrypted:window.__localTrailerEncrypted === true || [...v].some(x=>!!x.mediaKeys), elements:v.length,
          duration:v[0]?.duration,time:v[0]?.currentTime,ready:v[0]?.readyState,width:v[0]?.videoWidth,height:v[0]?.videoHeight
        };
      });
      if (!isWork(state.page) || state.restricted) fail('restricted');
      if (state.encrypted) fail('protected_media');
      if (state.kind && state.kind !== '预告片') fail('not_trailer');
      if (state.id) {
        if (state.rootId!==id || state.id!==id || !state.series || state.series!==state.workSeries ||
             (target.searchParams.has('s') && state.series!==target.searchParams.get('s')) || !isWork(state.canonical)) fail('work_mismatch');
        if (state.autoPay!==false || state.risk!=null) fail('restricted');
        if (state.kind==='预告片' && state.elements===1 && state.ready>=2 && state.time>0 &&
            Number.isFinite(state.duration) && state.duration>0 && Math.abs(state.duration-state.expected)<1 &&
            state.width>0 && state.height>0 && received.size) {
          return {id,series:state.series,kind:state.kind,show:state.show,title:state.title,
            expected:state.expected,duration:state.duration,width:state.width,height:state.height,
            candidates:[...received].map(([url,playlist])=>({url,playlist}))};
        }
      }
      await page.waitForTimeout(450);
    }
    fail('no_media');
  } finally { await browser.close(); }
}
observe().then(result=>process.stdout.write(JSON.stringify(result))).catch(err=>{
 const code=['missing_edge','not_trailer','restricted','protected_media','rate_limited','work_mismatch','no_media'].includes(err.code)?err.code:'connection_error';
 process.stdout.write(JSON.stringify({error:code}));
});
