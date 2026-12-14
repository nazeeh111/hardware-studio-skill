import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

for(const [slug,source] of [
  ['spacers','docs/presentation/checked-cad.zip'],
  ['interference','examples/project-cad-handoff/interference-bundle.zip'],
]) test(slug+' receipt compares exact ZIP bytes and ignores older reads',async()=>{
  const file=readFileSync(source);
  const html=readFileSync('docs/handoff/'+slug+'.html','utf8');
  let select;
  const nodes={
    archive:{
      dataset:{size:html.match(/data-size="(\d+)"/)[1]}, files:[],
      addEventListener(name,callback){assert.equal(name,'change'); select=callback;},
    },
    match:{dataset:{}},
    'archive-sha':{textContent:html.match(/id="archive-sha">([a-f0-9]+)</)[1]},
  };
  vm.runInNewContext(html.split('<script>')[1].split('</script>')[0],{
    document:{getElementById:id=>nodes[id]},crypto:webcrypto,
  });
  const choose=entry=>{nodes.archive.files=[entry];return select();};
  const state=()=>nodes.match.dataset.state;
  const mismatch=Buffer.from(file);
  mismatch[0]^=1;
  await choose(new Blob([file]));
  assert.equal(state(),'pass');
  await choose(new Blob([mismatch]));
  assert.equal(state(),'error');
  assert.match(nodes.match.textContent,/Different SHA-256/);
  let resolve;
  const pending=choose({size:file.length,arrayBuffer:()=>new Promise(done=>{resolve=done;})});
  await choose(new Blob([]));
  assert.equal(state(),'error');
  resolve(await new Blob([file]).arrayBuffer());
  await pending;
  assert.equal(state(),'error');
  assert.match(nodes.match.textContent,/Different size/);
  await choose(new Blob([file]));
  assert.equal(state(),'pass');
});
