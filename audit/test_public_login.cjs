// Homepage login without any private controller token; playback stays unpaired.
const fs=require('node:fs'),assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const html=fs.readFileSync(process.argv[2],'utf8');
(async()=>{const browser=await chromium.launch({headless:true});try{
 const page=await browser.newPage(),errors=[];let authCalls=0;
 page.on('pageerror',e=>errors.push(e.message));
 await page.routeWebSocket('**/ws?**',()=>{});
 await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url());if(url.hostname!=='juicevault.test')return route.abort();
  if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
  let status=200,data={ok:true,success:true};
  if(url.pathname==='/api/user/auth'){
   assert.equal(url.searchParams.get('token'),'');authCalls++;
   const body=req.postDataJSON();
   assert.ok(body.verifier || body.login==='alice');
   data={ok:true,user:{username:'alice',display_name:'Alice'},token:'verified-account'};
  }else if(url.pathname==='/api/user/playlists'){
   assert.equal(req.headers()['x-juicevault-account-token'],'verified-account');
   data={ok:true,likes:[{id:'one',title:'Account song'}],playlists:[]};
  }else if(url.pathname==='/api/user/garmin-link')data={ok:true,members:[]};
  else if(url.pathname.startsWith('/api/')&&!url.pathname.startsWith('/api/user/')){status=401;data={error:'Unauthorized'};}
  return route.fulfill({status,contentType:'application/json',body:JSON.stringify(data)});
 });
 await page.addInitScript(()=>{window.open=()=>null;});
 await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
 await page.evaluate(()=>openUserModal());
 await page.getByRole('button',{name:'Continue with Discord',exact:true}).click();
 await page.waitForFunction(()=>currentJvUser?.username==='alice'&&userLikesCache.length===1);
 assert.equal(await page.evaluate(()=>localStorage.getItem('jv_token')),null);
 let error=await page.evaluate(async()=>{try{await accountFetch('/api/playback/playfav',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});}catch(e){return e.message;}});
 assert.match(error,/fresh Remote link/);assert.equal(authCalls,1,'controller denial must not refresh the account');
 assert.equal(await page.evaluate(()=>currentJvUser.username),'alice');
 await page.evaluate(()=>{logoutUser();openUserModal();});
 await page.locator('#userLoginForm details summary').click();
 await page.locator('#jvAuthLoginInput').fill('alice');await page.locator('#jvAuthPassInput').fill('fixture-password');
 await page.getByRole('button',{name:'Sign in',exact:true}).click();
 await page.waitForFunction(()=>currentJvUser?.username==='alice');
 assert.equal(authCalls,2);assert.deepEqual(errors,[]);
 console.log('PASS: homepage Discord/password sign-in with no controller credential, verified library sync, and clear playback-pairing feedback without account refresh loops');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
