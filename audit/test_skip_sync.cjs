// Reproduce skip/replay transitions and manual resync using the real browser functions.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[2] || 'juicevault/web_assets.py', 'utf8');
function declaration(name, next) {
  const start = source.indexOf(`    function ${name}(`);
  const asyncStart = source.indexOf(`    async function ${name}(`);
  const pos = start >= 0 ? start : asyncStart;
  assert.ok(pos >= 0, `${name} declaration exists`);
  const end = source.indexOf(next, pos);
  assert.ok(end > pos);
  return source.slice(pos, end);
}
const nodes = {};
const classList = {add(){},remove(){},contains(){return false}};
const audio = {
  src:'', paused:true, currentTime:0, duration:120, readyState:4, seeking:false, ended:false,
  playbackRate:1, dataset:{}, loads:0,
  pause(){this.paused=true}, play(){this.paused=false;return Promise.resolve()},
  load(){this.loads++}, removeAttribute(name){if(name==='src')this.src=''},
};
let now = 10000;
let responseState;
let failResync = false;
const toasts = [];
const ctx = vm.createContext({
  document:{hidden:false,getElementById:id => id==='liveAudio' ? audio : (nodes[id] ||= {classList,style:{}})},
  performance:{now:()=>now}, Date:{now:()=>now}, console,
  navigator:{},
  armBackgroundMediaSession(){},
  setTimeout:()=>1, clearTimeout(){},
  currentState:null, currentGuildId:'1', currentTrackKey:'song',
  currentQueueData:{requested:[],upcoming:[]}, liveStreamActive:true,
  currentLiveTrackId:null, liveAudioGeneration:0, isAudioLoading:false,
  lastLiveProgressPosition:null, lastLiveProgressAt:now,
  skipPendingUntil:0, skipPendingTrackId:null,
  waitingDebounceTimer:null,audioRetryTimer:null,lastAudioSeekTime:0,lastRateSteerTime:0,
  aligningStuckStartTime:null,lastAligningRecoveryTime:0,
  audioCtx:null,currentElapsed:0,durationSeconds:120,token:'fake-token',
  applyLiveEQ(){}, updateScrubberUI(){}, showToast:msg=>toasts.push(msg),
  playbackClock:{position:state=>state.track.position_seconds,sample(){}},
  ws:{readyState:1,send(){}},WebSocket:{OPEN:1},connectWS(){},
  apiQuery:()=>'',apiHeaders:()=>({}),localStorage:{setItem(){}},
  applyState:state=>{ctx.currentState=state},
  fetch:async()=>({ok:!failResync,status:failResync?503:200,json:async()=>({state:responseState})}),
});
for(const [name,next] of [
  ['getTrackKey','    function getPlaybackIdentity'],
  ['getPlaybackIdentity','    function escapeHtml'],
  ['setLiveBuffering','    function resetLiveAudio'],
  ['resetLiveAudio','    function syncLiveAudio'],
  ['syncLiveAudio','    // Instant lock on tab re-focus'],
  ['action','    let liveStreamActive'],
  ['triggerManualResync','    let selectedQueueItem'],
]) vm.runInContext(declaration(name,next),ctx);

function state(session, buffering=false, position=0) {
  return {guild:{id:'1'},playback_id:session,is_running:true,is_playing:!buffering,
    is_paused:false,is_buffering:buffering,stream_ready:!buffering,effect:'none',
    server_timestamp:now/1000,track:{id:'song',title:'Same song',effect_speed:1,position_seconds:position,duration_seconds:120}};
}
(async()=>{
  ctx.currentState=state('first',false,45);
  vm.runInContext('syncLiveAudio()',ctx);
  assert.ok(audio.src.includes('p=first'));
  const obsoleteReady=audio.onloadedmetadata;
  audio.onloadedmetadata();
  assert.equal(audio.currentTime,45);
  assert.equal(audio.paused,false);

  await vm.runInContext("action('skip')",ctx);
  const afterSkipLoads=audio.loads;
  assert.equal(audio.src,'');
  ctx.currentState=state('first',true);
  vm.runInContext('syncLiveAudio()',ctx);
  assert.equal(audio.loads,afterSkipLoads);
  assert.equal(audio.paused,true);
  assert.equal(nodes.liveSyncBadge.innerText,'BUFFERING');

  // Replaying the SAME song gets a fresh session and must bypass the old-song guard.
  ctx.currentState=state('second',false,2);
  vm.runInContext('syncLiveAudio()',ctx);
  assert.ok(audio.src.includes('p=second'));
  obsoleteReady();
  assert.equal(audio.paused,true);
  audio.onloadedmetadata();
  assert.equal(audio.currentTime,2);
  assert.equal(audio.paused,false);

  // A frozen media element cannot continue displaying "In sync".
  now+=100;
  vm.runInContext('syncLiveAudio()',ctx);
  now+=1700;
  vm.runInContext('syncLiveAudio()',ctx);
  assert.equal(nodes.liveSyncBadge.innerText,'BUFFERING');

  const beforeResync=audio.loads;
  responseState=state('second',false,7);
  await vm.runInContext('triggerManualResync()',ctx);
  assert.ok(audio.loads>beforeResync,'Resync recreates the audio request even for the same song');
  assert.equal(ctx.skipPendingUntil,0);
  audio.onloadedmetadata();
  assert.equal(audio.currentTime,7);
  failResync=true;
  await vm.runInContext('triggerManualResync()',ctx);
  assert.equal(toasts.at(-1),'Resync failed; check the connection');
  console.log('PASS: skip/replay session changes, obsolete callbacks, stalled audio and real resync reload');
})().catch(error=>{console.error(error);process.exit(1)});
