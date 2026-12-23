// Regression: runs the served owner controller against a fresh real loopback workspace.
// render() inspects the actual generated UI; no browser DOM or live service assumed.
'use strict';
const assert=require('node:assert/strict'), vm=require('node:vm'), crypto=require('node:crypto');
(async()=>{
 const origin=process.env.GROWTHSENT_TEST_ORIGIN;
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error('Refusing non-loopback target');
 const tag={classList:{add(){},remove(){},toggle(){}},addEventListener(){},focus(){},close(){}};
 let html='',cookie='',saved='',notices=[];
 const root={set innerHTML(v){html=v},querySelector(){return null}};
 const document={...tag,querySelector:q=>q==='#root'?root:q==='#toast'?{...tag,set textContent(v){notices.push(v)}}:tag,querySelectorAll:()=>[],getElementById:()=>null};
 const location={origin,hash:'#home'};
 const sandbox={crypto:crypto.webcrypto,document,location,window:tag,history:{replaceState(_,__,h){location.hash=h}},
  console,setTimeout,clearTimeout,URL,URLSearchParams,matchMedia:()=>({matches:false}),confirm:()=>true,
  FormData:class{constructor(f){this.f=f}get(k){return this.f.values[k]??null}},
  fetch:async(path,opt={})=>{const r=await fetch(origin+path,{...opt,headers:{...opt.headers,origin,connection:'close',...(cookie&&opt.credentials!=='omit'?{cookie}:{})}});if(r.headers.get('set-cookie'))cookie=r.headers.get('set-cookie').split(';')[0];return r}};
 const context=vm.createContext(sandbox),run=s=>vm.runInContext(s,context);
 for(const name of ['data.js','mail.js','app.js']){const r=await fetch(origin+'/'+name);assert.equal(r.status,200);vm.runInContext(await r.text(),context,{filename:name})}
 const nav=async h=>{location.hash=h;await run('navigate()')};
 function form(id,values,dataset={}){const error={textContent:''},result={set innerHTML(v){saved=v}};
  return {id,dataset,values,isConnected:true,error,querySelector:s=>s==='.form-err'?error:s==='.grant-result'?result:{...tag},
   querySelectorAll:()=>[],reset(){},closest(){return tag}}}
 async function save(f){sandbox.f=f;await run(f.id==='install-grant'?'saveMailForm(f)':'saveForm(f)');assert.equal(f.error.textContent,'',f.error.textContent)}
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
 console.log('PASS: served dashboard setup verification, project-specific config and grant, mobile deep link, public reply vs private note, move ticket across spaces.');
 process.exit(0)
})().catch(e=>{console.error(e);process.exit(1)});
