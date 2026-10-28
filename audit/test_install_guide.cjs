// Public setup instructions stay usable even when remote-control APIs require auth.
const fs=require('node:fs'),assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const html=fs.readFileSync(process.argv[2],'utf8');
(async()=>{
 const browser=await chromium.launch({headless:true});
 try {
  for(const width of [1440,390,320]) {
   const page=await browser.newPage({viewport:{width,height:1000},reducedMotion:'reduce'}),errors=[];
   page.on('pageerror',error=>errors.push(error.message));
   await page.routeWebSocket('**/ws?**',()=>{});
   await page.route('**/*',route=>{
    const url=new URL(route.request().url());
    if(url.hostname!=='juicevault.test')return route.abort();
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
    if(url.pathname==='/icon-192.png')return route.fulfill({path:'juicevault/assets/icon-192.png'});
    return route.fulfill({status:401,contentType:'application/json',body:'{"error":"Unauthorized"}'});
   });
   await page.addInitScript(()=>{
    window.clipboardFails=false;window.copiedInstall='';
    Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{
     if(window.clipboardFails)throw Error('Permission denied');window.copiedInstall=text;
    }}});
   });
   await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
   const guide=page.locator('#add-bot');assert.equal(await guide.isVisible(),true);
   assert.equal(await guide.getAttribute('open'),null);
   await guide.locator('summary').focus();await page.keyboard.press('Enter');
   assert.notEqual(await guide.getAttribute('open'),null);
   const install=page.getByRole('link',{name:'Full setup on GitHub'});
   assert.equal(await install.getAttribute('href'),'https://github.com/SKIZZOO/red-juicevault#installation--setup');
   assert.match(await guide.textContent(),/bot's command prefix/);
   assert.match(await guide.textContent(),/own Red-DiscordBot/);
   await page.getByRole('button',{name:'Copy install commands',exact:true}).click();
   const copied=await page.evaluate(()=>window.copiedInstall);
   assert.equal(copied.split('\n').length,4);
   assert.ok(copied.includes('[p]repo add juicevault https://github.com/SKIZZOO/red-juicevault'));
   assert.match(await page.locator('#botInstallCopyStatus').textContent(),/Copied/);
   await page.evaluate(()=>{window.clipboardFails=true;});
   await page.getByRole('button',{name:'Copy install commands',exact:true}).click();
   assert.equal(await page.evaluate(()=>getSelection().toString()),copied);
   assert.match(await page.locator('#botInstallCopyStatus').textContent(),/Commands selected/);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false,'overflow at '+width);
   if(width===1440) {
    await page.evaluate(()=>getSelection().removeAllRanges());
    await guide.screenshot({path:'docs/add-bot-setup.jpg',type:'jpeg',quality:86,animations:'disabled'});
   }
   await guide.locator('summary').click();
   await page.locator('footer a[href="#add-bot"]').click();
   assert.notEqual(await guide.getAttribute('open'),null);
   assert.deepEqual(errors,[]);
   await page.close();console.log('PASS '+width+': public installation guide, keyboard disclosure, GitHub links, command copy/fallback, footer entry and responsive layout');
  }
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});
