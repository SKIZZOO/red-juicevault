// Real Chromium UI with isolated fixtures; no account or Discord writes.
const fs=require('node:fs'),assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const html=fs.readFileSync(process.argv[2],'utf8');
(async()=>{
 const browser=await chromium.launch({headless:true});
 try {
  for(const width of [1440,390,320]) {
   const page=await browser.newPage({viewport:{width,height:1000},reducedMotion:'reduce'});
   const errors=[],queued=[];let songs=[{id:'first',title:'Lucid Dreams',artist:'Juice WRLD'},{id:'second',title:'Wishing Well',artist:'Juice WRLD'}];
   const today={date:'2026-10-26',seconds:3600,views:5,tracks:8,actions:12,requests:2,hourly_activity:Array(24).fill(0)};
   const yesterday={date:'2026-10-25',seconds:7200,views:4,tracks:10,actions:20,requests:3,hourly_activity:[600,...Array(23).fill(0)]};
   const stats={daily_usage:{date:today.date,listening_formatted:'1h 00m',tracks_played:8},views:{today:5,total:9,active_sessions:0},all_time:{listening_formatted:'3h 00m',tracks_played:18},history:[today,yesterday]};
   const state={guild:{id:'123',name:'The Juice Lounge'},track:{id:'first',title:'Lucid Dreams',artist:'Juice WRLD',cover_url:'/icon-512.png',duration_seconds:228,position_seconds:43,effect_speed:1},is_running:true,is_playing:true,volume:80,stats};
   page.on('pageerror',e=>errors.push(e.message));
   await page.routeWebSocket('**/ws?**',ws=>ws.send(JSON.stringify({type:'state_update',data:state})));
   await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.hostname!=='juicevault.test')return route.abort();
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
    if(['/icon-192.png','/icon-512.png','/favicon.svg'].includes(url.pathname))return route.fulfill({path:'juicevault/assets'+url.pathname,contentType:url.pathname.endsWith('.svg')?'image/svg+xml':'image/png'});
    let data={ok:true,success:true};
    if(url.pathname==='/api/status')data={state};
    if(url.pathname==='/api/guilds')data.guilds=[state.guild];
    if(url.pathname==='/api/queue')data={requested:[{...songs[1],length:'3:14'}],upcoming:['Righteous','Robbery','Lean Wit Me'].map((title,i)=>({id:'next-'+i,title,artist:'Juice WRLD',length:'3:28'})),history:[{id:'past',title:'All Girls Are the Same',artist:'Juice WRLD',length:'2:45'}]};
    if(url.pathname==='/api/user/playlists')data={ok:true,playlists:[{id:'my-list',name:'Late nights',songCount:songs.length}],...(url.searchParams.get('include_likes')==='false'?{}:{likes:songs})};
    if(url.pathname==='/api/user/playlist')data={ok:true,songs};
    if(url.pathname==='/api/user/likes')data={ok:true,likes:songs};
    if(url.pathname==='/api/queue/add') {const body=req.postDataJSON();queued.push(body);data.added=body.tracks.length;}
    if(url.pathname==='/api/stats') {assert.equal(req.headers()['x-guild-id'],'123');data.stats=stats;}
    return route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   });
   await page.addInitScript(()=>{localStorage.setItem('jv_token','fixture');localStorage.setItem('jv_vis_idle_focus','false');});
   await page.goto('https://juicevault.test/?guild_id=123',{waitUntil:'domcontentloaded'});
   await page.waitForFunction(()=>document.getElementById('trackTitle').textContent==='Lucid Dreams');
   await page.evaluate(()=>{currentJvUser={username:'fixture'};localStorage.setItem('jv_account_token','fixture-account');});
   assert.equal(await page.locator('#telemetryDock').isVisible(),false);
   await page.locator('#insightsToggle').click();
   assert.equal(await page.locator('#telemetryDock').isVisible(),true);
   assert.equal(await page.evaluate(()=>localStorage.getItem('jv_show_telemetry')),'true');
   fs.mkdirSync('audit/previews',{recursive:true});
   if(!process.env.SKIP_CAPTURE && width===1440)await page.screenshot({path:'docs/remote-desktop.jpg',type:'jpeg',quality:86,animations:'disabled'});
   if(!process.env.SKIP_CAPTURE && width===390)await page.screenshot({path:'docs/remote-mobile.jpg',type:'jpeg',quality:86,animations:'disabled'});
   await page.evaluate(()=>openStatsModal());
   await page.waitForFunction(()=>document.getElementById('insightsDay').options.length===2);
   await page.locator('#insightsDay').selectOption('2026-10-25');
   assert.match(await page.locator('#insightsDaySummary').textContent(),/2h 0m streamed.*10 songs finished/);
   assert.match(await page.locator('#statsActivityBars .activity-bar-slot').first().getAttribute('title'),/10m 0s/);
   await page.evaluate(()=>updateTelemetryUI({daily_usage:{},views:{}}));
   assert.match(await page.locator('#statsActivityBars .activity-bar-slot').first().getAttribute('title'),/10m 0s/);
   await page.evaluate(data=>updateTelemetryUI(data),stats);
   if(!process.env.SKIP_CAPTURE && width===1440)await page.screenshot({path:'docs/listening-history.jpg',type:'jpeg',quality:86,animations:'disabled'});
   await page.evaluate(()=>closeStatsModal());
   await page.evaluate(()=>{if(innerWidth<900)switchMobileNav('categories');else switchTab('categories');});
   await page.locator('[data-browse-playlist="0"]').click();
   await page.waitForFunction(()=>document.querySelectorAll('.playlist-song').length===2);
   await page.locator('#playlistSongFilter').fill('Wishing');
   assert.equal(await page.locator('.playlist-song').count(),1);
   await page.getByRole('button',{name:'Queue Wishing Well',exact:true}).click();
   await page.getByRole('button',{name:'Play Wishing Well',exact:true}).click();
   assert.equal(queued[0].tracks[0].id,'second');assert.equal(queued[0].play_now,false);
   assert.equal(queued[1].tracks[0].id,'second');assert.equal(queued[1].play_now,true);
   assert.equal(queued[1].guild_id,'123');
   await page.locator('#playlistSongFilter').fill('');
   songs.push({id:'new',title:'Added on juice.v',artist:'Juice WRLD'});
   await page.waitForFunction(()=>document.querySelectorAll('.playlist-song').length===3,{},{timeout:7500});
   assert.match(await page.locator('#playlistSyncStatus').textContent(),/3 songs/);
   if(!process.env.SKIP_CAPTURE && width===1440)await page.locator('#jvPlaylistsCard').screenshot({path:'docs/playlist-songs.jpg',type:'jpeg',quality:86,animations:'disabled'});
   // Bounded rendering and hostile titles stay data.
   songs=Array.from({length:400},(_,i)=>({id:String(i),title:i===0?'<img src=x onerror=alert(1)>':'Song '+i,artist:'Fixture'}));
   await page.evaluate(()=>refreshOpenPlaylist());
   assert.equal(await page.locator('.playlist-song').count(),100);
   assert.equal(await page.locator('#playlistSongList img').count(),0);
   await page.locator('#playlistMore').click();assert.equal(await page.locator('.playlist-song').count(),200);
   await page.evaluate(()=>{accountLikesLastSync=0;return loadJuiceVaultPlaylists(true);});
   assert.equal(await page.evaluate(()=>userLikesCache.length),400,'periodic likes refresh survives metadata optimization');
   await page.evaluate(()=>openPlaylistDetail('__likes__','Liked Songs'));
   songs.push({id:'new-like',title:'New liked song',artist:'Fixture'});
   await page.evaluate(()=>refreshOpenPlaylist());
   assert.equal(await page.evaluate(()=>userLikesCache.length),401,'open likes refresh updates heart state too');
   await page.evaluate(()=>logoutUser());assert.equal(await page.locator('#playlistDetail').isVisible(),false);
   assert.equal(await page.locator('.playlist-song').count(),0);
   const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);assert.equal(overflow,false,'horizontal overflow at '+width);
   assert.deepEqual(errors,[]);
   await page.close();
   console.log('PASS '+width+': saved Insights preference, historical days, live playlist refresh, individual Play/Queue, safe bounded rows, logout isolation and responsive layout');
  }
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
