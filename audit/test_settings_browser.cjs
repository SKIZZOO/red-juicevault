// Isolated browser tests of the actual settings UI; no upstream calls or real credentials.
const fs=require('node:fs');
const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const html=fs.readFileSync(process.argv[2],'utf8');
(async()=>{
 const browser=await chromium.launch({headless:true});
 try{
  for(const [name,width,height] of [['desktop',1440,1100],['phone',390,844],['small-phone',320,844],['tablet',900,1100]]){
   const page=await browser.newPage({viewport:{width,height},reducedMotion:'reduce'});
   const errors=[],commands=[];
   page.on('pageerror',error=>errors.push(error.message));
   await page.routeWebSocket('**/ws?**',ws=>ws.onMessage(raw=>commands.push(JSON.parse(String(raw)))));
   await page.route('**/*',route=>{
    const url=new URL(route.request().url());
    if(url.hostname!=='juicevault.test')return route.abort();
    return route.fulfill({contentType:url.pathname==='/'?'text/html':'application/json',body:url.pathname==='/'?html:JSON.stringify({ok:true,success:true,guilds:[],requested:[],upcoming:[],history:[],stats:{}})});
   });
   await page.addInitScript(()=>{
    localStorage.setItem('jv_token','fixture-pairing');
    ['settings','library','sounds','search','shortcuts'].forEach(key=>{localStorage.setItem('jv_guide_dismissed_'+key,'true');localStorage.setItem('jv_popup_seen_'+key,'true');});
   });
   await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
   await page.locator(width<860?'#mobileBtnSettings':'.desktop-segment [title=Settings]').click();
   assert.equal(await page.locator('#tab-settings [role=tabpanel]:visible').count(),1);
   assert.equal(await page.locator('#settingsPanel-audio').isVisible(),true);
   if(width<860) assert.equal(await page.locator('#mobileNav').evaluate(nav=>nav.getBoundingClientRect().right<=innerWidth),true,`${name} mobile navigation fits`);
   await page.locator('#settingLatencySelector [data-val=stable]').click();
   await page.locator('#settingVolCurveSelector [data-val=linear]').click();
   await page.locator('label').filter({has:page.locator('#settingSbPreviewToggle')}).click();
   assert.equal(await page.locator('#settingSbPreviewToggle').isChecked(),true);
   await page.getByRole('slider',{name:'Preview volume'}).press('Home');
   assert.equal(await page.locator('#settingSbVolSlider').inputValue(),'0');
   assert.equal(await page.locator('#settingSbVolPct').textContent(),'0%');
   await page.getByRole('tab',{name:'Appearance',exact:true}).click();
   await page.getByRole('button',{name:'Electric Cyan',exact:true}).click();
   await page.locator('#settingCoverShapeSelector [data-val=squircle]').click();
   await page.locator('#settingGlassSelector [data-val=none]').click();
   assert.equal(await page.locator('#settingGlassSelector [data-val=none]').getAttribute('aria-pressed'),'true');
   // Tab navigation must not also send a playback seek or shuffle shortcut.
   await page.getByRole('tab',{name:'Appearance',exact:true}).focus();
   await page.keyboard.press('ArrowRight');
   assert.equal(await page.getByRole('tab',{name:'Account & Garmin',exact:true}).getAttribute('aria-selected'),'true');
   await page.keyboard.press('End');
   assert.equal(await page.locator('#settingsPanel-maintenance').isVisible(),true);
   assert.ok(!commands.some(message=>['seek','shuffle','toggle'].includes(message.action)));
   await page.reload({waitUntil:'domcontentloaded'});
   await page.locator(width<860?'#mobileBtnSettings':'.desktop-segment [title=Settings]').click();
   assert.equal(await page.locator('#settingSbVolSlider').inputValue(),'0','zero-volume preference survives reload');
   assert.equal(await page.locator('#settingLatencySelector [data-val=stable]').getAttribute('aria-pressed'),'true');
   const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('jv_settings')));
   assert.equal(saved.theme,'cyan');assert.equal(saved.coverShape,'squircle');assert.equal(saved.glassBlur,'none');assert.equal(saved.sbPreviewVol,0);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,`${name} settings overflow`);
   fs.mkdirSync('audit/previews',{recursive:true});
   await page.screenshot({path:`audit/previews/settings-${name}.png`,fullPage:true,animations:'disabled'});
   await page.locator('#tab-settings').screenshot({path:`audit/previews/settings-card-${name}.png`,animations:'disabled'});
   await page.getByRole('tab',{name:'Appearance',exact:true}).click();
   assert.equal(await page.locator('#settingsPanel-appearance').isVisible(),true);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,`${name} appearance overflow`);
   await page.getByRole('tab',{name:'Account & Garmin',exact:true}).click();
   await page.getByRole('button',{name:'Manage Garmin link',exact:true}).click();
   assert.equal(await page.getByRole('button',{name:'Continue with Google',exact:true}).isVisible(),true);
   await page.locator('#userSheet .btn-action-sm').click();
   await page.evaluate(()=>localStorage.setItem('jv_account_token','fixture-account'));
   await page.getByRole('tab',{name:'Storage & reset',exact:true}).click();
   await page.getByRole('button',{name:'Reset preferences',exact:true}).click();
   assert.equal(await page.evaluate(()=>localStorage.getItem('jv_token')),'fixture-pairing');
   assert.equal(await page.evaluate(()=>localStorage.getItem('jv_account_token')),'fixture-account');
   assert.equal(await page.evaluate(()=>currentTheme),'purple');
   assert.deepEqual(errors,[],`${name} script errors`);
   console.log(`PASS: ${name} settings navigation, controls, zero-volume persistence, account entry, safe reset and no overflow`);
   await page.close();
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exit(1)});
