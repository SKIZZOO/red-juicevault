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
 const browser=await chromium.launch({headless:true,args:['--use-fake-ui-for-media-stream','--use-fake-device-for-media-stream']});
 try {
  for(const mobile of [false,true]) {
   const context=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1440,height:1000},permissions:['microphone']});
   const page=await context.newPage(), errors=[], commands=[], uploads=[];let fail=false;
   page.on('pageerror',e=>errors.push(e.message));
   await page.routeWebSocket('**/ws?**',ws=>ws.send(JSON.stringify({type:'state_update',data:state})));
   await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(!['juicevault.test','insecure.test'].includes(url.hostname))return route.abort();
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
    if(['/icon-192.png','/icon-512.png','/favicon.svg'].includes(url.pathname))return route.fulfill({path:'juicevault/assets'+url.pathname});
    if(url.pathname==='/preview-cover.svg')return route.fulfill({contentType:'image/svg+xml',body:cover});
    let data={ok:true};
    if(url.pathname==='/api/status')data.state=state;
    if(url.pathname==='/api/guilds')data.guilds=[state.guild];
    if(url.pathname==='/api/queue')Object.assign(data,{requested:[],upcoming:items,history:[]});
    if(url.pathname==='/api/voice/transcribe'){
     const bytes=req.postDataBuffer();assert.ok(bytes.length>100);assert.match(req.headers()['content-type'],/^audio\/webm/);
     uploads.push(bytes);fs.writeFileSync('audit/previews/browser-mic.webm',bytes);
     return route.fulfill({status:fail?503:200,contentType:'application/json',body:JSON.stringify(fail?{error:'Transcription unavailable'}:{ok:true,text:'pause music'})});
    }
    if(url.pathname==='/api/voice/command'){commands.push(req.postDataJSON().text);data={ok:true,message:'Paused.'};}
    return route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   });
   await page.addInitScript(()=>{
    localStorage.setItem('jv_token','fixture-remote');localStorage.setItem('jv_vis_idle_focus','false');
    window.speechStarts=0;window.micStreams=[];
    class Speech {
     start(){window.speechStarts++;queueMicrotask(()=>this.onstart?.());}
     abort(){queueMicrotask(()=>this.onend?.());}
    }
    window.SpeechRecognition=Speech;
   });
   await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
   await page.waitForFunction(()=>document.getElementById('trackTitle').textContent==='Lucid Dreams');
   await page.evaluate(()=>{switchTab('search');switchTab('settings')});
   await page.waitForTimeout(400);
   assert.equal(await page.locator('#tutorialModal').isVisible(),false,'No automatic tutorial interruption');
   await page.locator('#headerHelpBtn').click();
   await page.selectOption('#guideTopic','garmin');
   assert.equal(await page.locator('#tutModalTitle').textContent(),'Speak to Garmin');
   assert.equal(await page.locator('#tutorialModal [role=dialog]').getAttribute('aria-modal'),'false');
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
   fs.mkdirSync('audit/previews',{recursive:true});
   await page.screenshot({path:`audit/previews/help-${mobile?'mobile':'desktop'}.png`,animations:'disabled'});
   if (process.argv[3]==='docs' && !mobile) await page.screenshot({path:'docs/help-guide.jpg',type:'jpeg',quality:86,animations:'disabled'});
   await page.keyboard.press('Escape');assert.equal(await page.locator('#tutorialModal').isVisible(),false);
   await page.evaluate(()=>switchTab('queue'));
   await page.locator('#voiceCmdBtn').click();
   // Use the real Chromium MediaRecorder and a synthetic microphone, not a recorded fixture response.
   await page.evaluate(()=>{
    window.originalGum=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia=async options=>{const stream=await originalGum(options);micStreams.push(stream);return stream;};
   });
   await page.locator('#assistantRecordBtn').click();
   await page.waitForFunction(()=>document.getElementById('assistantRecordBtn').textContent==='Stop & send');
   await page.waitForTimeout(1000);
   await page.locator('#assistantRecordBtn').click();
   await page.waitForFunction(()=>document.getElementById('assistantReply').textContent==='Paused.');
   assert.deepEqual(commands,['pause music']);assert.equal(uploads.length,1);
   assert.equal(await page.evaluate(()=>micStreams.every(stream=>stream.getTracks().every(track=>track.readyState==='ended'))),true);
   assert.ok((await page.locator('#assistantHeard').textContent()).includes('pause music'));
   await page.screenshot({path:`audit/previews/garmin-mic-${mobile?'mobile':'desktop'}.png`,animations:'disabled'});
   if (process.argv[3]==='docs') await page.screenshot({path:`docs/garmin-${mobile?'mobile':'assistant'}.jpg`,type:'jpeg',quality:86,animations:'disabled'});
   // Closing while recording releases the device and never sends the recording.
   await page.locator('#assistantRecordBtn').click();await page.waitForFunction(()=>!!commandCapture);
   await page.getByRole('button',{name:'Close assistant',exact:true}).click();
   await page.waitForFunction(()=>!commandCapture);
   assert.equal(uploads.length,1);assert.equal(commands.length,1);
   await page.evaluate(()=>openAssistant());
   await page.evaluate(()=>{navigator.mediaDevices.getUserMedia=()=>new Promise(resolve=>{window.resolvePendingMic=resolve;});});
   await page.locator('#assistantRecordBtn').click();await page.waitForFunction(()=>commandCapturePending);
   await page.getByRole('button',{name:'Close assistant',exact:true}).click();
   await page.evaluate(async()=>{const stream=await originalGum({audio:true});micStreams.push(stream);resolvePendingMic(stream);});
   await page.waitForFunction(()=>!commandCapturePending);
   assert.equal(await page.evaluate(()=>micStreams.every(stream=>stream.getTracks().every(track=>track.readyState==='ended'))),true);
   assert.equal(uploads.length,1,'A late microphone permission result must be cancelled');
   await page.evaluate(()=>openAssistant());
   await page.evaluate(()=>{navigator.mediaDevices.getUserMedia=async()=>{throw new DOMException('Denied','NotAllowedError')};});
   await page.locator('#assistantRecordBtn').click();
   await page.waitForFunction(()=>document.getElementById('assistantMicStatus').textContent.includes('permission was denied'));
   assert.equal(await page.locator('#assistantRecordBtn').isEnabled(),true);
   await page.evaluate(()=>{navigator.mediaDevices.getUserMedia=async options=>{const stream=await originalGum(options);micStreams.push(stream);return stream;};});
   await page.locator('#assistantHandsFreeBtn').click();
   await page.waitForFunction(()=>voiceIsListening);
   await page.evaluate(()=>{const result=[{transcript:'Garmin, pause'}];result.isFinal=false;voiceRecognition.onresult({resultIndex:0,results:[result]});});
   assert.equal(commands.length,1,'Interim speech must never execute a command');
   await page.evaluate(()=>{const result=[{transcript:'Garmin, pause'}];result.isFinal=true;voiceRecognition.onresult({resultIndex:0,results:[result]});});
   await page.waitForFunction(()=>!assistantBusy);
   assert.equal(commands.length,2);
   await page.evaluate(()=>voiceRecognition.onerror({error:'network'}));
   await page.waitForTimeout(700);
   assert.equal(await page.evaluate(()=>window.speechStarts),1,'Fatal network errors must not restart endlessly');
   assert.ok((await page.locator('#assistantMicStatus').textContent()).includes('Speak a command'));
   fail=true;await page.locator('#assistantRecordBtn').click();await page.waitForFunction(()=>!!commandCapture);
   await page.waitForTimeout(500);await page.locator('#assistantRecordBtn').click();
   await page.waitForFunction(()=>document.getElementById('assistantMicStatus').textContent.includes('Transcription unavailable'));
   assert.equal(commands.length,2,'A failed transcription must not execute a command');
   if(!mobile) {
    const uploaded=uploads.length;
    await page.goto('http://insecure.test/',{waitUntil:'domcontentloaded'});
    await page.evaluate(()=>openAssistant());await page.locator('#assistantRecordBtn').click();
    assert.ok((await page.locator('#assistantMicStatus').textContent()).includes('requires HTTPS'));
    assert.equal(uploads.length,uploaded);
   }
   assert.deepEqual(errors,[]);
   console.log(`PASS: ${mobile?'mobile':'desktop'} real microphone capture, upload, transcript/command dispatch, permission failure, cancellation/device release, native-service failure, transcription errors, and on-demand guides`);
   await context.close();
  }
 } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});
