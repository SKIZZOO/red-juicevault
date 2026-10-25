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
  const page=await browser.newPage({viewport:{width:1100,height:950}});
  const calls=[],errors=[];let pending=false,fail=false;
  page.on('pageerror',error=>errors.push(error.message));
  await page.routeWebSocket('**/ws?**',ws=>ws.send(JSON.stringify({type:'state_update',data:state})));
  await page.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url());
   if(url.hostname!=='juicevault.test')return route.abort();
   if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
   if(url.pathname==='/preview-cover.svg')return route.fulfill({contentType:'image/svg+xml',body:cover});
   let data={ok:true};
   if(url.pathname==='/api/status')data.state=state;
   if(url.pathname==='/api/guilds')data.guilds=[state.guild];
   if(url.pathname==='/api/queue')Object.assign(data,{requested:[],upcoming:[],history:[]});
   if(url.pathname==='/api/voice/command'){
    const text=req.postDataJSON().text,session=req.headers()['x-juicevault-assistant-session'];
    assert.match(session,/^[a-f0-9]{32}$/);calls.push({text,session});
    if(fail)return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'Unavailable'})});
    if(text==='skip ten songs'||text==='play missing song'){
     pending=true;data={ok:true,confirmation:true,message:text==='skip ten songs'?'Skip 10 tracks. Are you sure? Say yes or no.':'Would you like me to search YouTube? Say yes or no.'};
    }else if(text==='no'){pending=false;data={ok:true,message:'Cancelled. Playback is unchanged.'};}
    else if(text==='yes'){assert.equal(pending,true);pending=false;data={ok:true,message:'Confirmed.'};}
    else data={ok:true,message:'Skip.'};
   }
   return route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
  });
  await page.addInitScript(()=>{localStorage.setItem('jv_token','fixture-remote');localStorage.setItem('jv_vis_idle_focus','false');});
  await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>document.getElementById('trackTitle').textContent==='Lucid Dreams');
  await page.locator('#voiceCmdBtn').click();
  await page.locator('#assistantInput').fill('skip ten songs');await page.locator('#assistantInput').press('Enter');
  await page.waitForFunction(()=>document.getElementById('assistantDecision').style.display==='flex');
  assert.equal(pending,true);assert.equal(calls.length,1);
  await page.getByRole('button',{name:'No, cancel',exact:true}).click();
  await page.waitForFunction(()=>document.getElementById('assistantReply').textContent.includes('Cancelled'));
  assert.equal(pending,false);assert.equal(await page.locator('#assistantDecision').isVisible(),false);
  await page.evaluate(()=>executeVoiceCommand('play missing song'));
  await page.waitForFunction(()=>document.getElementById('assistantDecision').style.display==='flex');
  await page.evaluate(()=>handleVoiceInput('yes'));
  await page.waitForFunction(()=>document.getElementById('assistantReply').textContent==='Confirmed.');
  assert.equal(await page.locator('#assistantDecision').isVisible(),false);
  assert.equal(new Set(calls.map(call=>call.session)).size,1);
  assert.deepEqual(calls.map(call=>call.text),['skip ten songs','no','play missing song','yes']);
  fail=true;await page.evaluate(()=>executeVoiceCommand('skip'));
  await page.waitForFunction(()=>document.getElementById('assistantReply').textContent.includes('Unavailable'));
  assert.equal(await page.locator('#assistantDecision').isVisible(),false);
  assert.deepEqual(errors,[]);
  await page.screenshot({path:'audit/previews/assistant-confirmation.png',animations:'disabled'});
  console.log('PASS: skip/YouTube confirmation buttons, no-op cancellation, voice yes follow-up, session header stability, and failure recovery');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});
