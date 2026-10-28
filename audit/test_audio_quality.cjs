// Run actual graph/EQ functions with instrumented Web Audio boundaries.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('juicevault/web_assets.py','utf8');const writes=[];const nodes=[];let raf=0,cancelled=0;
function param(value=0){return {value,cancelAndHoldAtTime(){},setTargetAtTime(value,time,seconds){writes.push({value,time,seconds});this.value=value;}}}
class Node {constructor(kind){this.kind=kind;this.edges=[];this.gain=param(1);this.frequency=param();this.Q=param();this.pan=param();this.delayTime=param();nodes.push(this);}connect(node){this.edges.push(node)} }
class Context {
 constructor(){this.state='running';this.currentTime=10;this.destination=new Node('destination')}
 createMediaElementSource(){return new Node('source')}
 createBiquadFilter(){return new Node('filter')}
 createStereoPanner(){return new Node('panner')}
 createDelay(){return new Node('delay')}
 createGain(){return new Node('gain')}
 createDynamicsCompressor(){const n=new Node('compressor');for(const p of ['threshold','knee','ratio','attack','release'])n[p]=param();return n}
 createAnalyser(){const n=new Node('analyser');n.frequencyBinCount=64;return n}
}
const audio={dataset:{},playbackRate:1,preservesPitch:true,volume:0.5};
const slider={value:'0.5',style:{setProperty(){}}};
const ctx=vm.createContext({window:{AudioContext:Context},document:{getElementById:id=>id==='liveAudio'?audio:id==='liveVolumeSlider'?slider:{}},
 Uint8Array,console,audioCtx:null,audioSourceNode:null,bassFilterNode:null,subFilterNode:null,stereoPannerNode:null,
 delayNode:null,delayFeedbackNode:null,delayGainNode:null,delayDampFilter:null,masterGainNode:null,limiterNode:null,
 graphicEqNodes:[],graphicEqInput:null,graphicEqBypass:null,graphicEqOutput:null,graphicEqMeters:[],dryGainNode:null,effectGainNode:null,eqHeadroomNode:null,analyserNode:null,visDataArray:null,pannerAnimFrame:null,
 liveStreamActive:true,currentState:{effect:'none'},localStorage:{setItem(){},getItem(){return null}},
 requestAnimationFrame:()=>++raf,cancelAnimationFrame:()=>cancelled++,performance:{now:()=>10000}});
const start=source.indexOf('    const GRAPHIC_EQ_FREQUENCIES'),end=source.indexOf('    function armBackgroundMediaSession()',start);
vm.runInContext(source.slice(start,end),ctx);
vm.runInContext("applyLiveEQ('none')",ctx);
assert.equal(audio.preservesPitch,false);
assert.equal(audio.volume,1);
assert.ok(ctx.audioSourceNode.edges.includes(ctx.dryGainNode));
assert.ok(ctx.dryGainNode.edges.includes(ctx.graphicEqBypass)&&ctx.graphicEqBypass.edges.includes(ctx.masterGainNode));
assert.ok(!ctx.masterGainNode.edges.includes(ctx.limiterNode),'Flat bypasses the effects limiter');
assert.equal(ctx.dryGainNode.gain.value,1);assert.equal(ctx.effectGainNode.gain.value,0);
let count=writes.length;
for(let i=0;i<100;i++)vm.runInContext("applyLiveEQ('none')",ctx);
assert.equal(writes.length,count,'state updates must not reset EQ parameters');
vm.runInContext("applyLiveEQ('bass')",ctx);
assert.equal(ctx.bassFilterNode.gain.value,7);assert.equal(ctx.subFilterNode.gain.value,3);
assert.ok(ctx.eqHeadroomNode.gain.value<0.32,'boosts reserve headroom before mixing');
assert.equal(ctx.dryGainNode.gain.value,0);assert.equal(ctx.effectGainNode.gain.value,1);
count=writes.length;
for(let i=0;i<100;i++)vm.runInContext("applyLiveEQ('bass')",ctx);
assert.equal(writes.length,count,'bass must not jump to zero and back during each sync tick');
vm.runInContext("applyLiveEQ('8d')",ctx);
const scheduled=raf,stopped=cancelled;count=writes.length;
for(let i=0;i<100;i++)vm.runInContext("applyLiveEQ('8d')",ctx);
assert.equal(raf,scheduled);assert.equal(cancelled,stopped);assert.equal(writes.length,count,'8D panning must not reset every tick');
vm.runInContext("applyLiveEQ('none')",ctx);
assert.equal(ctx.dryGainNode.gain.value,1);assert.equal(ctx.effectGainNode.gain.value,0);
assert.ok(writes.every(w=>w.seconds>0),'effect transitions use ramps');
const volStart=source.indexOf('    function applyVolumeGain('),volEnd=source.indexOf('    function handleVolumeWheel(',volStart);
vm.runInContext(source.slice(volStart,volEnd),ctx);
vm.runInContext('applyVolumeGain(0.5)',ctx);
assert.equal(audio.volume,1);assert.equal(ctx.masterGainNode.gain.value,0.5,'volume uses a single gain stage');
console.log('PASS: Flat bypass, stable EQ, continuous panning, smooth transitions, headroom and single-stage volume');
