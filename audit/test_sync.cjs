const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('juicevault/web_assets.py', 'utf8');
const start = source.indexOf('    function createPlaybackClock()');
const end = source.indexOf('    const playbackClock =', start);
const context = vm.createContext({});
vm.runInContext(source.slice(start, end), context);
const clock = vm.runInContext('createPlaybackClock()', context);
const state = {server_timestamp: 1700000000, is_playing: true, is_paused: false,
  track: {position_seconds: 30, duration_seconds: 200, effect_speed: 1}};
clock.stamp(state, 1100);
assert.equal(clock.sample(1700000000, 1000, 1100), true);
assert.ok(Math.abs(clock.position(state, 2100) - 31.05) < 0.0001);
// A huge Date.now offset is irrelevant: the algorithm uses only the monotonic clock.
context.Date = {now: () => -999999999};
assert.ok(Math.abs(clock.position(state, 3100) - 32.05) < 0.0001);
const paused = {...state, is_playing: false, is_paused: true};
assert.equal(clock.position(paused, 90000), 30);
const fast = {...state, track: {...state.track, effect_speed: 1.22}};
assert.ok(Math.abs(clock.position(fast, 2100) - 31.281) < 0.0001);
assert.equal(clock.position(state, 999999), 200);
assert.equal(clock.sample(NaN, 0, 1), false);
assert.equal(clock.sample(1700000000, 0, 5000), false);
const fallback = vm.runInContext('createPlaybackClock()', context);
fallback.stamp(state, 1000);
assert.equal(fallback.position(state, 2000), 31);
assert.equal(clock.sample(1700000001, 2000, 2500), false);
console.log('PASS: monotonic clock, latency estimate, pause, effect speed, bounds and jitter filtering');

// EQ must not undo the sync controller's rate correction on every tick.
const eqStart = source.indexOf('    function smoothAudioParam(');
const eqEnd = source.indexOf('    function armBackgroundMediaSession()', eqStart);
const audio = {dataset: {}, playbackRate: 1};
Object.assign(context, {currentState: {effect: 'none'}, document: {getElementById: () => audio},
  initWebAudio: () => {}, pannerAnimFrame: null, stereoPannerNode: null,
  bassFilterNode: null, subFilterNode: null, delayGainNode: null,
  audioCtx: null, audioSourceNode:null, dryGainNode:null, effectGainNode:null, eqHeadroomNode:null});
vm.runInContext(source.slice(eqStart, eqEnd), context);
vm.runInContext("applyLiveEQ('none')", context);
audio.playbackRate = 1.015;
vm.runInContext("applyLiveEQ('none')", context);
assert.equal(audio.playbackRate, 1.015);
vm.runInContext("applyLiveEQ('nightcore')", context);
assert.equal(audio.playbackRate, 1.22);
console.log('PASS: EQ preserves drift correction and updates on effect changes');

const syncStart = source.indexOf('    function syncLiveAudio(');
const syncEnd = source.indexOf('    // Instant lock on tab re-focus', syncStart);
const ui = {};
Object.assign(context, {
  liveStreamActive: true,
  currentState: {guild:{id:'123'},is_running:true,is_playing:true,effect:'none',track:{id:'track',effect_speed:1}},
  currentLiveTrackId: '123:track', isAudioLoading: false, skipPendingUntil: 0,
  getTrackKey: track => track.id, audioCtx: null, applyLiveEQ: () => {},
  playbackClock: {position: () => 30}, performance: {now: () => 10000},
  Date: {now: () => 10000}, lastAudioSeekTime: 0, lastRateSteerTime: 0,
  aligningStuckStartTime: null, durationSeconds: 200, currentElapsed: 30,
  lastLiveProgressPosition: null, lastLiveProgressAt: 10000,
});
vm.runInContext(source.match(/function getPlaybackIdentity\(state\) \{[\s\S]*?\n    \}/)[0],context);
Object.assign(audio,{currentTime:30.05,paused:false,duration:200,readyState:4,seeking:false});
context.document = {hidden:false,getElementById: id => id === 'liveAudio' ? audio : (ui[id] ||= {})};
vm.runInContext(source.slice(syncStart,syncEnd),context);
vm.runInContext('syncLiveAudio()',context);
assert.equal(audio.playbackRate,1);
audio.currentTime=29.5;
vm.runInContext('syncLiveAudio()',context);
assert.ok(audio.playbackRate>1 && audio.playbackRate<=1.005,'drift correction is bounded to 0.5%');
context.document.hidden=true;
vm.runInContext('syncLiveAudio()',context);
assert.equal(audio.playbackRate,1);
audio.currentTime=25;
vm.runInContext('syncLiveAudio()',context);
assert.equal(audio.currentTime,30);
console.log('PASS: live controller locks small drift, corrects medium drift and seeks large drift');
