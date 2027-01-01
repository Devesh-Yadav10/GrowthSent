// Deterministic guest UI controller checks, not a browser or visual rendering test.
const test=require('node:test'), assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),{webcrypto}=require('node:crypto');
const script=fs.readFileSync(path.join(__dirname,'../growthsent_mcp/widget.html'),'utf8').match(/<script>([\s\S]*?)<\/script>/)[1];
const ID='a'.repeat(32),KEY='S'.repeat(43),CODE='C'.repeat(43);
function harness({hash='',base='http://127.0.0.1:8011',pathname='/p/demo/widget',expansion='http://127.0.0.1:8013',fetch}){
 const els=new Map(), storage=new Map(),calls=[],popup=[];
 function el(id){
  if(els.has(id))return els.get(id);
  const n={value:'',options:[],events:{},hidden:false,dataset:{},style:{},maxLength:{body:8000,reply:8000}[id]||0,append(){},setAttribute(){},focus(){},select(){},reset(){},replaceChildren(...c){this.options=c;},addEventListener(k,f){this.events[k]=f;},click(){return this.events.click?.({preventDefault(){}});}};
  if(id==='createForm')n.reset=()=>{for(const f of['name','subject','body','space'])el(f).value='';};
  els.set(id,n);return n;
 }
 const location={pathname,origin:base,search:'',hash};const window={addEventListener(){},open:()=>({opener:{},location:{replace:s=>popup.push(s)},close(){}})};
 const ctx={window,parent:window,URL,URLSearchParams,Intl,crypto:webcrypto,TextEncoder,fetch:async(u,o)=>{calls.push([u,o]);return fetch(u,o)},location,
  sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
  history:{replaceState:()=>{location.hash=''}},
  document:{getElementById:el,querySelector:()=>({dataset:{expandOrigin:expansion}}),querySelectorAll:()=>[],addEventListener(){},createElement:()=>el(Symbol())}};
 vm.runInNewContext(script,ctx);
 return {el,location,calls,popup};
}
async function wait(f){for(let i=0;i<100;i++){if(f())return;await new Promise(r=>setTimeout(r,10));}assert.fail('controller wait timed out');}
const thread={id:ID,subject:'Test',status:'open',space:'bugs',messages:[]};
const ok=x=>({ok:true,json:async()=>x});
test('guest intake retries carry same operation + independent proof, full-page link never exports durable credential',async()=>{
 let submits=0;
 const x=harness({fetch:(u,o)=>{
  if(u==='api/requests'){if(++submits===1)throw Error('lost');return ok({thread,access_token:KEY});}
  if(u.endsWith('/handoff')){assert.equal(o.headers.Authorization,'Bearer '+KEY);return ok({origin:'http://127.0.0.1:8013',code:CODE});}
  assert.fail(u);
 }});
 for(const id of ['name','subject','body'])x.el(id).value='Test';
 const submit=()=>x.el('createForm').events.submit({preventDefault(){}});
 submit();await wait(()=>x.el('error').textContent==='lost');submit();await wait(()=>x.el('notice').textContent?.startsWith('Message sent'));
 assert.equal(submits,2);
 const first=x.calls[0][1].headers,second=x.calls[1][1].headers;
 assert.equal(first['Idempotency-Key'],second['Idempotency-Key']);assert.equal(first['X-GrowthSent-Recovery'],second['X-GrowthSent-Recovery']);
 assert.notEqual(first['Idempotency-Key'],first['X-GrowthSent-Recovery']);
 assert.ok(!String(x.el('expand').href).includes(KEY));
 x.el('expand').click();await wait(()=>x.popup.length);assert.ok(x.popup[0].includes(CODE)&&!x.popup[0].includes(KEY));
});
test('full-page redemption scrubs handoff before first request',async()=>{
 let seen,dest;
 const calls=[];
 const x=harness({hash:'#id='+ID+'&handoff='+CODE,base:'http://127.0.0.1:8013',pathname:'/',expansion:'',fetch:(u,o)=>{
  calls.push(u);if(u.endsWith('/redeem')){seen=o.body;return ok({access_token:KEY})}
  dest=o.headers.Authorization;return ok(thread);
 }});
 assert.equal(x.location.hash,'');await wait(()=>calls.length===2);assert.equal(JSON.parse(seen).code,CODE);assert.equal(dest,'Bearer '+KEY);
});
test('revoked return link clears stale credentials and permits a new conversation', async()=>{
 const x=harness({hash:'#id='+ID+'&key='+KEY,fetch:()=>({ok:false,status:404})});
 await wait(()=>x.el('unavailable').hidden===false && x.el('error').textContent?.includes('no longer available'));
 assert.equal(x.el('conversation').hidden,true);assert.equal(x.el('resume').value,'');
 x.el('restart').click();assert.equal(x.el('compose').hidden,false);assert.equal(x.el('unavailable').hidden,true);
});
test('an expired one-use handoff has a recovery action rather than an empty page',async()=>{
 const x=harness({hash:'#id='+ID+'&handoff='+CODE,fetch:()=>({ok:false,status:404})});
 await wait(()=>x.el('error').textContent?.includes('one-time link'));
 assert.equal(x.el('unavailable').hidden,false);x.el('restart').click();assert.equal(x.el('compose').hidden,false);
});
test('ambiguous sends require an explicit discard before changing a message',async()=>{
 let attempts=0;
 const x=harness({fetch:()=>{if(++attempts===1)throw Error('offline');return ok({thread,access_token:KEY})}});
 for(const k of ['name','subject','body']) x.el(k).value='first';
 const submit=()=>x.el('createForm').events.submit({preventDefault(){}});
 submit();await wait(()=>x.el('error').textContent==='offline');
 x.el('body').value='different'; submit();await wait(()=>x.el('error').textContent?.includes('unconfirmed'));
 assert.equal(attempts,1);assert.equal(x.el('uncertain').hidden,false);
 x.el('abandon').click();submit();await wait(()=>x.el('notice').textContent?.startsWith('Message sent'));
 assert.equal(attempts,2);assert.equal(x.el('uncertain').hidden,true);
 assert.notEqual(x.calls[0][1].headers['Idempotency-Key'],x.calls[1][1].headers['Idempotency-Key']);
});
test('character counters derive from maxlength, track input and reset',async()=>{
 const html=fs.readFileSync(path.join(__dirname,'../growthsent_mcp/widget.html'),'utf8');
 for(const [area,hint] of[['body','body-count'],['reply','reply-count']]){
  assert.ok(html.includes('id="'+area+'"')&&html.includes('aria-describedby="'+hint+'"')&&html.includes('id="'+hint+'"'));
 }
 const x=harness({fetch:(u,o)=>u==='api/requests'?ok({thread,access_token:KEY}):ok(thread)});
 assert.equal(x.el('body-count').textContent,'0 / 8000');
 assert.equal(x.el('reply-count').textContent,'0 / 8000');
 x.el('body').value='a'.repeat(120);x.el('body').events.input();
 assert.equal(x.el('body-count').textContent,'120 / 8000');
 x.el('reply').value='hello';x.el('reply').events.input();
 assert.equal(x.el('reply-count').textContent,'5 / 8000');
 for(const k of['name','subject','body'])x.el(k).value='Test';
 x.el('createForm').events.submit({preventDefault(){}});
 await wait(()=>x.el('notice').textContent?.startsWith('Message sent'));
 assert.equal(x.el('body-count').textContent,'0 / 8000');
 x.el('reply').value='again';x.el('reply').events.input();
 x.el('replyForm').events.submit({preventDefault(){}});
 await wait(()=>x.el('notice').textContent==='Reply sent.');
 assert.equal(x.el('reply-count').textContent,'0 / 8000');
 x.el('body').value='draft';x.el('body').events.input();
 x.el('newThread').click();x.el('confirmNew').click();
 assert.equal(x.el('body-count').textContent,'0 / 8000');
 assert.equal(x.el('compose').hidden,false);
});

test('a 429 keeps the guest draft and waits for an explicit retry of the same operation', async () => {
  let retry = false;
  const x = harness({fetch: () => retry
    ? ok({thread, access_token: KEY})
    : {ok: false, status: 429}
  });
  const draft = {name: 'Test Visitor', subject: 'Test order', body: 'Can I change the delivery date?'};
  for (const [id, value] of Object.entries(draft)) x.el(id).value = value;
  const submit = () => x.el('createForm').events.submit({preventDefault() {}});

  submit();
  await wait(() => x.el('error').textContent === 'Too many requests. Wait a moment and try again.');
  assert.equal(x.calls.length, 1);
  for (const [id, value] of Object.entries(draft)) assert.equal(x.el(id).value, value);

  retry = true;
  submit();
  await wait(() => x.el('notice').textContent?.startsWith('Message sent'));
  assert.deepEqual(x.calls.map(([url]) => url), ['api/requests', 'api/requests']);
  const [[, first], [, second]] = x.calls;
  assert.equal(second.body, first.body);
  for (const header of ['Idempotency-Key', 'X-GrowthSent-Recovery']) {
    assert.ok(first.headers[header]);
    assert.equal(second.headers[header], first.headers[header]);
  }
});
