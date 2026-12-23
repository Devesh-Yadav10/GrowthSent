// Offline controller test: no AWS requests or credentials.
const assert=require('node:assert/strict'), vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const calls=[],opts={identity_exists:true,verified_for_sending:false,dkim_status:'PENDING',
 region:'ap-south-1',dkim_records:[{name:'abc._domainkey.studio.example.dev',value:'abc.dkim.amazonses.com'}]};
const ctx=vm.createContext({document:{addEventListener(){}},console,Set,URLSearchParams,
 esc:v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
 enc:encodeURIComponent, ws:id=>'/projects/'+id,pid:'alpha',view:'mail',epoch:1,
 awsSetup:false, formError(){},fail(){return false},paint(){},
 FormData:class{constructor(){}get(){return null}},
 api:async (url,request)=>{calls.push({url,request});return {aws:opts}}});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../dashboard/mail.js'),'utf8'),ctx);
(async()=>{
 const d={domain:'studio.example.dev',verified:true};
 assert.equal(vm.runInContext('awsDomainCard({domain:"studio.example.dev",verified:true})',ctx),'');
 ctx.awsSetup=true;
 assert.equal(vm.runInContext('awsDomainCard({domain:"studio.example.dev",verified:false})',ctx),'');
 assert.equal(vm.runInContext('awsDomainCard({domain:"studio.test",verified:true})',ctx),'');
 vm.runInContext('resetMail()',ctx);
 assert.match(vm.runInContext('awsDomainCard({domain:"studio.example.dev",verified:true})',ctx),/Check AWS setup/);
 const button={disabled:false};
 ctx.f={id:'mail-aws-check-studio.example.dev',dataset:{domain:d.domain},isConnected:true,querySelectorAll(){return [button]}};
 await vm.runInContext('saveMailForm(f)',ctx);
 assert.equal(calls[0].url,'/projects/alpha/mail/domains/studio.example.dev/aws-readiness');
 assert.equal(calls[0].request.method,'POST');
 assert.equal(button.disabled,false);
 const html=vm.runInContext('awsDomainCard({domain:"studio.example.dev",verified:true})',ctx);
 assert.match(html,/abc\._domainkey\.studio\.example\.dev/);
 assert.match(html,/Internet delivery is disabled/);
 console.log('PASS: AWS settings control is hidden by default and for unverified/synthetic domains; click invokes scoped readiness API and renders DKIM records.');
})().catch(e=>{console.error(e);process.exitCode=1});
