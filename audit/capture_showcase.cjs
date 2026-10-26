// Browser fixture: no Discord connection, real credentials, or upstream requests.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const html = fs.readFileSync(process.argv[2], 'utf8');
const out = process.argv[3] || 'docs';
fs.mkdirSync(out, {recursive: true});
const cover = `<svg xmlns="http://www.w3.org/2000/svg" width="800" height="800"><defs><linearGradient id="g" x2="1" y2="1"><stop stop-color="#635078"/><stop offset="1" stop-color="#1b1630"/></linearGradient></defs><rect width="800" height="800" fill="url(#g)"/><circle cx="400" cy="385" r="255" fill="#15111f"/><circle cx="400" cy="385" r="220" fill="none" stroke="#41324e" stroke-width="2"/><circle cx="400" cy="385" r="170" fill="none" stroke="#41324e"/><circle cx="400" cy="385" r="80" fill="#b89bd7"/><circle cx="400" cy="385" r="14" fill="#17131e"/><text x="400" y="715" fill="#e0d3ed" font-size="27" font-family="sans-serif" text-anchor="middle" letter-spacing="12">JUICEVAULT</text></svg>`;
const tracks = ['Lucid Dreams','Wishing Well','Righteous','Robbery','Lean Wit Me','All Girls Are the Same'];
const items = tracks.map((title, i) => ({id: String(i), title, artist: 'Juice WRLD', length: '3:48', cover_url: '/preview-cover.svg'}));
const state = {guild:{id:'123',name:'The Juice Lounge'}, voice_channel:'Listening room', is_running:true, is_playing:true,
  is_paused:false, server_timestamp:Date.now()/1000, track:{...items[0], duration_seconds:228, position_seconds:43,effect_speed:1},
  category:'all',category_label:'All tracks',queue_size:18,requested_size:2,volume:80,effect:'none',effects:[],categories:{},stats:{}};
(async () => {
 const browser=await chromium.launch({headless:true});
 try {
  for(const mobile of [false,true]) {
   const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1440,height:1000},reducedMotion:'reduce'});
   const errors=[],commands=[];let fail=false,hold=false;
   page.on('pageerror',e=>errors.push(e.message));
   await page.routeWebSocket('**/ws?**',ws=>ws.send(JSON.stringify({type:'state_update',data:state})));
   await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.hostname!=='juicevault.test')return route.abort();
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
    if(['/icon-192.png','/icon-512.png','/favicon.svg'].includes(url.pathname))return route.fulfill({path:'juicevault/assets'+url.pathname});
    if(url.pathname==='/preview-cover.svg')return route.fulfill({contentType:'image/svg+xml',body:cover});
    let data={ok:true,success:true};
    if(url.pathname==='/api/status')data.state={...state,server_timestamp:Date.now()/1000};
    if(url.pathname==='/api/guilds')data.guilds=[state.guild];
    if(url.pathname==='/api/queue')Object.assign(data,{requested:items.slice(1,3),upcoming:items,history:items.slice(3)});
    if(url.pathname==='/api/voice/command') {
     assert.equal(url.searchParams.get('token'),'preview-token-not-a-real-secret');
     const text=req.postDataJSON().text;commands.push(text);
     if(fail)return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'Bot unavailable'})});
     if(hold)await new Promise(resolve=>setTimeout(resolve,350));
     const answers={'what is playing':'Now playing Lucid Dreams by Juice WRLD.','rewind twenty seconds':'Moved to 23 seconds.',pause:'Paused.','go back twenty seconds':'Moved back twenty seconds.'};
     data={ok:!!answers[text],message:answers[text]||'I did not understand that request. Try pause, resume, skip this song, or rewind twenty seconds.'};
    }
    if(url.pathname==='/api/soundboard')data.sounds=[];
    return route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   });
   await page.addInitScript(()=>{localStorage.setItem('jv_token','preview-token-not-a-real-secret');localStorage.setItem('jv_vis_idle_focus','false');['search','library','soundboard','shortcuts','settings','queue'].forEach(key=>localStorage.setItem('jv_popup_seen_'+key,'true'));});
   await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
   await page.waitForFunction(()=>document.getElementById('trackTitle').textContent==='Lucid Dreams');
   const shot=async name=>{await page.waitForFunction(()=>!document.getElementById('toast').classList.contains('show'));return page.screenshot({path:path.join(out,name+'.jpg'),type:'jpeg',quality:86,fullPage:false,animations:'disabled'});};
   await shot(mobile?'remote-mobile':'remote-desktop');
   await page.locator('#voiceCmdBtn').click();
   assert.equal(await page.locator('#assistantInput').evaluate(el=>el===document.activeElement),true);
   await page.locator('#assistantInput').fill('what is playing');await page.locator('#assistantInput').press('Enter');
   await page.waitForFunction(()=>document.getElementById('assistantReply').textContent==='Now playing Lucid Dreams by Juice WRLD.');
   await shot(mobile?'garmin-mobile':'garmin-assistant');
   await page.getByRole('button',{name:'Rewind 20s',exact:true}).click();
   await page.waitForFunction(()=>document.getElementById('assistantReply').textContent==='Moved to 23 seconds.');
   assert.equal(commands.at(-1),'rewind twenty seconds');
   await page.evaluate(()=>handleVoiceInput('Hey Garmin, go back twenty seconds'));
   await page.waitForFunction(()=>document.getElementById('assistantReply').textContent==='Moved back twenty seconds.');
   assert.equal(commands.at(-1),'go back twenty seconds');
   hold=true;
   const before=commands.length;
   await page.evaluate(()=>{executeVoiceCommand('pause');executeVoiceCommand('pause')});
   await page.waitForFunction(()=>document.getElementById('assistantReply').textContent==='Paused.');
   assert.equal(commands.length,before+1);hold=false;
   fail=true;await page.evaluate(()=>executeVoiceCommand('pause'));
   await page.waitForFunction(()=>document.getElementById('assistantReply').textContent.includes('Bot unavailable'));
   assert.equal(await page.locator('#assistantSend').isEnabled(),true);fail=false;
   await page.keyboard.press('Escape');assert.equal(await page.locator('#assistantSheet').isVisible(),false);
   if(!mobile) {
    await page.evaluate(()=>{switchTab('settings');renderSettingsUI();});await shot('remote-settings');
    await page.evaluate(()=>{switchTab('queue');openEqModal();});assert.equal(await page.locator('#eqSheet').isVisible(),true);await shot('audio-equalizer');
    await page.evaluate(()=>{closeEqModal();openUserModal();});assert.equal(await page.getByRole('button',{name:'Continue with Google',exact:true}).isVisible(),true);await shot('account-sync');
   }
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
   assert.deepEqual(errors,[]);
   console.log('PASS: '+(mobile?'mobile':'desktop')+' typed assistant, confirmed responses, duplicate suppression, failure recovery, Escape, and screenshots');
   await page.close();
  }
 } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});



