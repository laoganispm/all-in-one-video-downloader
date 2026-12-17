/* 在独立匿名窗口核对腾讯新闻的当前作品。只输出公开编号、标题、发布者和播放器时长。 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('./playwright-core');

async function readChannel(page, address) {
    const response = await page.goto(address,{waitUntil:'domcontentloaded',timeout:23000});
    if (!response || response.status() >= 400 || page.url() !== address) return {error:'access_denied'};
    const tab = page.getByText('视频',{exact:true}).first();
    await tab.waitFor({state:'visible',timeout:13000});
    const heading = await page.title();
    const author = /^(.+?)的主页-腾讯网$/.exec(heading)?.[1];
    const cert = (await page.locator('body').innerText()).split('\n').find(x=>/^认证[：:]\s*\S/.test(x.trim()));
    if (!author || !cert) return {error:'work_mismatch'};
    // 只读取用户点击“视频”后网页自身收到、且和可见视频卡片相符的列表。
    const returned = page.waitForResponse(async r=>{
        const u=new URL(r.url());
        if (r.status()!==200 || r.frame()!==page.mainFrame() || u.origin!=='https://i.news.qq.com' || u.pathname!=='/getSubNewsMixedList') return false;
        const data=await r.json().catch(()=>null);
        return Array.isArray(data?.newslist) && data.newslist.length>0
            && data.newslist.every(w=>typeof w?.id==='string' && /^\d{8}V[A-Z0-9]{7}$/.test(w.id) && w.source===author);
    },{timeout:16000}).then(r=>r.json()).catch(()=>null);
    await tab.click();
    const list = (await returned)?.newslist;
    if (!list || list.length>100) return {error:'no_media'};
    const candidates = list.filter(w=>{
        const allowed = ['https://view.inews.qq.com/a/'+w.id,'https://news.qq.com/rain/a/'+w.id];
        return (w.articletype==='4' || w.articletype===4) && typeof w.title==='string' && w.title.trim()
            && allowed.includes(w.url) && /^\d+$/.test(String(w.media_id));
    });
    if (!candidates.length || new Set(candidates.map(x=>String(x.media_id))).size!==1) return {error:'work_mismatch'};
    const selector = '.qqcom-article-cell-video .qqcom-article-cell-info-title';
    const titles = candidates.map(x=>x.title.trim());
    await page.waitForFunction(({selector,titles})=>[...document.querySelectorAll(selector)].some(e=>e.getClientRects().length && titles.includes(e.innerText.trim())),{selector,titles},{timeout:8500});
    const visible = await page.locator(selector).evaluateAll(xs=>xs.filter(x=>x.getClientRects().length).map(x=>x.innerText.trim()));
    const used = new Set(), items=[];
    for (const title of visible) {
        const matches = candidates.filter(x=>x.title.trim()===title);
        if (matches.length!==1 || used.has(matches[0].id)) continue;
        used.add(matches[0].id);
        items.push({id:matches[0].id,title,url:'https://news.qq.com/rain/a/'+matches[0].id});
    }
    return items.length ? {channel:address,author,certification:cert.trim(),items} : {error:'no_media'};
}

async function readWork(address, route) {
    const target = new URL(address);
    const article = /^\/rain\/a\/(\d{8}V[A-Z0-9]{7})$/.exec(target.pathname)?.[1];
    const channel = /^\/omn\/author\/[A-Za-z0-9_-]{6,60}$/.test(target.pathname);
    if (target.origin !== 'https://news.qq.com' || !(article || channel) || target.href !== target.origin + target.pathname) {
        return {error: 'work_mismatch'};
    }
    const executablePath = [process.env['ProgramFiles(x86)'], process.env.ProgramFiles, process.env.LOCALAPPDATA]
        .filter(Boolean).map(dir => path.join(dir, 'Microsoft/Edge/Application/msedge.exe')).find(fs.existsSync);
    if (!executablePath) return {error: 'missing_edge'};

    const args = ['--disable-sync', '--disable-background-networking'];
    if (route === 'direct') args.push('--no-proxy-server');
    const browser = await chromium.launch({headless: true, executablePath, args});
    try {
        const context = await browser.newContext({locale: 'zh-CN', acceptDownloads: false});
        const page = await context.newPage();
        if (channel) return await readChannel(page,address);
        await page.addInitScript(() => document.addEventListener('encrypted', event => {
            if (event.target instanceof HTMLMediaElement) event.target.dataset.localProtected = '1';
        }, true));
        // 仅核对页面本身收到的作品元数据，不请求登录数据、推荐页或播放器接口。
        const metadata = page.waitForResponse(async response => {
            const url = new URL(response.url());
            if (url.origin !== 'https://i.news.qq.com' || url.pathname !== '/getWebVideo' ||
                response.status() !== 200 || response.frame() !== page.mainFrame()) return false;
            const work = await response.json().catch(() => null);
            return work?.id === article;
        }, {timeout: 18000}).then(response => response.json()).catch(() => null);

        const response = await page.goto(address, {waitUntil: 'domcontentloaded', timeout: 23000});
        if (!response || response.status() >= 400) {
            const status = response?.status();
            return {error: status === 429 ? 'rate_limited' : [401, 403, 451].includes(status) ? 'access_denied' : 'no_media'};
        }
        if (new URL(page.url()).origin + new URL(page.url()).pathname !== address) return {error: 'work_mismatch'};
        const player = '#video-swiper .swiper-slide-active [id^="video-0-"] video';
        try {
            await page.locator(player).first().waitFor({state: 'visible', timeout: 14000});
            await page.waitForFunction(selector => {
                return [...document.querySelectorAll(selector)].some(v => v.getClientRects().length &&
                    (v.mediaKeys || v.dataset.localProtected || (v.currentTime > 0 && Number.isFinite(v.duration))));
            }, player, {timeout: 10500});
        } catch {
            return {error: 'no_media'};
        }

        const main = await page.evaluate(selector => {
            const videos = [...document.querySelectorAll(selector)].filter(v => v.getClientRects().length &&
                (v.mediaKeys || v.dataset.localProtected || (v.currentTime > 0 && Number.isFinite(v.duration))));
            if (videos.length !== 1) return null;
            const v = videos[0], data = window.DATA;
            const primary = [...document.querySelectorAll('script[type="application/ld+json"]')].map(s => {
                try { return JSON.parse(s.textContent); } catch { return null; }
            }).find(o => o?.mainEntity?.['@type'] === 'VideoObject');
            return {
                article: data?.cms_id, title: data?.title?.trim(), publisher: data?.source?.trim(),
                deleted: String(data?.isDeleted), type: String(data?.article_type),
                canonical: primary?.url, schemaTitle: primary?.mainEntity?.name?.trim(),
                video: /^video-0-([a-zA-Z0-9]{11})$/.exec(v.closest('[id^="video-0-"]')?.id)?.[1],
                protected: Boolean(v.mediaKeys || v.dataset.localProtected),
                duration: v.duration, height: v.videoHeight, played: v.currentTime
            };
        }, player);
        if (main?.protected) return {error: 'protected_media'};
        const declared = await metadata;
        if (!main || !declared || main.article !== article || declared.id !== article ||
            !main.video || main.video !== declared.video_channel?.video?.vid ||
            main.deleted !== '0' || main.type !== '56' || main.canonical !== address ||
            !main.title || main.title !== main.schemaTitle || !main.publisher) return {error: 'work_mismatch'};
        if (!(main.played > 0 && Number.isFinite(main.duration) && main.duration > 0 && main.height > 0)) {
            return {error: 'no_media'};
        }
        return {article, video: main.video, title: main.title, publisher: main.publisher,
                duration: main.duration, height: main.height};
    } finally {
        await browser.close();
    }
}

readWork(process.argv[2], process.argv[3]).then(
    result => process.stdout.write(JSON.stringify(result)),
    () => process.stdout.write(JSON.stringify({error: 'connection_error'}))
);
