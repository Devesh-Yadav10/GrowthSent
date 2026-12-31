// Slash shortcut coverage for the shared keydown handler. Uses a stub DOM, not a browser.
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const listeners=[],fields={};
let active=null,dialog=null,focused=null;
const tag={classList:{add(){},remove(){},toggle(){}},addEventListener(){},setAttribute(){},focus(){},close(){},querySelector(){return null}};
const document={...tag,title:'',get activeElement(){return active},
 addEventListener(type,fn){if(type==='keydown')listeners.push(fn)},
 querySelector:k=>k==='dialog[open]'?dialog:tag,querySelectorAll:()=>[],getElementById:id=>fields[id]||null};
const ctx=vm.createContext({document,window:tag,location:{origin:'http://127.0.0.1',hash:'#home'},history:{replaceState(){}},
 fetch:()=>new Promise(()=>{}),matchMedia:()=>({matches:false}),URL,URLSearchParams,console,setTimeout,clearTimeout});
for(const name of ['data.js','mail.js','app.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,'..','dashboard',name),'utf8'),ctx,{filename:name});

const field=(id,visible=true)=>({focus(){focused=id},getClientRects:()=>visible?[{}]:[]});
const element=(tagName,extra={})=>({tagName,closest:q=>q.split(',').includes(tagName.toLowerCase())?{}:null,...extra});
function press({show={},on=element('BODY'),open=null,key='/',...modifiers}={}){
 for(const id of Object.keys(fields))delete fields[id];
 for(const [id,visible] of Object.entries(show))fields[id]=field(id,visible);
 active=on;dialog=open;focused=null;let prevented=false;
 const event={key,target:on,ctrlKey:false,altKey:false,metaKey:false,defaultPrevented:false,...modifiers,preventDefault(){prevented=true}};
 listeners.forEach(fn=>fn(event));
 return {focused,prevented};
}
const none={focused:null,prevented:false};

assert.deepEqual(press({show:{mq:true}}),{focused:'mq',prevented:true},'Mail');
assert.deepEqual(press({show:{search:true}}),{focused:'search',prevented:true},'Support Desk');
assert.deepEqual(press({show:{mq:false,search:true}}),{focused:'search',prevented:true},'hidden field is skipped');
assert.deepEqual(press(),none,'no search field, such as Outbox');
assert.deepEqual(press({show:{mq:false}}),none,'only a hidden field');
for(const name of ['INPUT','TEXTAREA','SELECT','DIALOG'])assert.deepEqual(press({show:{mq:true},on:element(name)}),none,name);
assert.deepEqual(press({show:{mq:true},on:element('DIV',{isContentEditable:true})}),none,'editable region');
assert.deepEqual(press({show:{mq:true},open:{}}),none,'open dialog');
for(const modifier of ['ctrlKey','altKey','metaKey','defaultPrevented'])assert.deepEqual(press({show:{mq:true},[modifier]:true}),none,modifier);
assert.deepEqual(press({show:{mq:true},key:'a'}),none,'other key');
console.log('Keyboard shortcut checks passed');
