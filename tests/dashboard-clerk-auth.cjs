/* Test the optional dashboard bridge with a synthetic Clerk SDK, no network. */
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm'), path=require('node:path');
const dir=path.join(__dirname,'..','dashboard');
(async()=>{
 const actions={},tag={classList:{add(){},remove(){},toggle(){}},addEventListener(){},setAttribute(){},focus(){},close(){}};
 let html='',notices=[],requests=[];
 const root={...tag,set innerHTML(v){html=v},get innerHTML(){return html},querySelector:()=>null};
 const doc={...tag,querySelector:q=>q==='#root'?root:q==='#toast'?{...tag,set textContent(v){notices.push(v)}}:tag,
   querySelectorAll:()=>[],getElementById:()=>null,addEventListener:(n,f)=>{actions[n]=f}};
 const location={origin:'https://dashboard.example.test',pathname:'/',hash:'#home'};
 const sandbox={crypto:require('node:crypto').webcrypto, document:doc, URL,URLSearchParams,location,
  history:{replaceState(a,b,h){location.hash=h}},window:{...tag},console,setTimeout,clearTimeout,
  matchMedia:()=>({matches:false}),fetch:async(url,opt)=>{
   requests.push([url,opt]);
   if(url.endsWith('/auth-config'))return {ok:true,json:async()=>({mode:'clerk'})};
   if(opt.headers.Authorization!=='Bearer fixture-only')return {ok:false,status:401,json:async()=>({detail:'Sign in'})};
   return {ok:true,json:async()=>url.endsWith('/me')?{user:{id:'1',email:'fixture@example.test'},capabilities:{mail:true}}:{projects:[]}};
  }};
 const ctx=vm.createContext(sandbox),run=s=>vm.runInContext(s,ctx);
 for(const f of ['data.js','mail.js','app.js'])vm.runInContext(fs.readFileSync(path.join(dir,f),'utf8'),ctx,{filename:f});
 location.hash='#projects';await run('navigate()');
 assert.match(html,/must be configured/);assert.doesNotMatch(html,/name="password"/);
 let signedOut=0;
 sandbox.window.Clerk={loaded:true,session:null,signOut:async()=>{signedOut++;sandbox.window.Clerk.session=null}};
 await run('navigate()');assert.match(html,/Continue with Clerk/);
 sandbox.window.Clerk.session={getToken:async()=>'fixture-only'};
 await run('navigate()');assert.match(html,/No projects yet/);
 assert(requests.some(([url,opt])=>url.endsWith('/projects')&&opt.headers.Authorization==='Bearer fixture-only'));
 await run('signout({disabled:false,isConnected:true})');assert.equal(signedOut,1);
 assert(!requests.some(([url])=>url.endsWith('/login')||url.endsWith('/logout')));
 delete sandbox.window.Clerk;
 const scripts=[];
 sandbox.atob=(s)=>Buffer.from(s,'base64').toString('ascii');
 doc.createElement=()=>({setAttribute(k,v){this[k]=v},remove(){}});
 doc.head={appendChild(script){
   scripts.push(script);
   if(script.src.includes('/clerk-js@6/'))sandbox.window.Clerk={loaded:false,load:async()=>{sandbox.window.Clerk.loaded=true},session:null};
   queueMicrotask(()=>script.onload());
 }};
 const publicKey='pk_live_'+Buffer.from('clerk.example.test$').toString('base64');
 await run('loadClerkClient('+JSON.stringify({publishable_key:publicKey,frontend_api:'https://clerk.example.test'})+')');
 assert.equal(scripts.length,2);
 assert.equal(scripts[1]['data-clerk-publishable-key'],publicKey);
 assert(scripts.every(s=>s.src.startsWith('https://clerk.example.test/npm/')));
 assert(sandbox.window.Clerk.loaded);
 console.log('PASS: Clerk bootstrap and session states with a synthetic local SDK.');
})().catch(e=>{console.error(e);process.exitCode=1});
