// Real loopback HTTP, real cookie session, served JS controller. Not a visual/browser test.
const assert=require('node:assert/strict'),vm=require('node:vm'),{spawnSync}=require('node:child_process');
const {webcrypto}=require('node:crypto');
(async()=>{
const origin=process.env.GROWTHSENT_TEST_ORIGIN,dataDir=process.env.GROWTHSENT_TEST_DATA;
if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||!dataDir) throw new Error('Use tests/run-dashboard-ui.py with an isolated local fixture');
const hard=process.env.GROWTHSENT_BASELINE_UI!=='1',tag={classList:{add(){},remove(){},toggle(){}},addEventListener(){},setAttribute(){},focus(){},close(){}};
let html='',cookie='',notices=[];const changed=[];
const root={...tag,set innerHTML(v){html=v},get innerHTML(){return html},querySelector(){return null}};
const document={...tag,title:'',addEventListener:(type,fn)=>{if(type==='change')changed.push(fn)},querySelector:k=>k==='#root'?root:k==='#toast'?{...tag,set textContent(v){notices.push(v)}}:tag,querySelectorAll:()=>[],getElementById:()=>null};
const location={origin,hash:'#home'},history={replaceState(a,b,h){location.hash=h}};
async function via(p,o={}){const r=await fetch(origin+p,{...o,headers:{...o.headers,origin,connection:'close',...(cookie?{cookie}:{})}});const set=r.headers.get('set-cookie');if(set)cookie=set.split(';')[0];return r}
const sandbox={document,URL,URLSearchParams,location,history,window:tag,console,setTimeout,clearTimeout,crypto:webcrypto,confirm:()=>true,matchMedia:()=>({matches:false}),FormData:class{constructor(f){this.data=f.values}get(n){return this.data[n]??null}},fetch:via};
sandbox.TextDecoder=TextDecoder;
const run=src=>vm.runInContext(src,ctx),ctx=vm.createContext(sandbox);
for(const name of ['data.js','mail.js','app.js']){const r=await via('/'+name);assert.equal(r.status,200);vm.runInContext(await r.text(),ctx,{filename:name})}
const form=(id,values,extra={})=>{const error={textContent:''};return {id,values,dataset:{},isConnected:true,elements:{files:{files:[]}},error,reset(){},closest(){return tag},querySelector(q){return q==='.form-err'?error:{...tag}},querySelectorAll(){return []},...extra}};
async function save(f,value){sandbox.f=f;await run(f.id.startsWith('mail-')||f.id==='install-grant'?'saveMailForm(f,'+JSON.stringify({value})+')':'saveForm(f)');assert.equal(f.error.textContent,'',f.error.textContent)}
async function nav(h){location.hash=h;await run('navigate()')}
async function act(k,extra={}){sandbox.button={...tag,isConnected:true,dataset:{mailAct:k,...extra}};await run('mailAction(button)')}
function python(...args){const proc=spawnSync(process.env.GROWTHSENT_TEST_PYTHON||'python',args,{encoding:'utf8'});assert.equal(proc.status,0,proc.stderr)}
await nav('#projects');await save(form('login',{email:'mail-ui@example.test',password:'Synthetic-only mail UI fixture'}));await nav('#projects');
await save(form('project-form',{name:'Mail UI test',origin:''}));const first=location.hash.split('/')[1],url='#project/'+first+'/mail/',server='/api/workspace/projects/'+first+'/mail';
await nav('#projects');assert.match(html,/Open Support Desk/);assert.match(html,/Open Mail/);assert.doesNotMatch(html,/<aside/);
await nav(url+'inbox');assert.match(html,/Nothing in Inbox yet/);assert.match(html,/Set up a mailbox/);await nav(url+'settings');
await save(form('mail-domain',{domain:'studio.test'}));assert.match(html,/Pending local verification/);const challenge=run('mail.domains[0].txt_value');
python('-m','growthsent_workspace.main','--data',dataDir,'verify-test-mail-domain',first,'studio.test',challenge);await act('refresh');assert.match(html,/Verified locally/);const dnsCard=run("domainCard({id:'synthetic',domain:'example.com',status:'pending',txt_name:'_growthsent.example.com',txt_value:'growthsent-verify=synthetic'})");assert.match(dnsCard,/aria-label="Copy TXT name"/);assert.match(dnsCard,/aria-label="Copy TXT value"/);assert.match(dnsCard,/data-copy-text="_growthsent\.example\.com"/);assert.match(dnsCard,/data-copy-text="growthsent-verify=synthetic"/);sandbox.copied=[];sandbox.navigator={clipboard:{writeText:async t=>{sandbox.copied.push(t)}}};await act('copy-dns',{copyText:'_growthsent.example.com'});await act('copy-dns',{copyText:'growthsent-verify=synthetic'});assert.deepEqual(sandbox.copied,['_growthsent.example.com','growthsent-verify=synthetic']);assert.match(notices.at(-1),/Copied to clipboard/);sandbox.navigator={clipboard:{writeText:async()=>{throw new Error('denied')}}};await act('copy-dns',{copyText:'synthetic'});assert.match(notices.at(-1),/Copy failed/);
await save(form('mail-box',{address:'owner@studio.test'}));await save(form('mail-alias',{address:'bugs@studio.test',target:'owner@studio.test'}));assert.match(html,/bugs@studio.test/);
if(hard){
 await nav('#project/'+first+'/setup');assert.match(html,/Approve an installer plan/);
 const result={innerHTML:''},grant=form('install-grant',{mode:'overlay',fingerprint:'a'.repeat(64)});
 const originalQuery=grant.querySelector;grant.querySelector=q=>q==='.grant-result'?result:originalQuery(q);
 await save(grant);assert.match(result.innerHTML,/One-use grant/);assert.match(result.innerHTML,/GROWTHSENT_INSTALL_GRANT_FILE/);
}
const seed='import smtplib,sys; from email.message import EmailMessage; m=EmailMessage(); m["From"]="guest@fixture.test"; m["To"]="bugs@studio.test"; m["Subject"]="Synthetic customer note"; m.set_content("Synthetic request for support."); m.add_attachment(b"fixture bytes",maintype="application",subtype="octet-stream",filename="receipt.txt");\nwith smtplib.SMTP("127.0.0.1",int(sys.argv[1]),local_hostname="ui.test") as s: s.send_message(m)';
python('-c',seed,process.env.GROWTHSENT_TEST_SMTP);
await nav(url+'inbox');await save(form('mail-search',{q:'customer'}));const mid=run('mail.rows[0].id');await act('',{mailId:mid});assert.match(html,/SENDER UNVERIFIED/);assert.match(html,/Synthetic request for support/);assert.match(html,/receipt.txt/);assert.equal(await (await via(server+'/messages/'+mid+'/attachments/0')).text(),'fixture bytes');
await act('flag');assert.match(html,/>Unstar</);await act('read');assert.match(html,/Mark unread/);
await save(form('mail-ticket',{space:'bugs'}));await nav(location.hash);if(hard){assert.match(run('reader()'),/Internal note/);await save(form('reply',{body:'Investigating locally'}));assert.match(run('reader()'),/Investigating locally/);assert.doesNotMatch(run('reader()'),/Send reply/);assert.equal((await (await via(server+'/outbox')).json()).deliveries.length,0)}
await nav(url+'inbox');await act('',{mailId:mid});await act('move');await nav(url+'archive');await act('',{mailId:mid});await act('trash');await nav(url+'trash');await act('',{mailId:mid});await act('restore');await nav(url+'inbox');assert.equal(run('mail.rows[0].id'),mid);assert.match(html,/Unread only/);assert.match(html,/Starred only/);await save(form('mail-search',{starred:'on'}));assert.equal(run('mail.rows.length'),1);await save(form('mail-search',{unread:'on'}));assert.equal(run('mail.rows.length'),0);await save(form('mail-search',{}));assert.equal(run('mail.rows[0].id'),mid);
const composeValues={from_address:'owner@studio.test',to:'guest@fixture.test',subject:'Draft subject',body:'Draft text'};
await save(form('mail-compose',composeValues,{dataset:{mode:'new'}}),'draft');await nav(url+'drafts');const draft=run('mail.rows[0].id');await act('',{mailId:draft});assert.match(html,/Draft subject/);
const source=run('mail.detail');await save(form('mail-compose',{...composeValues,body:'Updated draft'},{_original:source,dataset:{mode:'edit'}}),'draft');await act('',{mailId:draft});assert.match(html,/Updated draft/);await act('send-draft');await nav(url+'outbox');assert.equal(run('mail.rows.length'),1);await act('',{mailId:run('mail.rows[0].id')});assert.match(html,/Queued/);await act('cancel-send');assert.match(html,/Cancelled/);
await nav(url+'inbox');const direct=form('mail-compose',{...composeValues,subject:'Capture me'},{dataset:{mode:'new'}});await save(direct,'send');await nav(url+'outbox');assert.equal(run('mail.rows.length'),2);
python('-m','growthsent_workspace.mail_outbound','--data-dir',dataDir,'--limit','10');await act('refresh');assert.match(html,/Accepted locally/);await nav(url+'sent');assert.match(html,/Capture me/);
if(process.env.GROWTHSENT_TEST_PRO_MAIL==='1'){
 const check=async(f,intent)=>{await save(f,intent);assert.equal(f.error.textContent,'')};
 const own='owner@studio.test',alias='bugs@studio.test',external='guest@fixture.test';
 await nav(url+'organize');assert.match(html,/Mail tools/);await check(form('mail-tool-edit',{name:'QA Guest',email:external},{dataset:{kind:'contacts',key:''}}));
 assert.match(html,/QA Guest/);await check(form('mail-contact-search',{q:'QA Guest'}));assert.match(html,/guest@fixture.test/);
 const csv=new Blob(['name,email\nExisting,guest@fixture.test\n"<QA>, Guest",new@fixture.test\nBad,broken']);
 const preview=()=>check(form('mail-contact-preview',{csv}));
 await preview();assert.match(html,/1 of 3 ready/);assert.match(html,/Duplicate/);assert.match(html,/Invalid/);
 assert.match(html,/&lt;QA&gt;/);assert.doesNotMatch(html,/<QA>/);
 await act('cancel-import');assert.doesNotMatch(html,/Confirm import/);
 await preview();assert.match(html,/1 of 3 ready/);
 await check(form('mail-contact-import',{}));assert.match(html,/Added 1 of 1 confirmed contacts/);
 assert.equal(run('mail.tools.contacts.length'),2);
 await preview();assert.doesNotMatch(html,/Confirm import/);await act('cancel-import');
 await act('',{toolTab:'templates'});await check(form('mail-tool-edit',{name:'Grant follow-up',subject:'Clarification',body:'Here are the details.'},{dataset:{kind:'templates',key:''}}));assert.match(html,/Grant follow-up/);
 await act('',{toolTab:'signatures'});await check(form('mail-tool-edit',{address:alias,text:'Best, Studio'},{dataset:{kind:'signatures',key:''}}));assert.match(html,/Best, Studio/);
 await act('',{toolTab:'labels'});await check(form('mail-tool-edit',{name:'Grants'},{dataset:{kind:'labels',key:''}}));const lid=run('mail.tools.labels[0].id');assert.match(html,/Grants/);
 await nav(url+'settings');assert.match(html,/Project storage/);
 await nav(url+'inbox');await check(form('mail-search',{scope:'all',subject:'Synthetic customer',has_attachments:'on'}));assert.equal(run('mail.rows.length'),1);
 sandbox.mid=mid;run('mail.selected.add(mid);paint()');assert.match(html,/1 selected/);await check(form('mail-bulk',{action:'add_label:'+lid}));assert.match(html,/1 of 1 updated/);
 sandbox.lid=lid;await run("mail.labelId=lid;mail.q='';mail.advanced={};fetchMailList()");assert.equal(run('mail.rows[0].id'),mid);assert.match(html,/Labeled mail/);
 await act('',{mailId:mid});await act('thread');assert.match(html,/Conversation/);assert.equal(run('mail.thread.rows[0].id'),mid);
 const incoming=run('mail.detail'),seed=run("composeSeed('reply-all',{...mail.detail,to:['bugs@studio.test','colleague@fixture.test'],cc:['owner@studio.test','team@fixture.test','COLLEAGUE@fixture.test'],bcc:['private@fixture.test']},mail)");
 assert.equal(seed.from,alias);assert.deepEqual([...seed.to],[external,'colleague@fixture.test']);assert.deepEqual([...seed.cc],['team@fixture.test']);assert.deepEqual([...seed.bcc],[]);
 const follow=run("composeSeed('forward',{...mail.detail,bcc:['private@fixture.test']},mail)");assert.deepEqual([...follow.to],[]);assert.doesNotMatch(follow.body,/private@fixture.test/);assert.match(follow.body,/Forwarded message/);
 const reply=form('mail-compose',{from_address:alias,to:external,cc:'colleague@fixture.test',subject:seed.subject,body:'Follow-up for this conversation.'},{dataset:{mode:'reply-all'},_original:incoming});
 await check(reply,'send');await nav(url+'outbox');python('-m','growthsent_workspace.mail_outbound','--data-dir',dataDir,'--limit','10');await nav(url+'inbox');await act('',{mailId:mid});await act('thread');assert.equal(run('mail.thread.rows.length'),2);
 const outgoing=run("mail.thread.rows.find(x=>x.direction==='outbound').id");await act('',{mailId:outgoing});assert.match(html,/Follow-up for this conversation/);
 const fwd=form('mail-compose',{from_address:own,to:'new@fixture.test',subject:follow.subject,body:follow.body},{dataset:{mode:'forward'},_original:incoming});await check(fwd,'send');await nav(url+'outbox');python('-m','growthsent_workspace.mail_outbound','--data-dir',dataDir,'--limit','10');await nav(url+'sent');
 const fid=run("mail.rows.find(x=>x.subject.startsWith('Fwd:')).id");await act('',{mailId:fid});assert.notEqual(run('mail.detail.thread_id'),incoming.thread_id);console.log('PASS: pro mail controller with real API: contacts, templates, signatures, label bulk/filter, project quota, advanced search, threaded reply-all and independent forward.');
}
await nav(url+'settings');await act('',{disableAlias:'bugs@studio.test'});assert.equal(run('mail.aliases.length'),0);
await nav('#projects');await save(form('project-form',{name:'Other project',origin:''}));const second=location.hash.split('/')[1];
await nav('#project/'+second+'/mail/inbox');assert.match(html,/Nothing in Inbox yet/);assert.doesNotMatch(html,/customer note/);
// Visible page range: 45 synthetic messages make one full page of 40 and a short last page of 5.
await nav('#projects');await save(form('project-form',{name:'Paged mail',origin:''}));const paged=location.hash.split('/')[1],pages='#project/'+paged+'/mail/';
const fill=`import sys
from growthsent_workspace.mail_store import MailStore
from growthsent_workspace.mail_inbound import ingest
from growthsent_workspace.mail_productivity import ProductivityStore
store,pid,box=MailStore(sys.argv[1]),sys.argv[2],"owner@paged.test"
store.verify_domain(pid,"paged.test",store.create_domain(pid,"paged.test")["txt_value"]);store.create_mailbox(pid,box)
for n in range(1,46):
    ingest(store,rcpt_to=[box],envelope_from="guest@fixture.test",raw=f"From: guest@fixture.test\\r\\nTo: {box}\\r\\nSubject: Paged note {n:02}\\r\\n\\r\\nMade-up text.".encode(),delivery_id=f"paged-{n}")
tools=ProductivityStore(store);label=tools.save(pid,"labels",{"name":"Paged label"})["id"]
tools.bulk(pid,[m["id"] for m in store.list_messages(pid,limit=100)],"add_label",label)`;
python('-c',fill,dataDir,paged);
const range=()=>{const pager=html.match(/<nav class="pager".*?<\/nav>/)?.[0]||'',m=pager.match(/<span aria-hidden="true">(\d+–\d+)<\/span><span class="visually-hidden">Showing items (\d+) to (\d+)<\/span>/);
 if(!m){assert.doesNotMatch(html,/\d–\d|Showing items/);return null}
 assert.equal(m[1],m[2]+'–'+m[3]);assert.doesNotMatch(pager,/ of |total/i);return m[1]};
const change=async(id,value)=>{for(const fn of changed)fn({target:{id,value,dataset:{}}});while(run('mail.busy'))await new Promise(r=>setTimeout(r,10))};
await nav(pages+'inbox');assert.equal(range(),'1–40');
await act('next');assert.equal(run('mail.rows.length'),5);assert.equal(range(),'41–45');
await act('prev');assert.equal(range(),'1–40');
// Loading: the old range leaves the screen at once, and a repaint while waiting does not bring back a wrong one.
let release,asked,removed=0;const gate=new Promise(r=>release=r),waiting=new Promise(r=>asked=r),noQuery=root.querySelector;
root.querySelector=q=>q==='.pager-range'?{remove(){removed++}}:null;sandbox.fetch=async(p,o)=>{if(p.includes('/messages?')){asked();await gate}return via(p,o)};
const loading=act('next');await waiting;assert.equal(removed,1);run('paint()');assert.match(html,/aria-busy="true"/);assert.equal(range(),null);
release();await loading;root.querySelector=noQuery;assert.equal(range(),'41–45');
// Error: page 1 rows are still on screen but the offset already moved, so a range here would be a lie.
await act('prev');sandbox.fetch=async(p,o)=>{if(p.includes('/messages?'))throw Error('synthetic outage');return via(p,o)};
await act('next');assert.match(html,/Cannot reach the workspace/);assert.equal(run('mail.rows.length'),40);assert.equal(range(),null);
sandbox.fetch=via;await act('refresh');assert.equal(range(),'41–45');
// Filters and folders start again at 1; empty and single-page results have no range.
await save(form('mail-search',{q:'Paged'}));assert.equal(range(),'1–40');await act('next');assert.equal(range(),'41–45');
await save(form('mail-search',{q:'no such text'}));assert.match(html,/No messages match this search/);assert.equal(range(),null);
await save(form('mail-search',{q:'Paged note 07'}));assert.equal(run('mail.rows.length'),1);assert.equal(range(),null);
await save(form('mail-search',{}));await act('next');await change('mbox-filter','owner@paged.test');assert.equal(range(),'1–40');
await act('next');await change('mail-label-filter',run('mail.tools.labels[0].id'));assert.match(html,/Labeled mail/);assert.equal(range(),'1–40');await act('next');assert.equal(range(),'41–45');
await nav(pages+'archive');assert.match(html,/Nothing in Archive yet/);assert.equal(range(),null);await nav(pages+'inbox');assert.equal(range(),'1–40');
// Emptying the last page leaves Previous but no range.
await act('next');run('mail.rows.forEach(m=>mail.selected.add(m.id))');await save(form('mail-bulk',{action:'archive'}));assert.equal(run('mail.rows.length'),0);assert.match(html,/data-mail-act="prev"/);assert.equal(range(),null);
await run("signout({isConnected:true})");await nav(url+'inbox');assert.match(html,/Sign in/);assert.doesNotMatch(html,/Synthetic customer note/);
console.log('PASS: served violet dashboard controller + real authenticated HTTP + loopback SMTP, domain challenge/CLI verification, mailbox/alias, received attachment, folder/search/flags, email-to-ticket'+(hard?' and private note':'')+', edit draft, queue/cancel/capture, visible page range, projects and signout');process.exit(0)
})().catch(e=>{console.error(e);process.exit(1)});
