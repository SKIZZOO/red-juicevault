// Browser fixture: no Discord connection, real credentials, or upstream requests.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const html = fs.readFileSync(process.argv[2], 'utf8');
const out = process.argv[3] || 'audit/previews';
fs.mkdirSync(out, {recursive: true});
const cover = `<svg xmlns="http://www.w3.org/2000/svg" width="800" height="800"><defs><linearGradient id="g" x2="1" y2="1"><stop stop-color="#635078"/><stop offset="1" stop-color="#1b1630"/></linearGradient></defs><rect width="800" height="800" fill="url(#g)"/><circle cx="400" cy="385" r="255" fill="#15111f"/><circle cx="400" cy="385" r="220" fill="none" stroke="#41324e" stroke-width="2"/><circle cx="400" cy="385" r="170" fill="none" stroke="#41324e"/><circle cx="400" cy="385" r="80" fill="#b89bd7"/><circle cx="400" cy="385" r="14" fill="#17131e"/><text x="400" y="715" fill="#e0d3ed" font-size="27" font-family="sans-serif" text-anchor="middle" letter-spacing="12">JUICEVAULT</text></svg>`;
const tracks = ['Lucid Dreams','Wishing Well','Righteous','Robbery','Lean Wit Me','All Girls Are the Same'];
const items = tracks.map((title, i) => ({id: String(i), title, artist: 'Juice WRLD', length: '3:48', cover_url: '/preview-cover.svg'}));
const state = {guild:{id:'123',name:'The Juice Lounge'}, voice_channel:'Listening room', is_running:true, is_playing:true,
  is_paused:false, server_timestamp:Date.now()/1000, track:{...items[0], duration_seconds:228, position_seconds:43,effect_speed:1},
  category:'all',category_label:'All tracks',queue_size:18,requested_size:2,volume:80,effect:'none',effects:[],categories:{},stats:{}};
(async () => {
  const browser = await chromium.launch({headless:true});
  for (const [name,width,height] of [['desktop',1440,1100],['phone',390,844],['tablet',900,1100],['small-phone',320,844],['small-tablet',860,1100],['desktop-edge',1200,1100]]) {
    const page = await browser.newPage({viewport:{width,height},reducedMotion:'reduce'});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.routeWebSocket('**/ws?**', socket => {
      socket.onMessage(message => {
        const data = JSON.parse(String(message));
        if (data.action === 'ping') socket.send(JSON.stringify({type:'pong',time:Date.now()/1000,client_time:data.client_time}));
      });
      socket.send(JSON.stringify({type:'state_update',data:state}));
    });
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.hostname !== 'juicevault.test') return route.abort();
      if (url.pathname === '/') return route.fulfill({contentType:'text/html',body:html});
      if (url.pathname === '/preview-cover.svg') return route.fulfill({contentType:'image/svg+xml',body:cover});
      let data = {success:true,ok:true};
      if (url.pathname === '/api/status') data.state={...state,server_timestamp:Date.now()/1000};
      if (url.pathname === '/api/queue') Object.assign(data,{requested:items.slice(1,3),upcoming:items,history:items.slice(3)});
      if (url.pathname === '/api/guilds') data.guilds=[state.guild];
      if (url.pathname === '/api/stats') data.stats={};
      if (url.pathname.includes('favorites')) data.favorites=[];
      return route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
    });
    await page.addInitScript(() => {
      localStorage.setItem('jv_token','preview-token-not-a-real-secret');
      localStorage.setItem('jv_vis_idle_focus','false');
    });
    await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
    await page.waitForFunction(() => document.getElementById('trackTitle').textContent === 'Lucid Dreams');
    await page.screenshot({path:path.join(out,`${name}.png`),fullPage:true});
    await page.screenshot({path:path.join(out,`topbar-${name}.png`),clip:{x:0,y:0,width,height:width>=860&&width<1200?125:80},animations:'disabled'});
    assert.equal(await page.locator('#headerAccountIcon').isVisible(),true,`${name} account button icon`);
    if(width>=860) assert.equal(await page.locator('.desktop-segment [title=Search] span').isVisible(),true,`${name} navigation labels`);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
    assert.equal(overflow,false,`${name} horizontal overflow`);
    assert.deepEqual(errors,[],`${name} JavaScript errors`);
    await page.locator(width < 860 ? '#mobileBtnSearch' : '.segment-btn[title="Search"]').click();
    assert.equal(await page.locator('#searchInput').isVisible(),true,`${name} search navigation`);
    console.log(`PASS: ${name} renders without script errors or horizontal overflow`);
    await page.close();
  }
  await browser.close();
})().catch(error => {console.error(error);process.exit(1)});
