// Regression: runs the served owner controller against a fresh real loopback workspace.
// render() inspects the actual generated UI; no browser DOM or live service assumed.
'use strict';
const assert=require('node:assert/strict'), vm=require('node:vm'), crypto=require('node:crypto');
(async()=>{
 const origin=process.env.GROWTHSENT_TEST_ORIGIN;
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error('Refusing non-loopback target');
 const tag={classList:{add(){},remove(){},toggle(){}},addEventListener(){},focus(){},close(){}};
 let html='',cookie='',saved='',notices=[],requests=[],pending=async()=>{};
 const handlers={input:[],click:[]};
 const root={set innerHTML(v){html=v},querySelector(){return null}};
 const document={...tag,addEventListener:(type,fn)=>handlers[type]?.push(fn),querySelector:q=>q==='#root'?root:q==='#toast'?{...tag,set textContent(v){notices.push(v)}}:tag,querySelectorAll:()=>[],getElementById:()=>null};
 const location={origin,hash:'#home'};
 const sandbox={crypto:crypto.webcrypto,document,location,window:tag,history:{replaceState(_,__,h){location.hash=h}},
  console,setTimeout,clearTimeout,URL,URLSearchParams,matchMedia:()=>({matches:false}),confirm:()=>true,
  FormData:class{constructor(f){this.f=f}get(k){return this.f.values[k]??null}},
  fetch:async(path,opt={})=>{requests.push({path,method:opt.method||"GET"});await pending(path);const r=await fetch(origin+path,{...opt,headers:{...opt.headers,origin,connection:'close',...(cookie&&opt.credentials!=='omit'?{cookie}:{})}});if(r.headers.get('set-cookie'))cookie=r.headers.get('set-cookie').split(';')[0];return r}};
 const context=vm.createContext(sandbox),run=s=>vm.runInContext(s,context);
 for(const name of ['data.js','mail.js','app.js']){const r=await fetch(origin+'/'+name);assert.equal(r.status,200);vm.runInContext(await r.text(),context,{filename:name})}
 const nav=async h=>{location.hash=h;await run('navigate()')};
 function form(id,values,dataset={}){const error={textContent:''},result={set innerHTML(v){saved=v}};
  return {id,dataset,values,isConnected:true,error,querySelector:s=>s==='.form-err'?error:s==='.grant-result'?result:{...tag},
   querySelectorAll:()=>[],reset(){},closest(){return tag}}}
 async function save(f){sandbox.f=f;await run(f.id==='install-grant'?'saveMailForm(f)':'saveForm(f)');assert.equal(f.error.textContent,'',f.error.textContent)}
 async function rejectBlank(f,message,key,draft){sandbox.f=f;const posts=requests.filter(r=>r.method==='POST').length;
  await run('saveForm(f)');assert.equal(f.error.textContent,message);
  assert.equal(requests.filter(r=>r.method==='POST').length,posts);
  assert.equal(run(`drafts.get(${JSON.stringify(key)})`),draft)}
 await nav('#projects');await save(form('login',{email:'ui-check@example.test',password:'isolated-test-pass-2x'}));await nav('#projects');
 await save(form('project-form',{name:'Controller acceptance',origin:'https://omni.example.test'}));
 const p=location.hash.split('/')[1];await nav('#project/'+p+'/setup');
 assert.equal(run('setupState.app_origin'),'https://omni.example.test');
 assert.match(run('setupStatus()'),/Project and website origin match/);
 assert.match(run('mcpConfig()'),new RegExp('/p/'+p));assert.match(run('mcpConfig()'),/https:\/\/omni.example.test/);
 await save(form('install-grant',{fingerprint:'b'.repeat(64),mode:'overlay'}));assert.match(saved,/type="password"/);
 const key=crypto.randomUUID(),recovery=crypto.randomBytes(32).toString('hex');
 const create=await fetch(origin+'/p/'+p+'/api/requests',{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':key,'X-GrowthSent-Recovery':recovery},body:JSON.stringify({name:'Synthetic Visitor',subject:'Controller test',space:'bugs',body:'Testing support.'})});assert.equal(create.status,201);
 const ticket=await create.json(),id=ticket.thread.id;
 const visitor=async()=>await (await fetch(origin+'/p/'+p+'/api/requests/'+id,{headers:{Authorization:'Bearer '+ticket.access_token}})).json();
 await nav('#project/'+p+'/bugs/'+id);assert.equal(run('reading'),true);
 await save(form('reply',{body:'Visible answer'},{mode:'reply'}));
 await save(form('reply',{body:'Internal context'},{mode:'note'}));
 assert.match(run('reader()'),/You · internal note/);assert.match(run('reader()'),/Internal context/);
 let guest=await visitor();assert.ok(guest.messages.some(m=>m.body==='Visible answer'));assert.ok(!guest.messages.some(m=>m.body==='Internal context'));
 await save(form('move-ticket',{space:'billing'}));assert.match(run('listPane()'),/No bug reports/);
 await nav('#project/'+p+'/billing');assert.equal(run('data.id'),id);assert.equal(run('data.space'),'billing');
 const noteKey=run("draftKey(pid,data.id,'note')"),replyKey=run("draftKey(pid,data.id,'reply')");
 const widgetNote=' \t\n ',replyDraft='  \n ',importedNote='\n \t ';
 run(`drafts.set(draftKey(pid,data.id,'note'),${JSON.stringify(widgetNote)})`);
 run("composeModes.set(data.id,'note')");assert.match(run("supportComposer(data,false,'Synthetic Visitor')"),/data-mode="note"/);
 await rejectBlank(form('reply',{body:widgetNote},{mode:'note'}),'Write an internal note before saving.',noteKey,widgetNote);
 run(`drafts.set(draftKey(pid,data.id,'reply'),${JSON.stringify(replyDraft)})`);
 await rejectBlank(form('reply',{body:replyDraft},{mode:'reply'}),'Write a reply before sending.',replyKey,replyDraft);
 run("data.source_kind='email'");
 run(`drafts.set(draftKey(pid,data.id,'note'),${JSON.stringify(importedNote)})`);
 assert.match(run("supportComposer(data,true,'Synthetic Visitor')"),/data-mode="note"/);
 await rejectBlank(form('reply',{body:importedNote},{mode:'note'}),'Write an internal note before saving.',noteKey,importedNote);
 console.log('PASS: served dashboard setup verification, public reply vs private note, blank reply/note validation without POST or draft loss, move ticket across spaces.');

 // Result range: 45 and 81 synthetic conversations seeded by test_dashboard_support_flow.py.
 const click=dataset=>Promise.all(handlers.click.map(fn=>fn({target:{closest:s=>s==='button'?{dataset}:null}})));
 const search=async value=>{for(const fn of handlers.input)fn({target:{id:'search',value}});assert.equal(range(),null);while(run('listBusy'))await new Promise(r=>setTimeout(r,20))};
 const range=()=>{
  const pane=run('listPane()'),found=pane.match(/<span aria-hidden="true">(\d+)–(\d+)<\/span><span class="visually-hidden">Showing conversations (\d+) to (\d+)<\/span>/);
  if(!found){assert.doesNotMatch(pane,/\d–\d|Showing conversations/);return null}
  assert.deepEqual(found.slice(1,3),found.slice(3,5),'visible and screen reader ranges differ');
  const at=pane.indexOf(found[0]),prev=pane.indexOf('data-act="prev"'),next=pane.indexOf('data-act="next"');
  assert.ok(at>pane.indexOf('class="pager"')&&(prev<0||prev<at)&&(next<0||next>at),'range must sit between Previous and Next');
  return found[1]+'–'+found[2]};
 const open=async name=>nav('#project/'+run(`projects.find(p=>p.name===${JSON.stringify(name)}).id`)+'/inbox');
 const setStatus=(ids,status)=>run(`Promise.all(${JSON.stringify(ids)}.map(id=>api(ws(pid)+'/threads/'+id,{method:'PATCH',body:{status:${JSON.stringify(status)}}})))`);
 const ids=()=>JSON.parse(run('JSON.stringify(rows.map(t=>t.id))'));
 const failed=[];
 const check=async(name,fn)=>{pending=async()=>{};await open('Range 45');try{await fn();console.log('ok   range: '+name)}catch(e){failed.push(name);console.log('FAIL range: '+name+' -- '+e.message.split('\n')[0]+' (got '+e.actual+', expected '+e.expected+')')}};
 await check('page 1',async()=>assert.equal(range(),'1–40'));
 await check('page 2',async()=>{await click({act:'next'});assert.equal(range(),'41–45')});
 await check('back to page 1',async()=>{await click({act:'next'});await click({act:'prev'});assert.equal(range(),'1–40')});
 await check('search restarts at 1; short and empty results show none',async()=>{
  await click({act:'next'});await search('Synthetic');assert.equal(range(),'1–40');
  await search('question 45');assert.equal(run('rows.length'),1);assert.equal(range(),null);
  await search('no such text');assert.equal(run('rows.length'),0);assert.equal(range(),null)});
 await check('hidden while loading page 2',async()=>{
  await click({act:'next'});assert.equal(range(),'41–45');
  let release,signal;const gate=new Promise(r=>release=r),seen=new Promise(r=>signal=r);
  pending=async path=>{if(path.includes('/threads?')){signal();await gate}};
  const refresh=click({act:'refresh'});await seen;
  try{assert.match(run('listPane()'),/Loading conversations/);assert.equal(range(),null)}finally{release();await refresh}
  assert.equal(range(),'41–45')});
 await check('hidden on error, back after retry',async()=>{
  await click({act:'next'});assert.equal(range(),'41–45');
  pending=async path=>{if(path.includes('/threads?'))throw Error('synthetic outage')};
  await click({act:'refresh'});assert.match(run('listPane()'),/Cannot reach the workspace/);assert.equal(range(),null);
  pending=async()=>{};await click({act:'refresh'});assert.equal(range(),'41–45')});
 await check('emptied page 3 of 81 falls back to 41–80',async()=>{
  await open('Range 81');await click({act:'next'});await click({act:'next'});assert.equal(range(),'81–81');
  await setStatus(ids(),'closed');await click({act:'refresh'});assert.equal(range(),'41–80')});
 await check('emptied page 2 of 45 leaves one full page, no range',async()=>{
  await click({act:'next'});assert.equal(range(),'41–45');const last=ids();
  await setStatus(last,'closed');await click({act:'refresh'});
  assert.equal(run('offset'),0);assert.equal(run('rows.length'),40);assert.equal(range(),null);await setStatus(last,'open')});
 await check('status change restarts at 1',async()=>{ // last: closes all 45
  const first=ids();await click({act:'next'});await setStatus([...first,...ids()],'closed');
  await click({status:'closed'});assert.equal(range(),'1–40')});
 assert.deepEqual(failed,[],'result range checks failed');
 console.log('PASS: served dashboard setup verification, project-specific config and grant, mobile deep link, public reply vs private note, move ticket across spaces, result range.');
 process.exit(0)
})().catch(e=>{console.error(e);process.exit(1)});
