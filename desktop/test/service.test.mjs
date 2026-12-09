import '../../tests/piper-unit/_sandbox.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const { locateCLI, service, offerable, extensionState } = require('../src/lib/service.cjs');
const token = 'fake-only-token-1234567890';
const url = `http://127.0.0.1:18995/#token=${token}`;

test('CLI priority: explicit override, user CLI, checkout; missing explicit override never falls back', async () => {
  const seen=[];
  const opts={env:{},home:'/test/home',installDir:'/test/piper',platform:'linux',exists:async p=>{seen.push(p);return p.endsWith('scripts/piper.sh');}};
  assert.equal(await locateCLI(opts),'/test/piper/scripts/piper.sh');
  assert.deepEqual(seen,['/test/home/.local/bin/piper','/test/piper/scripts/piper.sh']);
  seen.length=0; assert.equal(await locateCLI({...opts,env:{PIPER_DESKTOP_CLI:'/test/override'}}),null); assert.deepEqual(seen,['/test/override']);
});
const ext=(over={})=>({path:'/projects/acme-tools',label:'Acme tools',api:2,compatible:true,trusted:false,source:'registered',origin_changed:false,...over});
function fake({online=false,cli='/test/piper',fail=false,found=[],declined='{}',api=true,downProbes=2,declineCode=0}={}) {
  const calls=[],requests=[],reads=[]; let up=online,down=0;
  const s=service({port:18995,platform:'linux',locate:async()=>cli,run:async(cmd,args,opts)=>{
    calls.push(args);if(args[1]==='ensure')up=true;
    if(args[1]==='extensions'&&args[2]==='--json')return {code:0,stdout:JSON.stringify(found)};
    if(args[1]==='extensions'&&args[2]==='decline'){
      // the real runner rejects a non-zero exit unless the caller accepts failure
      if(declineCode&&!opts?.acceptFailure)throw Error('sh: setup command exited with code '+declineCode);
      return {code:declineCode,stdout:''};
    }
    return {code:0,stdout:url};
  },fetch:async(full,opts)=>{
    if(!up||fail)throw Error('offline');
    const route=new URL(full).pathname;
    if(route==='/api/state'||route==='/api/ping'){
      if(down>0){down--;if(!down)up=true;throw Error('restarting');}
      return opts.headers?.Authorization ? {ok:true,json:async()=>(route==='/api/ping'?{ok:true,version:1}:{sessions:[],queue:{actions:[]}})} : {status:401,json:async()=>({error:'missing or unknown bearer token'})};
    }
    requests.push([opts.method,route,opts.body?JSON.parse(opts.body):null,opts.headers.Authorization]);
    if(!api)return {ok:false,status:404,json:async()=>({error:'not found'})};
    if(route==='/api/extensions')return {ok:true,status:200,json:async()=>({extensions:found.map(e=>({...e,state:e.trusted?'loaded':'found'})),offer:[],pending:[]})};
    if(route==='/api/restart'){down=downProbes;return {ok:true,status:202,json:async()=>({ok:true,restarting:true})};}
    return {ok:true,status:200,json:async()=>({ok:true,restart:true})};
  },readFile:async file=>{reads.push(file);return file.endsWith('declined-extensions.json')?declined:token;},tokenFile:'/fake/gui-token',declinedFile:'/fake/declined-extensions.json',delay:async()=>{}});
  return {s,calls,requests,reads};
}
test('attaches before considering installation and never ensures an already-running service', async()=>{
  const {s,calls}=fake({online:true,found:[ext()]});assert.equal((await s.start()).state,'attach');assert.deepEqual(calls,[['/test/piper','open','--print']]);
});
test('uses ensure then print URL when offline and a CLI exists',async()=>{
  const {s,calls}=fake();assert.equal((await s.start()).state,'attach');assert.deepEqual(calls.map(c=>c[1]),['extensions','ensure','open']);
});
test('offline start offers a registered, untrusted extension before ensure; no terminal question is needed',async()=>{
  const {s,calls}=fake({found:[ext(),ext({path:'/deep/scan',source:'scan'}),ext({path:'/old',compatible:false})]});
  const r=await s.start();assert.equal(r.state,'offer');assert.deepEqual(r.extensions.map(e=>e.path),['/projects/acme-tools']);
  assert.ok(!calls.some(c=>c[1]==='ensure'));
});
test('no offer when declined, when one is already trusted, or when the core cannot record a decline',async()=>{
  const {origin_changed,...older}=ext();
  for(const opts of [{found:[ext()],declined:JSON.stringify({'/projects/acme-tools':'2026-11-01T00:00:00Z'})},
    {found:[ext(),ext({path:'/other',trusted:true})]},
    {found:[older]}]){
    const {s,calls}=fake(opts);assert.equal((await s.start()).state,'attach');assert.ok(calls.some(c=>c[1]==='ensure'));
  }
  // an unreadable declined file means nothing declined
  assert.equal((await fake({found:[ext()],declined:'not json'}).s.start()).state,'offer');
});
test('the list\'s declined field decides; the declined file is read only for a core without the field',async()=>{
  const no=JSON.stringify({'/projects/acme-tools':'2026-11-01T00:00:00Z'});
  let f=fake({found:[ext({declined:true})]});assert.equal((await f.s.start()).state,'attach');
  assert.ok(!f.reads.some(r=>r.endsWith('declined-extensions.json')));
  // the field wins over a stale file entry
  f=fake({found:[ext({declined:false})],declined:no});assert.equal((await f.s.start()).state,'offer');
  assert.ok(!f.reads.some(r=>r.endsWith('declined-extensions.json')));
  f=fake({found:[ext()],declined:no});assert.equal((await f.s.start()).state,'attach');
  assert.ok(f.reads.some(r=>r.endsWith('declined-extensions.json')));
});
test('a failing extension list still starts the service',async()=>{
  const calls=[];let up=false;
  const s=service({port:18995,platform:'linux',locate:async()=>'/test/piper',run:async(cmd,args)=>{calls.push(args);if(args[1]==='extensions')throw Error('no python');if(args[1]==='ensure')up=true;return {stdout:url};},
    fetch:async()=>{if(!up)throw Error('offline');return {ok:true,json:async()=>({sessions:[]})};},readFile:async()=>token,tokenFile:'/t',delay:async()=>{}});
  assert.equal((await s.start()).state,'attach');assert.deepEqual(calls.map(c=>c[1]),['extensions','ensure','open']);
});
test('a declined offer is recorded by the CLI before ensure, not through the service',async()=>{
  const {s,calls,requests}=fake({found:[ext()]});
  assert.equal(await s.ensure({decline:['/projects/acme-tools','/projects/acme-b']}),url);
  assert.deepEqual(calls.slice(0,3),[['/test/piper','extensions','decline','/projects/acme-tools'],['/test/piper','extensions','decline','/projects/acme-b'],['/test/piper','ensure']]);
  assert.deepEqual(requests,[]);
});
test('a core without the decline command (usage error) records it through the started service instead',async()=>{
  const {s,calls,requests}=fake({found:[ext()],declineCode:2});
  assert.equal(await s.ensure({decline:['/projects/acme-tools']}),url);
  assert.deepEqual(calls.map(c=>c[1]+(c[2]?' '+c[2]:'')),['extensions decline','ensure','open --print']);
  assert.deepEqual(requests,[['POST','/api/extensions/decline',{path:'/projects/acme-tools'},'Bearer '+token]]);
  // an older service without the route either: still attached, nothing thrown
  assert.equal(await fake({api:false,declineCode:2}).s.ensure({decline:['/x']}),url);
  // any other CLI failure: the service still starts, nothing is sent (asked again next time)
  const other=fake({declineCode:1});assert.equal(await other.s.ensure({decline:['/x']}),url);assert.deepEqual(other.requests,[]);
});
test('extensions API: listed when piperd has it, null (CLI) when it does not or is down',async()=>{
  const {s}=fake({online:true,found:[ext({trusted:true})]});
  assert.equal((await s.extensionsAPI()).extensions[0].state,'loaded');
  assert.equal(await fake({online:true,api:false}).s.extensionsAPI(),null);
  assert.equal(await fake().s.extensionsAPI(),null);
  const html=service({port:18995,platform:'linux',locate:async()=>'/c',run:async()=>({stdout:url}),fetch:async(full)=>full.endsWith('/api/state')?{ok:true,json:async()=>({sessions:[]})}:{ok:true,json:async()=>{throw SyntaxError('html');}},readFile:async()=>token,tokenFile:'/t',delay:async()=>{}});
  assert.equal(await html.extensionsAPI(),null);
});
test('trust over the API, then restart waits for the old socket to go and the new one to answer',async()=>{
  const {s,requests}=fake({online:true,found:[ext()],downProbes:3});
  assert.deepEqual(await s.changeExtension('trust','/projects/acme-tools'),{ok:true,restart:true});
  await s.restart();
  assert.deepEqual(requests.map(r=>r[1]),['/api/extensions/trust','/api/restart']);
  assert.ok(await s.probe());
  await assert.rejects(s.changeExtension('approve','/x'),/Unknown/);
});
test('extension states for the window: API state wins, CLI lists are derived',()=>{
  assert.equal(extensionState({state:'failed',compatible:true,trusted:true}),'failed');
  assert.equal(extensionState({compatible:false}),'incompatible');
  assert.equal(extensionState({compatible:true,trusted:true,origin_changed:true}),'origin-changed');
  assert.equal(extensionState({compatible:true,trusted:true}),'loaded');
  assert.equal(extensionState({compatible:true,trusted:false}),'found');
  assert.deepEqual(offerable('nope'),[]);
});
test('first-run wizard is entered only without a service and CLI',async()=>{
  const {s,calls}=fake({cli:null});assert.deepEqual(await s.start(),{state:'wizard'});assert.deepEqual(calls,[]);
});
test('a surviving service without CLI attaches read-only using its existing token',async()=>{
  const {s,calls}=fake({online:true,cli:null});assert.equal((await s.start()).url,url);assert.deepEqual(calls,[]);
});
test('ensure timeout does not stop any service or session',async()=>{
  const {s,calls}=fake({fail:true});await assert.rejects(s.start(),/30 s/);assert.deepEqual(calls.map(c=>c[1]),['extensions','ensure']);
});
// every poll reread the whole state (4.5 MB with ~400 sessions); piperd answers an unchanged one with 304
test('state polling sends the last ETag and reuses the state on 304',async()=>{
  const seen=[];let changed=false;const body={sessions:[{id:'a'}]};
  const s=service({port:18995,platform:'linux',locate:async()=>null,run:async()=>({stdout:''}),readFile:async()=>token,tokenFile:'/t',delay:async()=>{},
    fetch:async(full,opts)=>{seen.push(opts.headers['If-None-Match']||'');
      if(!changed&&opts.headers['If-None-Match']==='"e1"')return {ok:false,status:304,headers:{get:()=>'"e1"'},json:async()=>{throw SyntaxError('no body');}};
      return {ok:true,status:200,headers:{get:k=>k==='ETag'?(changed?'"e2"':'"e1"'):null},json:async()=>changed?{sessions:[]}:body};}});
  assert.deepEqual(await s.state(),body);assert.deepEqual(await s.state(),body);
  changed=true;assert.deepEqual(await s.state(),{sessions:[]});
  assert.deepEqual(seen.slice(-3),['','"e1"','"e1"']);
});
test('state polling authenticates and never puts token in a query string',async()=>{
  const {s}=fake({online:true});assert.deepEqual(await s.state(),{sessions:[],queue:{actions:[]}});
});
