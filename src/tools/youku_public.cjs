/* 只读取当前单片在独立访客窗口中确实播放的普通 HLS，清单仅通过管道交给本次任务。 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('./playwright-core');
const work = new URL(process.argv[2]);
const id = /^\/v_show\/id_(X[A-Za-z0-9_-]{5,48}={0,2})\.html$/.exec(work.pathname)?.[1];

function sameId(other) {
    return typeof other === 'string' && other.replace(/=+$/, '') === id.replace(/=+$/, '');
}

function samePage(value) {
    try {
        const u = new URL(value);
        const vid = u.searchParams.getAll('vid');
        const match = /^\/v_show\/id_(X[A-Za-z0-9_-]{5,48}={0,2})\.html$/.exec(decodeURIComponent(u.pathname));
        return u.origin === 'https://v.youku.com' && !u.username && !u.password && sameId(match?.[1]) &&
            (!vid.length || (vid.length === 1 && sameId(vid[0])));
    } catch { return false; }
}

async function observe() {
    if (!id || !samePage(work.href)) return {error:'work_mismatch'};
    const edge = [process.env['ProgramFiles(x86)'], process.env.ProgramFiles, process.env.LOCALAPPDATA]
        .filter(Boolean).map(p => path.join(p,'Microsoft/Edge/Application/msedge.exe')).find(fs.existsSync);
    if (!edge) return {error:'missing_edge'};
    const args = ['--disable-sync','--disable-background-networking'];
    if (process.argv[3] === 'direct') args.push('--no-proxy-server');
    const browser = await chromium.launch({executablePath:edge, headless:true, args});
    try {
        const context = await browser.newContext({locale:'zh-CN',acceptDownloads:false});
        const page = await context.newPage();
        await page.addInitScript(() => document.addEventListener('encrypted', () => {
            window.__localProtectedVideo = true;
        }, true));
        const playlists = new Map();
        let terminal;
        page.on('response', async response => {
            try {
                const u = new URL(response.url());
                if (u.origin !== 'https://pl-ali.youku.com' || u.pathname !== '/playlist/m3u8' ||
                    u.searchParams.getAll('vid').length !== 1 || !sameId(u.searchParams.get('vid')) ||
                    response.frame() !== page.mainFrame()) return;
                if ([401,403,429,451].includes(response.status())) {
                    terminal = response.status() === 429 ? 'rate_limited' : 'playback_restricted';
                    return;
                }
                if (response.status() !== 200 || !/mpegurl/i.test(response.headers()['content-type'] || '') ||
                    Number(response.headers()['content-length'] || 0) > 800000) return;
                const body = await response.text();
                if (!body.startsWith('#EXTM3U') || body.length > 800000) return;
                if (/#EXT-X-(?:SESSION-)?KEY|ContentProtection|SAMPLE-AES/i.test(body)) {
                    terminal = 'protected_media';
                    return;
                }
                if (body.includes('#EXT-X-ENDLIST')) playlists.set(u.href,body);
            } catch { /* 页面关闭时放弃未完成的响应。 */ }
        });
        const response = await page.goto(work.href,{waitUntil:'domcontentloaded',timeout:22000});
        if (!response || response.status() >= 400) return {error:response?.status() === 429 ? 'rate_limited' : 'playback_restricted'};
        for (let n = 0; n < 180; n++) {
            if (terminal) return {error:terminal};
            const state = await page.evaluate(() => {
                const meta = property => document.querySelector('meta[property="'+property+'"]')?.content;
                const text = (document.body?.innerText || '').slice(0,400);
                const videos = [...document.querySelectorAll('video')];
                const active = videos.filter(v => v.currentTime > 0.25 && v.readyState >= 2 && !v.paused &&
                    v.getBoundingClientRect().width > 80 && getComputedStyle(v).visibility !== 'hidden');
                const video = active.length === 1 ? active[0] : null;
                return {
                    canonical:meta('og:url'), title:meta('og:title'), expected:Number(meta('og:video:duration')),
                    encrypted:window.__localProtectedVideo === true || videos.some(v=>!!v.mediaKeys),
                    password:/需要\s*密码|请输入视频密码/.test(text),
                    login:/由于安全原因|请\s*登录\s*后|扫码登录后|需要登录|登录后继续观看/.test(text),
                    verification:/请验证|验证后继续|人工验证|请完成验证|验证码|滑动验证/.test(text),
                    restricted:/仅限会员|试看结束|看完整版|暂无播放权限|该视频已下架|该视频已删除|本视频暂不|该地区无法|操作过于频繁/.test(text),
                    ad:/秒会员可关闭此广告|秒后关闭|广告剩余|(?:^|\n)\s*广告\s*(?:\n|$)/.test(text),
                    duration:video?.duration,width:video?.videoWidth,height:video?.videoHeight
                };
            });
            if (!samePage(page.url())) return {error:'work_mismatch'};
            if (state.password || state.restricted) return {error:'playback_restricted'};
            if (state.verification) return {error:'captcha_required'};
            if (state.login) return {error:'login_required'};
            if (state.encrypted) return {error:'protected_media'};
            if (!state.ad && state.duration > 0 && state.width > 0 && state.height > 0 && playlists.size) {
                if (!samePage(state.canonical) || !state.title || !(state.expected > 0)) return {error:'work_mismatch'};
                if (Math.abs(state.expected-state.duration) < 1) {
                    if (playlists.size !== 1 || terminal) return {error:terminal || 'work_mismatch'};
                    const [[url,playlist]] = playlists;
                    return {id,title:state.title,expected:state.expected,duration:state.duration,width:state.width,height:state.height,url,playlist};
                }
            }
            await page.waitForTimeout(500);
        }
        return {error:'no_media'};
    } finally {await browser.close();}
}
observe().then(result=>process.stdout.write(JSON.stringify(result))).catch(()=>process.stdout.write(JSON.stringify({error:'connection_error'})));
