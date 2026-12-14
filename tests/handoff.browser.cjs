// Serve the exact self-contained receipts, including the historical overlap case.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require('playwright-core');
const axe = require('axe-core');
const samples = [
  ['spacers','docs/presentation/checked-cad.zip','No pair exceeded the limit',1],
  ['interference','examples/project-cad-handoff/interference-bundle.zip','Interference recorded',10],
];

async function verify(browser,width,[slug,path,title,pairs]) {
  const page=await browser.newPage({viewport:{width,height:860},reducedMotion:'reduce'});
  const unexpected=[];
  page.on('pageerror',error=>unexpected.push(error.message));
  page.on('request',request=>{if(request.resourceType()!=='document')unexpected.push(request.url());});
  try {
    const response=await page.goto('http://127.0.0.1:8187/'+slug+'.html');
    assert.equal(await response.text(),fs.readFileSync('docs/handoff/'+slug+'.html','utf8'));
    assert.equal(await page.locator('h1').innerText(),title);
    assert.equal(await page.locator('ol li').count(),pairs);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    await page.keyboard.press('Tab');
    const picker=page.locator('#archive');
    assert.equal(await page.locator('#archive:focus').count(),1);
    await page.screenshot({path:`build/screens/${slug}-${width}.png`,fullPage:true});
    await page.evaluate(axe.source);
    const issues=await page.evaluate(async()=>{
      const result=await window.axe.run({runOnly:{
        type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa'],
      }});
      return result.violations.map(v=>[v.id,v.nodes.map(n=>[n.target,n.failureSummary])]);
    });
    assert.deepEqual(issues,[]);
    const state=value=>page.locator('#match[data-state="'+value+'"]').waitFor();
    await picker.setInputFiles(path);
    await state('pass');
    const bytes=fs.readFileSync(path);
    bytes[67]^=1;
    await picker.setInputFiles({name:'mismatch.zip',mimeType:'application/zip',buffer:bytes});
    await state('error');
    assert.match(await page.locator('#match').innerText(),/Different SHA-256/);
    await picker.setInputFiles(path);
    await state('pass');
    assert.deepEqual(unexpected,[]);
  } catch(error) {
    await page.screenshot({path:`build/screens/failure-${slug}-${width}.png`,fullPage:true});
    throw error;
  } finally {await page.close();}
}

(async()=>{
  fs.mkdirSync('build/screens',{recursive:true});
  const browser=await chromium.launch({channel:'chrome'});
  try {for(const width of [320,390,768,1440])for(const sample of samples)await verify(browser,width,sample);}
  finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
