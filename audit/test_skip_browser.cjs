// Real HTMLAudioElement playback with silent WAV data and simulated Discord state changes.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const html = fs.readFileSync(process.argv[2], 'utf8');
const samples = 8000 * 24;
const wav = Buffer.alloc(44 + samples * 2);
wav.write('RIFF'); wav.writeUInt32LE(wav.length-8,4); wav.write('WAVEfmt ',8);
wav.writeUInt32LE(16,16); wav.writeUInt16LE(1,20); wav.writeUInt16LE(1,22);
wav.writeUInt32LE(8000,24); wav.writeUInt32LE(16000,28);
wav.writeUInt16LE(2,32); wav.writeUInt16LE(16,34); wav.write('data',36); wav.writeUInt32LE(samples*2,40);
let session = 1, started = Date.now(), buffering = false, socket, positionBase = 3;
const requests = [], errors = [];
function snapshot() {
  return {guild:{id:'123',name:'Test room'},voice_channel:'Voice',is_running:true,
    is_playing:!buffering,is_paused:false,is_buffering:buffering,stream_ready:!buffering,
    playback_id:`session-${session}`,server_timestamp:Date.now()/1000,
    track:{id:'same-song',title:'Transition fixture',artist:'Test',length:'0:24',
      duration_seconds:24,position_seconds:buffering?0:positionBase+(Date.now()-started)/1000,effect_speed:1},
    queue_size:1,requested_size:0,volume:60,effect:'none',stats:{}};
}
function sendState() { socket.send(JSON.stringify({type:'state_update',data:snapshot()})); }
(async()=>{
  const browser=await chromium.launch({headless:true});
  try {
    const page=await browser.newPage();
    page.on('pageerror',error=>errors.push(error.message));
    await page.routeWebSocket('**/ws?**',ws=>{
      socket=ws;
      ws.onMessage(raw=>{
        const message=JSON.parse(String(raw));
        if(message.action==='ping') ws.send(JSON.stringify({type:'pong',time:Date.now()/1000,client_time:message.client_time}));
        if(message.action==='skip') {
          positionBase=3;
          const next=++session;
          buffering=true;
          sendState();
          setTimeout(()=>{if(session===next){buffering=false;started=Date.now();sendState()}},800);
        }
        if(message.action==='seek' || message.action==='seek_to') {
          positionBase=Math.max(0,Math.min(23.75,message.action==='seek_to'?message.position:positionBase+(Date.now()-started)/1000+message.delta));
          const next=++session;
          buffering=true;sendState();
          setTimeout(()=>{if(session===next){buffering=false;started=Date.now();sendState()}},200);
        }
        if(message.action==='resync') sendState();
      });
      sendState();
    });
    await page.route('**/*',async route=>{
      const url=new URL(route.request().url());
      if(url.hostname!=='juicevault.test') return route.abort();
      if(url.pathname==='/') return route.fulfill({contentType:'text/html',body:html});
      if(url.pathname==='/api/stream') {
        const playback=url.searchParams.get('p');
        requests.push(playback);
        if(buffering || playback!==`session-${session}`) return route.fulfill({status:503,body:'Audio not ready'});
        const range=route.request().headers()['range'];
        if(range) {
          const match=/bytes=(\d+)-(\d*)/.exec(range);
          const start=Number(match[1]), end=match[2]?Math.min(Number(match[2]),wav.length-1):wav.length-1;
          return route.fulfill({status:206,contentType:'audio/wav',
            headers:{'Accept-Ranges':'bytes','Content-Range':`bytes ${start}-${end}/${wav.length}`},body:wav.subarray(start,end+1)});
        }
        return route.fulfill({contentType:'audio/wav',headers:{'Accept-Ranges':'bytes'},body:wav});
      }
      const payload={success:true,ok:true,state:snapshot(),guild_id:'123',requested:[],upcoming:[],history:[],favorites:[],stats:{}};
      return route.fulfill({contentType:'application/json',body:JSON.stringify(payload)});
    });
    await page.addInitScript(()=>localStorage.setItem('jv_token','fake-test-token'));
    await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
    await page.waitForFunction(()=>document.getElementById('trackTitle').textContent==='Transition fixture');
    await page.locator('#btnListenLive').click();
    await page.waitForFunction(()=>!document.getElementById('liveAudio').paused && document.getElementById('liveAudio').currentTime>3.2);
    await page.evaluate(()=>action('skip'));
    await page.waitForFunction(()=>document.getElementById('liveSyncBadge').textContent==='BUFFERING');
    await page.waitForFunction(()=>{
      const audio=document.getElementById('liveAudio');
      return audio.src.includes('p=session-2') && !audio.paused && audio.currentTime>3.2;
    });
    // Two quick requests exercise cancellation of obsolete loads while the song ID stays constant.
    await page.evaluate(()=>{action('skip');action('skip')});
    await page.waitForFunction(()=>{
      const audio=document.getElementById('liveAudio');
      return audio.src.includes('p=session-4') && !audio.paused && audio.currentTime>3.2;
    });
    const before=requests.length;
    const freshAudio = page.waitForResponse(response=>new URL(response.url()).pathname==='/api/stream');
    await page.locator('#btnResync').click();
    await freshAudio;
    await page.waitForFunction(()=>!document.getElementById('liveAudio').paused && document.getElementById('liveAudio').currentTime>3.2);
    assert.ok(requests.length>before,'Resync must request fresh audio');
    assert.equal(await page.locator('#timeElapsed').textContent().then(t=>t==='0:00'),false);
    await page.getByTitle('Forward 10s',{exact:true}).click();
    await page.waitForFunction(()=>{
      const audio=document.getElementById('liveAudio');
      return audio.src.includes('p=session-5') && !audio.paused && audio.currentTime>13 && audio.currentTime<17;
    });
    await page.getByTitle('Rewind 10s',{exact:true}).click();
    await page.waitForFunction(()=>{
      const audio=document.getElementById('liveAudio');
      return audio.src.includes('p=session-6') && !audio.paused && audio.currentTime>3 && audio.currentTime<7;
    });
    await page.evaluate(()=>action('seek_to',{position:18}));
    await page.waitForFunction(()=>{
      const audio=document.getElementById('liveAudio');
      return audio.src.includes('p=session-7') && !audio.paused && audio.currentTime>=18 && audio.currentTime<21;
    });
    assert.deepEqual(errors,[]);
    console.log('PASS: real browser audio survives skip, repeated-song replay, rapid skips, resync, forward, rewind and absolute seeking');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exit(1)});
