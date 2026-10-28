// Actual Chromium Web Audio filters and UI, without external services.
const fs=require('node:fs'),assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const html=fs.readFileSync(process.argv[2],'utf8');
(async()=>{const browser=await chromium.launch({headless:true});try{
 for(const width of [1440,390,320]){
  const page=await browser.newPage({viewport:{width,height:1000},reducedMotion:'reduce'}),errors=[],commands=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.routeWebSocket('**/ws?**',()=>{});
  await page.route('**/*',route=>{
   const url=new URL(route.request().url());if(url.hostname!=='juicevault.test')return route.abort();
   if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
   if(url.pathname==='/icon-192.png')return route.fulfill({path:'juicevault/assets/icon-192.png'});
   if(url.pathname.startsWith('/api/playback/'))commands.push(url.pathname);
   return route.fulfill({contentType:'application/json',body:JSON.stringify({ok:true,success:true,guilds:[],requested:[],upcoming:[],history:[],stats:{}})});
  });
  await page.addInitScript(()=>localStorage.setItem('jv_token','fixture-controller'));
  await page.goto('https://juicevault.test/',{waitUntil:'domcontentloaded'});
  await page.evaluate(()=>openEqModal());
  assert.equal(await page.locator('#graphicEqBands input[type=range]').count(),10);
  await page.locator('#graphicEqPreset').selectOption('bass');
  assert.equal(await page.locator('#eqBand0').inputValue(),'5');
  await page.locator('#eqBand4').fill('3.5');
  await page.locator('#eqBand4').dispatchEvent('input');await page.locator('#eqBand4').dispatchEvent('change');
  assert.equal(await page.locator('#graphicEqPreset').inputValue(),'custom');
  await page.getByRole('button',{name:'Save custom preset',exact:true}).click();
  assert.equal(await page.locator('#graphicEqPreset').inputValue(),'saved');
  const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('jv_graphic_eq')));
  assert.equal(saved.saved[4],3.5);
  await page.getByRole('button',{name:'Reset to flat',exact:true}).click();
  assert.deepEqual(await page.evaluate(()=>graphicEq.gains),Array(10).fill(0));
  await page.locator('#graphicEqPreset').selectOption('saved');
  assert.equal(await page.locator('#eqBand4').inputValue(),'3.5');
  // Build the real application graph and measure its real filter responses.
  const graph=await page.evaluate(async()=>{
   initWebAudio();await audioCtx.resume();selectGraphicEqPreset('bass');
   await new Promise(resolve=>setTimeout(resolve,200));
   const f=new Float32Array([63,1000]),phase=new Float32Array(2),response=new Float32Array(2),total=[1,1];
   for(const filter of graphicEqNodes){filter.getFrequencyResponse(f,response,phase);total[0]*=response[0];total[1]*=response[1];}
   return {count:graphicEqNodes.length,freqs:graphicEqNodes.map(node=>node.frequency.value),response:total,
    headroom:graphicEqHeadroomDb(),input:graphicEqInput.gain.value,bypass:graphicEqBypass.gain.value,wet:graphicEqOutput.gain.value};
  });
  assert.equal(graph.count,10);assert.deepEqual(graph.freqs,[31.25,62.5,125,250,500,1000,2000,4000,8000,16000]);
  assert.ok(graph.response[0]>graph.response[1]*1.4,'bass response changes on actual browser filters');
  assert.ok(graph.headroom>4&&graph.headroom<10,'response-derived headroom avoids excessive attenuation');
  assert.ok(graph.bypass<.01&&graph.wet>.99);
  await page.locator('.graphic-eq-heading .switch-slider').click();
  await page.waitForFunction(()=>graphicEqBypass.gain.value>.99&&graphicEqOutput.gain.value<.01);
  assert.equal(commands.length,0,'device EQ does not send Discord effects commands');
  await page.locator('#graphicEqPreset').selectOption('rock');
  await page.getByRole('button',{name:'Save custom preset',exact:true}).click();
  if(width===1440)await page.locator('#eqSheet .sheet-panel').screenshot({path:'docs/ten-band-eq.jpg',type:'jpeg',quality:86,animations:'disabled'});
  if(width===390)await page.locator('#eqSheet .sheet-panel').screenshot({path:'docs/ten-band-eq-mobile.jpg',type:'jpeg',quality:86,animations:'disabled'});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
  await page.reload({waitUntil:'domcontentloaded'});await page.evaluate(()=>openEqModal());
  assert.equal(await page.locator('#graphicEqPreset').inputValue(),'saved');
  assert.equal(await page.locator('#eqBand0').inputValue(),'4');
  await page.evaluate(()=>resetAllSettings());
  assert.equal(await page.evaluate(()=>localStorage.getItem('jv_graphic_eq')),null);
  assert.deepEqual(await page.evaluate(()=>graphicEq.gains),Array(10).fill(0));
  assert.deepEqual(errors,[]);await page.close();
  console.log('PASS '+width+': ten real filters, response/headroom, custom/preset/bypass controls, persistence, no Discord writes and no overflow');
 }
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
