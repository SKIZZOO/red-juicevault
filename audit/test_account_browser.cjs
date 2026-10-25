// Browser integration fixtures: no real accounts or upstream requests.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const html = fs.readFileSync(process.argv[2], 'utf8');
(async () => {
 const browser = await chromium.launch({headless:true});
 try {
  const page = await browser.newPage({viewport:{width:1440,height:1000}});
  const errors=[], calls=[];
  let handoffs=0, refreshes=0, failLike=false, requireRefresh=false, linked=false;
  let likes=[{id:'song-1',title:'Synced song',artist:'Fixture'}, {id:'song-2',title:'Second song'}];
  const user={username:'alice',display_name:'Alice',avatar_url:'/cover.svg'};
  page.on('pageerror',e=>errors.push(e.message));
  await page.routeWebSocket('**/ws?**',ws=>{});
  await page.route('**/*',async route=>{
   const req=route.request(), url=new URL(req.url());
   if(url.hostname!=='juicevault.test') return route.abort();
   if(url.pathname==='/') return route.fulfill({contentType:'text/html',body:html});
   let data={ok:true,success:true}, status=200;
   if(url.pathname==='/api/user/auth') {
    const body=req.postDataJSON(); calls.push({path:url.pathname,body});
    if(body.verifier) { handoffs++; data=handoffs===1?{ok:true,pending:true}:{ok:true,user,token:'fixture-access'}; status=handoffs===1?202:200; }
    else if(body.refresh) { refreshes++; data={ok:true,user,token:'fixture-renewed'}; }
    else data={ok:true,user,token:body.token};
   }
   if(url.pathname==='/api/user/playlists') {
    calls.push({path:url.pathname,token:req.headers()['x-juicevault-account-token']});
    if(requireRefresh && req.headers()['x-juicevault-account-token']!=='fixture-renewed') {status=401;data={error:'Expired'};}
    else data={ok:true,likes,playlists:[{id:'list-1',name:'Actual playlist',songCount:300}]};
   }
   if(url.pathname==='/api/user/likes') data={ok:true,likes};
   if(url.pathname==='/api/user/playlist') data={ok:true,songs:Array.from({length:300},(_,i)=>({id:'song-'+i,title:'Song '+i}))};
   if(url.pathname==='/api/user/favorite') {
    const body=req.postDataJSON(); calls.push({path:url.pathname,body});
    if(failLike) {status=503;data={error:'Upstream unavailable'};}
    else {likes=likes.filter(x=>x.id!==body.track.id);if(body.action==='add')likes.unshift(body.track);data={success:true};}
   }
   if(url.pathname==='/api/user/garmin-link') {
    if(req.method()==='POST') {
     const body=req.postDataJSON();calls.push({path:url.pathname,body});
     if(body.disconnect) {linked=false;data={ok:true};} else data={ok:true,code:'12345ABCDE',expires_in:300,command:'4jv linkaccount 12345ABCDE',prefix_required:false};
    } else data={ok:true,members:linked?[{id:'111',name:'Alice Discord'}]:[]};
   }
   if(url.pathname==='/api/voice/command') {
    calls.push({path:url.pathname,token:req.headers()['x-juicevault-account-token'],body:req.postDataJSON()});
    data={ok:true,message:'Command completed.',library_changed:req.postDataJSON().text.includes('song')};
   }
   if(url.pathname==='/api/playback/playfav') {
    calls.push({path:url.pathname,token:req.headers()['x-juicevault-account-token'],body:req.postDataJSON()});
   }
   if(url.pathname==='/api/queue/add') {const body=req.postDataJSON(); calls.push({path:url.pathname,body});data={success:true,added:body.tracks.length};}
   if(url.pathname==='/api/guilds') data={guilds:[]};
   if(url.pathname==='/api/queue') data={requested:[],upcoming:[],history:[]};
   if(url.pathname==='/api/status') data={};
   return route.fulfill({status,contentType:'application/json',body:JSON.stringify(data)});
  });
  await page.addInitScript(()=>{
   localStorage.setItem('jv_token','remote-pairing');
   localStorage.setItem('jv_user',JSON.stringify({username:'fake-cached-user'}));
   localStorage.setItem('jv_username','fake-cached-user');
   localStorage.setItem('jv_likes',JSON.stringify([{id:'old-user-private-song'}]));
   localStorage.setItem('jv_vis_idle_focus','true');
   Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{window.copiedCommand=text;}}});
   window.openedUrls=[]; window.open=(url)=>{window.openedUrls.push(url);return null;};
  });
  await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
  assert.equal(await page.locator('.room-intro').count(),0);
  assert.equal(await page.locator('#authTabPublic').count(),0);
  assert.equal(await page.evaluate(()=>currentJvUser),null);
  await page.evaluate(()=>openUserModal());
  await page.getByRole('button',{name:'Continue with Google',exact:true}).click();
  await page.waitForFunction(()=>currentJvUser?.username==='alice');
  await page.waitForFunction(()=>userLikesCache.length===2);
  const login=await page.evaluate(()=>({url:window.openedUrls[0],likes:userLikesCache,token:localStorage.getItem('jv_account_token')}));
  const verifier=calls.find(x=>x.body?.verifier).body.verifier;
  const authUrl=new URL(login.url);
  assert.equal(authUrl.origin,'https://juicevault.xyz');
  assert.equal(authUrl.searchParams.get('provider'),'google');
  assert.equal(authUrl.searchParams.get('challenge'),createHash('sha256').update(verifier).digest('base64url'));
  assert.ok(!login.url.includes(verifier));
  assert.ok(!login.likes.some(x=>x.id==='old-user-private-song'));
  assert.equal(login.token,'fixture-access');
  requireRefresh=true;
  await page.evaluate(()=>loadJuiceVaultPlaylists(true));
  assert.equal(refreshes,1);
  assert.equal(await page.evaluate(()=>localStorage.getItem('jv_account_token')),'fixture-renewed');
  await page.reload({waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>currentJvUser?.username==='alice' && userLikesCache.length===2);
  assert.ok(calls.some(x=>x.body?.token==='fixture-renewed'), 'restored session must be verified');
  likes=[likes[1]]; // Website removed a like: cached entry must disappear here.
  await page.evaluate(()=>loadJuiceVaultPlaylists(true));
  assert.deepEqual(await page.evaluate(()=>userLikesCache.map(x=>x.id)),['song-2']);
  failLike=true;
  await page.evaluate(()=>removeFavoriteByIndex(0));
  assert.equal(await page.evaluate(()=>userLikesCache.length),1,'failed write must preserve confirmed state');
  failLike=false;
  await page.evaluate(()=>removeFavoriteByIndex(0));
  assert.equal(await page.evaluate(()=>userLikesCache.length),0,'confirmed unlike removes local entry');
  await page.evaluate(()=>playJuiceVaultCustomPlaylist('list-1',false));
  const batches=calls.filter(x=>x.path==='/api/queue/add');
  assert.deepEqual(batches.map(x=>x.body.tracks.length),[250,50]);
  assert.equal(batches[0].body.play_now,true);assert.equal(batches[1].body.play_now,false);
  await page.evaluate(()=>openUserModal());
  assert.equal(await page.locator('#garminLinkCode').isVisible(),false);
  await page.getByRole('button',{name:'Link Discord for Garmin',exact:true}).click();
  await page.waitForFunction(()=>document.getElementById('garminLinkCode').value.includes('12345ABCDE'));
  assert.equal(await page.locator('#garminLinkCode').isVisible(),true);
  assert.equal(await page.locator('#garminLinkCode').inputValue(),'4jv linkaccount 12345ABCDE');
  assert.equal(await page.locator('#garminLinkCode').evaluate(input=>getComputedStyle(input).userSelect),'text');
  await page.getByRole('button',{name:'Copy command',exact:true}).click();
  assert.equal(await page.evaluate(()=>window.copiedCommand),'4jv linkaccount 12345ABCDE');
  // Clipboard permission rejection must leave a working selection fallback.
  await page.evaluate(()=>{
    navigator.clipboard.writeText=async()=>{throw new Error('Permission denied');};
    document.execCommand=command=>{window.fallbackCopy=command;window.copiedCommand=document.activeElement.value;return true;};
  });
  await page.getByRole('button',{name:'Copied',exact:true}).click();
  assert.equal(await page.evaluate(()=>window.fallbackCopy),'copy');
  assert.equal(await page.evaluate(()=>document.getElementById('garminLinkCode').selectionEnd-document.getElementById('garminLinkCode').selectionStart),'4jv linkaccount 12345ABCDE'.length);
  fs.mkdirSync('audit/previews',{recursive:true});
  await page.screenshot({path:'audit/previews/garmin-copy.png',animations:'disabled'});
  await page.locator('#garminLinkPanel').screenshot({path:'audit/previews/garmin-copy-panel.png',animations:'disabled'});
  linked=true; // Discord's verified claim is exercised separately by Python integration tests.
  await page.evaluate(()=>refreshGarminLink());
  assert.ok((await page.locator('#garminLinkStatus').textContent()).includes('Alice Discord'));
  assert.equal(await page.locator('#garminLinkCode').isVisible(),false);
  await page.getByRole('button',{name:'Disconnect Garmin',exact:true}).click();
  await page.waitForFunction(()=>document.getElementById('garminDisconnectBtn').style.display==='none');
  await page.evaluate(()=>{closeUserModal();currentState={track:{id:'voice-song',title:'Voice song'}};executeVoiceCommand('play my favorites')});
  await page.waitForResponse(response=>response.url().includes('/api/voice/command'));
  const voicePlay=calls.find(call=>call.path==='/api/voice/command');
  assert.equal(voicePlay.token,'fixture-renewed');
  assert.equal(voicePlay.body.text,'play my favorites');
  for (const command of ['save this song','save this song','remove this song from favorites']) {
   const done=page.waitForResponse(response=>response.url().includes('/api/voice/command'));
   await page.evaluate(command=>executeVoiceCommand(command),command);await done;
   await page.waitForFunction(()=>!favoriteUpdatePending);
  }
  assert.deepEqual(calls.filter(call=>call.path==='/api/voice/command').slice(-3).map(call=>call.body.text),['save this song','save this song','remove this song from favorites']);
  await page.waitForTimeout(5200);
  assert.equal(await page.locator('body').evaluate(el=>el.classList.contains('vis-idle-focus-active')),false);
  await page.evaluate(()=>logoutUser());
  assert.equal(await page.evaluate(()=>localStorage.getItem('jv_token')),'remote-pairing');
  assert.equal(await page.evaluate(()=>localStorage.getItem('jv_account_token')),null);
  await page.evaluate(()=>openUserModal());
  await page.getByRole('button',{name:'Continue with Discord',exact:true}).click();
  await page.waitForFunction(()=>window.openedUrls.length===1);
  assert.equal(new URL(await page.evaluate(()=>window.openedUrls[0])).searchParams.get('provider'),'discord');
  await page.evaluate(()=>cancelJuiceVaultLogin());
  assert.deepEqual(errors,[]);
  fs.mkdirSync('audit/previews',{recursive:true});
  await page.evaluate(()=>{logoutUser();openUserModal();});
  await page.screenshot({path:'audit/previews/account-login.png',animations:'disabled'});
  console.log('PASS: Google/Discord handoff, verified restoration, token renewal, authoritative likes, failed-write handling, 300-song playback, logout isolation, no idle shrinking, Garmin linking, and account-scoped voice favorites');
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
