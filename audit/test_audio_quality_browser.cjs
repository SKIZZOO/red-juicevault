// Render the real Flat signal through Chromium's media element and Web Audio graph.
const fs=require('node:fs');const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const html=fs.readFileSync(process.argv[2],'utf8');
const rate=48000, count=rate*16, wav=Buffer.alloc(44+count*2);
wav.write('RIFF');wav.writeUInt32LE(wav.length-8,4);wav.write('WAVEfmt ',8);wav.writeUInt32LE(16,16);
wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);wav.writeUInt32LE(rate,24);wav.writeUInt32LE(rate*2,28);
wav.writeUInt16LE(2,32);wav.writeUInt16LE(16,34);wav.write('data',36);wav.writeUInt32LE(count*2,40);
for(let i=0;i<count;i++)wav.writeInt16LE(Math.round(Math.sin(i*2*Math.PI*440/rate)*0.25*32767),44+i*2);
let started=Date.now();
function state(){return {guild:{id:'123',name:'Audio fixture'},is_running:true,is_playing:true,is_paused:false,
 is_buffering:false,stream_ready:true,playback_id:'quality-session',server_timestamp:Date.now()/1000,effect:'none',
 track:{id:'tone',title:'Clean audio fixture',length:'0:16',duration_seconds:16,position_seconds:1+(Date.now()-started)/1000,effect_speed:1},stats:{}}}
(async()=>{const browser=await chromium.launch({headless:true});try{
 const page=await browser.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.routeWebSocket('**/ws?**',ws=>{ws.send(JSON.stringify({type:'state_update',data:state()}));});
 await page.route('**/*',route=>{
  const url=new URL(route.request().url());if(url.hostname!=='juicevault.test')return route.abort();
  if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
  if(url.pathname==='/api/stream')return route.fulfill({contentType:'audio/wav',body:wav,headers:{'Accept-Ranges':'bytes'}});
  return route.fulfill({contentType:'application/json',body:JSON.stringify({ok:true,success:true,state:state(),guilds:[],requested:[],upcoming:[],history:[],stats:{}})});
 });
 await page.addInitScript(()=>localStorage.setItem('jv_token','fixture-only'));
 await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
 await page.waitForFunction(()=>currentState?.track?.id==='tone');
 await page.locator('#btnListenLive').click();
 await page.waitForFunction(()=>audioCtx?.state==='running'&&!document.getElementById('liveAudio').paused&&document.getElementById('liveAudio').currentTime>1.2);
 const measurements=await page.evaluate(async()=>{
  const code=`class Meter extends AudioWorkletProcessor {
   constructor(){super();this.last=null;this.peak=0;this.step=0;this.sum=0;this.count=0;}
   process(inputs,outputs){const data=inputs[0]?.[0];if(data){for(const x of data){
    if(this.last!==null)this.step=Math.max(this.step,Math.abs(x-this.last));this.last=x;
    this.peak=Math.max(this.peak,Math.abs(x));this.sum+=x*x;this.count++;
   }if(this.count>=sampleRate/4){this.port.postMessage({peak:this.peak,step:this.step,rms:Math.sqrt(this.sum/this.count)});this.peak=0;this.step=0;this.sum=0;this.count=0;}}
   return true;}
  } registerProcessor('quality-meter',Meter);`;
  const url=URL.createObjectURL(new Blob([code],{type:'application/javascript'}));
  await audioCtx.audioWorklet.addModule(url);URL.revokeObjectURL(url);
  const meter=new AudioWorkletNode(audioCtx,'quality-meter');const measured=[];
  meter.port.onmessage=event=>measured.push(event.data);
  analyserNode.connect(meter);meter.connect(audioCtx.destination);
  const audio=document.getElementById('liveAudio');
  for(let i=0;i<24;i++){
   currentState.track.position_seconds=audio.currentTime+0.4;
   currentState.server_timestamp=Date.now()/1000;
   playbackClock.stamp(currentState,performance.now());syncLiveAudio();
   await new Promise(resolve=>setTimeout(resolve,150));
  }
  const result={measured,preservesPitch:audio.preservesPitch,rate:audio.playbackRate};
  meter.disconnect();analyserNode.disconnect(meter);
  return result;
 });
 assert.equal(measurements.preservesPitch,false,'Flat sync must avoid pitch time-stretching');
 assert.ok(measurements.rate>=0.995&&measurements.rate<=1.005,'clock correction remains bounded');
 assert.ok(measurements.measured.length>=5,'must measure actual rendered audio');
 const active=measurements.measured.filter(m=>m.rms>0.005);
 assert.ok(active.length>=5,'test must include audible samples');
 assert.ok(active.every(m=>m.peak<0.4),'Flat gain does not clip the fixture');
 assert.ok(active.every(m=>m.step<0.035),`unexpected waveform discontinuity: ${Math.max(...active.map(m=>m.step))}`);
 assert.deepEqual(errors,[]);
 console.log(`PASS: actual Chromium Flat audio stays continuous during sync correction (${active.length} blocks; max step ${Math.max(...active.map(m=>m.step)).toFixed(5)})`);
}finally{await browser.close()}})().catch(e=>{console.error(e);process.exit(1)});
