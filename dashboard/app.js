"use strict";
const paths={
 logo:'<rect x="3" y="4" width="18" height="14" rx="4"/><path d="M7 18v3l4-3m-4-7 5 3 5-3"/>',
 inbox:'<path d="M4 4h16l2 11v5H2v-5L4 4Z"/><path d="M2 14h6l2 3h4l2-3h6"/>',
 apps:'<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
 billing:'<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M2 10h20m-15 5h3"/>',
 privacy:'<path d="M12 22s7-3 7-10V5l-7-3-7 3v7c0 7 7 10 7 10Z"/><path d="m9 12 2 2 4-4"/>',
 bugs:'<rect x="6" y="7" width="12" height="14" rx="6"/><path d="m8 4 2 3m6-3-2 3m-2 4v6M3 12h3m12 0h3M4 19l3-2m13 2-3-2"/>',
 search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/>',
 menu:'<path d="M4 6h16M4 12h16M4 18h16"/>', close:'<path d="m6 6 12 12M18 6 6 18"/>',
 star:'<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-2.9-5.6 2.9 1.1-6.2L3 9.6l6.2-.9L12 3Z"/>',
 check:'<path d="m5 12 4 4L19 6"/>', plus:'<path d="M12 5v14M5 12h14"/>',
 back:'<path d="m14 6-6 6 6 6"/>', globe:'<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
 chat:'<path d="M21 11a8 8 0 0 1-8 8H6l-4 3V11a9 9 0 0 1 9-9h1a9 9 0 0 1 9 9Z"/><path d="M7 10h9M7 14h5"/>',
 code:'<path d="m8 6-6 6 6 6m8-12 6 6-6 6m-2-15-4 18"/>',
 info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>',
 dots:'<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
 clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'
};
const icon=(id,size=19)=>'<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+(paths[id]||paths.inbox)+'</svg>';
const esc=(v='')=>String(v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

const root=document.querySelector('#root');
const keys=['inbox','apps','billing','privacy','bugs'];
const enc=encodeURIComponent;
const brand=(href='#home')=>'<a class="brand" href="'+href+'"><span class="mark">'+icon('logo',19)+'</span>GrowthSent<span class="brand-dot">.</span></a>';
function landing(){

return '<div class="landing"><header class="site-header"><div class="site-wrap mast">'+brand()+'<nav aria-label="Website"><button class="textbtn" data-act="features">How it works</button><a class="button small dark" href="#projects">Founder workspace</a></nav></div></header><main id="main"><section class="hero site-wrap"><div class="hero-copy"><div class="kicker"><span></span> SUPPORT FOR SMALL SOFTWARE TEAMS</div><h1>A place for<br>every request<span>.</span></h1><p>Bug reports, billing questions, and privacy requests. Give customers one place to ask and yourself one inbox to answer.</p><div class="hero-actions"><a class="button primary" href="#projects">Open your workspace</a><button class="button plain" data-act="features">'+icon('chat',18)+' How it works</button></div><p class="hero-note">'+icon('check',16)+' Private conversations <i></i> No visitor account required</p></div><div class="hero-visual"><div class="hero-grid"></div><div class="browser"><div class="browser-top"><span class="traffic"><i></i><i></i><i></i></span><span>GrowthSent / inbox</span><span>Preview</span></div><div class="mini"><div class="mini-side"><div class="mini-brand">'+icon('logo',17)+' GrowthSent</div><small>SPACES</small>'+keys.map(k=>'<span class="mini-space '+(k==='inbox'?'chosen':'')+'">'+icon(k,15)+' '+DATA[k].label+'</span>').join('')+'</div><div class="mini-list"><h2>Inbox</h2><p>Across all spaces</p>'+'<div class="mini-empty">'+icon('inbox',22)+'<strong>No conversations yet</strong><small>New requests appear here.</small></div>'+'</div></div></div><div class="visual-foot"><span>'+icon('inbox',17)+' ONE INBOX</span><span>FIVE VIEWS</span></div></div></section><section class="features site-wrap" id="features"><div class="feature-head"><div class="kicker">THE SUPPORT FLOW</div><h2>From report to reply.</h2><p>Keep the conversation with the request, whether it came from an app, a form, or a dedicated support page.</p></div><div class="feature-grid">'+[['chat','One small widget','Put a support button in your app so customers can ask without leaving the page.'],['apps','A space for each request','Keep product questions, bugs, billing, and privacy conversations together without mixing them up.'],['inbox','An inbox, not a help desk','See what’s new, open the thread, and write a reply. No live-chat shift required.']].map(([i,t,d])=>'<article><span class="feature-icon">'+icon(i,22)+'</span><h3>'+t+'</h3><p>'+d+'</p></article>').join('')+'</div></section><section class="callout site-wrap"><div><div class="kicker">FOUNDER WORKSPACE</div><h2>Take a look inside.</h2></div><a class="button primary" href="#projects">Open your workspace</a></section></main><footer class="site-wrap footer">'+brand()+'<span>Private support conversations · No email delivery</span></footer></div>';
}
// Private owner data lives on the server. Only transient view state lives here.
const API='/api/workspace', pageSize=40;
let mailEnabled=true, searchMode="local", awsSetup=false, founderAuthMode=null, clerkConfigured=false;
let user=null, projects=[], view='home', pid='', space='inbox', selected='', data=null, rows=[];
let status='open', query='', offset=0, hasMore=false, drawer=false, reading=false;
let epoch=0, listRun=0, detailRun=0, searchTimer=0, toastTimer=0, lastProject='', projectQuery='';
let setupState=null,setupRun=0;
const composeModes=new Map(),drafts=new Map();
const draftKey=(projectId,threadId,mode)=>JSON.stringify([projectId,threadId,mode]);
const liveHost=()=>new URL(location.origin).protocol==='https:';
let listBusy=false, detailBusy=false, listError='', detailError='', projectError='';
const project=()=>projects.find(p=>p.id===pid);
const ws=id=>'/projects/'+enc(id);
const dest=(id,s='inbox')=>'#project/'+enc(id)+'/'+s;
const install=id=>location.origin+'/p/'+enc(id);
const go=hash=>{if(location.hash!==hash)location.hash=hash;else navigate()};
const label=s=>DATA[s]?.label||(s==='general'?'General':'Support');
const cls=s=>keys.includes(s)?s:'inbox';
const who=n=>n||'Visitor';
const initials=name=>who(name).trim().split(/\s+/).slice(0,2).map(x=>Array.from(x)[0]||'').join('').toUpperCase();
function when(s){const d=new Date(s);return Number.isNaN(+d)?'':new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'}).format(d)}
function badge(s){return '<span class="badge '+cls(s)+'">'+esc(label(s))+'</span>'}
function notify(msg){const node=document.querySelector('#toast');node.textContent=msg;node.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>node.classList.remove('show'),4000)}
let clerkBootstrap;
async function loadClerkClient(cfg){
 if(window.Clerk?.loaded)return;
 if(!cfg.publishable_key)return; // Existing operator-managed SDK mode
 const prefix=cfg.publishable_key.match(/^pk_(?:live|test)_([A-Za-z0-9+/=]+)$/);
 let host;try{const decoded=atob(prefix[1]);if(!decoded.endsWith('$'))throw Error();host=decoded.slice(0,-1)}catch{throw new Error('Invalid Clerk sign-in configuration.')}
 if(!/^[a-z0-9.-]+$/.test(host)||cfg.frontend_api!=='https://'+host)throw new Error('Invalid Clerk sign-in domain.');
 if(!clerkBootstrap){
  const loadScript=(src,key)=>new Promise((resolve,reject)=>{
   const script=document.createElement('script');script.src=src;script.crossOrigin='anonymous';
   if(key)script.setAttribute('data-clerk-publishable-key',key);
   const timer=setTimeout(()=>{script.remove();reject(new Error('Clerk sign-in timed out.'))},15000);
   script.onload=()=>{clearTimeout(timer);resolve()};script.onerror=()=>{clearTimeout(timer);script.remove();reject(new Error('Could not load Clerk sign-in.'))};
   document.head.appendChild(script);
  });
  clerkBootstrap=(async()=>{
   await loadScript(cfg.frontend_api+'/npm/@clerk/ui@1/dist/ui.browser.js');
   await loadScript(cfg.frontend_api+'/npm/@clerk/clerk-js@6/dist/clerk.browser.js',cfg.publishable_key);
   if(!window.Clerk)throw new Error('Clerk sign-in is unavailable.');
   await window.Clerk.load({ui:{ClerkUI:window.__internal_ClerkUICtor},signInFallbackRedirectUrl:location.origin+'/#projects',signUpFallbackRedirectUrl:location.origin+'/#projects'});
  })().catch(e=>{clerkBootstrap=null;throw e});
 }
 await clerkBootstrap;
}
async function api(path,{method='GET',body,headers={}}={}){
 const options={method,credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json',...headers}};
 if(founderAuthMode==='clerk' && path!=='/auth-config' && window.Clerk?.session){
  const token=await window.Clerk.session.getToken();
  if(token)options.headers.Authorization='Bearer '+token;
 }
 if(body!==undefined){options.headers['Content-Type']='application/json';options.body=JSON.stringify(body)}
 let r;try{r=await fetch(API+path,options)}catch{throw new Error('Cannot reach the workspace. Check your connection and try again.')}
 let d;try{d=await r.json()}catch{d={}}
 if(!r.ok){const e=new Error(typeof d.detail==='string'?d.detail:'Workspace request failed ('+r.status+').');e.status=r.status;throw e}
 return d
}
function resetBox(){resetMail();setupRun++;setupState=null;composeModes.clear();drafts.clear();supportWrite=null;clearTimeout(searchTimer);listRun++;detailRun++;pid='';selected='';data=null;rows=[];query='';projectQuery='';offset=0;status='open';hasMore=false;drawer=false;reading=false;listBusy=false;detailBusy=false;listError=detailError=projectError=''}
function fail(e){if(e.status===401){logoutLocal();return true}return false}
function logoutLocal(){if(clerkConfigured&&founderAuthMode==='clerk'){location.assign('/sign-in.html');return}++epoch;resetBox();document.querySelectorAll('dialog[open]').forEach(d=>d.close());user=null;projects=[];lastProject='';view='login';paint();if(location.hash!=='#login')history.replaceState(null,'','#login')}
function topBar(actions=''){return '<header class="project-top"><div class="project-top-inner">'+brand()+'<nav aria-label="Workspace navigation">'+actions+'</nav></div></header>'}
function block(title,body){return '<div class="project-shell">'+topBar()+'<main class="setup projects-page" id="main"><div class="kicker">GROWTHSENT WORKSPACE</div><h1>'+esc(title)+'</h1>'+body+'</main></div>'}
function loginPage(){if(founderAuthMode==='clerk')return block('Founder sign-in',window.Clerk?.loaded?'<p>Continue with your workspace’s Clerk account.</p><button data-act="clerk-signin" class="button primary">Continue with Clerk</button>':'<p>This workspace uses Clerk. The founder sign-in client must be configured on this dashboard before you can sign in here.</p>');return '<div class="project-shell">'+topBar('<a class="button plain small" href="#home">Back to home</a>')+'<main id="main" class="login-wrap"><div class="login-card"><span class="feature-icon">'+icon('inbox',23)+'</span><div class="kicker">FOUNDER WORKSPACE</div><h1>Welcome back<span>.</span></h1><p>Sign in to manage your projects and reply to private conversations.</p><form id="login"><label>Email address<input name="email" type="email" autocomplete="username" required maxlength="254"></label><label>Password<input name="password" type="password" autocomplete="current-password" required maxlength="1024"></label><p role="alert" class="form-err"></p><button class="button primary">Sign in</button></form><small>Use the founder account created by your workspace administrator.</small></div></main></div>'}
function projectsPage(){
 const back=projects.find(p=>p.id===lastProject)||projects[0];
 return '<div class="project-shell">'+topBar((back?'<a class="button plain small" href="'+dest(back.id)+'">'+icon('inbox',16)+' Back to inbox</a>':'')+'<button class="button plain small" data-act="logout">Sign out</button>')+'<main id="main" class="setup projects-page"><div class="kicker">WORKSPACE</div><h1>Projects</h1><p>'+(mailEnabled?'Each project has a private support desk and a separate mailbox. Choose where to work.':'Each project has a private support desk. Mail is not yet available in this Atlas-backed workspace.')+'</p><button class="button primary project-create" data-act="new-project">'+icon('plus',18)+' New project</button>'+projectFilter()+'<section class="project-grid" aria-label="Project mailboxes">'+projectCards()+'</section></main></div>'
}
function matchingProjects(){
 const q=projectQuery.trim().toLowerCase();
 return projects.filter(p=>(p.name+'\n'+(p.origin||'')).toLowerCase().includes(q))
}
function projectCount(){return projectQuery.trim()?'Showing '+matchingProjects().length+' of '+projects.length+' projects':''}
function projectFilter(){
 if(!projects.length)return '';
 return '<div class="project-filter" role="search"><label for="project-search">Search projects</label><input id="project-search" type="search" maxlength="200" autocomplete="off" placeholder="Name or website" value="'+esc(projectQuery)+'"><button class="button plain small" id="project-clear" data-act="clear-projects"'+(projectQuery?'':' hidden')+'>Clear search</button><p id="project-count" role="status">'+projectCount()+'</p></div>'
}
function projectCards(){
 if(projectError)return '<p class="notice" role="alert">'+esc(projectError)+' <button class="textbtn" data-act="retry">Try again</button></p>';
 if(!projects.length)return '<div class="project-card"><span class="feature-icon">'+icon('inbox',21)+'</span><div><h2>No projects yet</h2><p>'+(mailEnabled?'Create a project to open its Support Desk and Mail.':'Create a project to open its private Support Desk.')+'</p></div></div>';
 const found=matchingProjects();
 if(!found.length)return '<div class="project-card"><span class="feature-icon">'+icon('search',21)+'</span><div><h2>No matching projects</h2><p>No project name or website matches “'+esc(projectQuery.trim())+'”.</p></div></div>';
 return found.map(p=>'<article class="project-card"><span class="feature-icon">'+icon('inbox',21)+'</span><div><h2>'+esc(p.name)+'</h2><p>'+esc(p.origin||'No website origin configured')+'</p></div><div class="project-actions"><a class="button plain small" href="'+dest(p.id)+'">Open Support Desk</a>'+(mailEnabled?'<a class="button plain small" href="'+dest(p.id,'mail/inbox')+'">Open Mail</a>':'<span class="button plain small" aria-disabled="true">Mail unavailable</span>')+'<button class="button plain small" data-edit="'+esc(p.id)+'">Edit project</button></div></article>').join('')
}
function filterProjects(text){
 projectQuery=text;
 root.querySelector('.project-grid').innerHTML=projectCards();
 document.getElementById('project-count').textContent=projectCount();
 document.getElementById('project-clear').hidden=!text
}
function clearProjects(){
 const input=document.getElementById('project-search');
 input.value='';
 filterProjects('');
 input.focus()
}
function edit(trigger,id){
 const p=projects.find(x=>x.id===id);
 const d=document.createElement('dialog');d.className='project-dialog';d.setAttribute('aria-labelledby','project-title');
 d.innerHTML='<form id="project-form" data-id="'+esc(p?.id||'')+'"><header><span class="feature-icon">'+icon('apps',20)+'</span><div><h2 id="project-title">'+(p?'Edit project':'Create project')+'</h2><p>'+(mailEnabled?'One project, two private workspaces: Support Desk and Mail.':'One private Support Desk per project.')+'</p></div><button class="iconbtn" type="button" data-act="cancel" aria-label="Close dialog">'+icon('close')+'</button></header><label for="project-name">Project name</label><input id="project-name" name="name" required maxlength="80" value="'+esc(p?.name||'')+'" placeholder="e.g. Studio website"><label for="project-origin">Website origin</label><input id="project-origin" name="origin" type="url" maxlength="300" value="'+esc(p?.origin||'')+'" placeholder="'+(liveHost()?'https://your-app.example':'http://127.0.0.1:3000')+'" '+(liveHost()?'required':'')+'><small>Enter the exact origin where the widget will run (no path). '+(liveHost()?'Use your app’s public HTTPS origin.':'For a local install you can leave this blank to use http://127.0.0.1:3000.')+'</small><p role="alert" class="form-err"></p><div class="project-dialog-actions"><button type="button" class="button plain small" data-act="cancel">Cancel</button><button class="button primary small">'+(p?'Save changes':'Create project')+'</button></div></form>';
 document.body.append(d);d.addEventListener('close',()=>{d.remove();if(trigger.isConnected)trigger.focus()},{once:true});d.showModal();d.querySelector('input').focus()
}
function sidebar(){
 const p=project();return '<aside id="workspace-nav" class="sidebar '+(drawer?'drawer':'')+'"><div class="side-top">'+brand()+'<button class="iconbtn close-nav" data-act="drawer" aria-label="Close navigation">'+icon('close')+'</button></div><div class="project-panel"><div class="project-panel-head"><span>PROJECT</span><button class="iconbtn project-plus" data-act="new-project" aria-label="Add project">'+icon('plus',17)+'</button></div><label class="project-select"><span class="visually-hidden">Switch project</span><select id="project-switch">'+projects.map(a=>'<option value="'+esc(a.id)+'" '+(a.id===pid?'selected':'')+'>'+esc(a.name)+'</option>').join('')+'</select></label></div><div class="side-label">SPACES</div><nav aria-label="Inbox spaces">'+keys.map(k=>'<a class="navlink '+(k===space?'selected':'')+'" href="'+dest(pid,k)+'" '+(k===space?'aria-current="page"':'')+'><span class="navicon '+k+'">'+icon(k)+'</span><span>'+DATA[k].label+'</span></a>').join('')+'</nav><div class="side-label tools">WORKSPACE</div>'+(mailEnabled?'<a class="navlink" href="'+dest(pid,'mail/inbox')+'">'+icon('logo')+' Open Mail</a>':'')+'<a class="navlink" href="#projects">'+icon('apps')+' Projects</a><a class="navlink '+(space==='setup'?'selected':'')+'" href="'+dest(pid,'setup')+'">'+icon('code')+' Widget setup</a><div class="side-bottom"><span class="profile">'+esc(initials(user?.email))+'</span><span><b>'+esc(p?.name)+'</b><small>'+esc(user?.email)+'</small></span></div><button class="side-logout" data-act="logout">Sign out</button></aside>'
}
function mcpConfig(){
 return ['[mcp_servers.growthsent]','command = "/absolute/path/GrowthSent/.venv/bin/python"', 'args = '+JSON.stringify(['-m','growthsent_mcp','--repo','/absolute/path/to/your-app','--app-origin',project().origin,'--service-origin',install(pid),'mcp','--allow-apply']), 'env = { PYTHONPATH = "/absolute/path/GrowthSent", GROWTHSENT_INSTALL_GRANT_FILE = "/absolute/private/growthsent-grant" }'].join('\n')
}
function hasFullPage(r){return Boolean(r?.support_origin||r?.support_page_url)}
function setupStatus(){
 if(!setupState)return 'Checking the project install target…';
 if(setupState.error)return setupState.error;
 return 'Project and website origin match. '+(hasFullPage(setupState)?'Overlay and full-page modes are available.':'Overlay is available. Full-page mode needs a configured support page.')+' This checks the target, not whether your code is deployed.'
}
async function checkSetup(){
 const b=epoch,p=pid,n=++setupRun;setupState=null;
 try{
  const r=await fetch('/p/'+enc(p)+'/install-options',{credentials:'omit',cache:'no-store',headers:{Accept:'application/json'}});
  if(!r.ok)throw Error();const o=await r.json();
  if(!active(b,p)||space!=='setup'||n!==setupRun)return;
  if(o.project!==p.replaceAll('-','')||o.app_origin!==project().origin)throw Error();
  setupState=o
 }catch{if(!active(b,p)||space!=='setup'||n!==setupRun)return;setupState={error:'Could not verify this install URL and website origin. Check the project settings and retry.'}}
 const node=document.getElementById('setup-status');if(node)node.textContent=setupStatus();
 const f=document.getElementById('install-grant');
 if(f){const mode=f.elements.namedItem('mode'),full=mode.querySelector('option[value="overlay_and_page"]');full.disabled=!hasFullPage(setupState);if(full.disabled)mode.value='overlay';f.querySelector('button[type="submit"]').disabled=Boolean(setupState.error)}
}
function setup(){const p=project();return '<main id="main" class="setup"><div class="kicker">WIDGET SETUP</div><h1>Connect your app.</h1><p>Install one support button in '+esc(p.name)+'. Visitor messages will arrive in this project’s support desk.</p><div class="setup-card"><span class="feature-icon">'+icon('code',24)+'</span><h2>1. Connect your coding agent</h2><label class="install-label" for="install-url">Project install URL</label><div class="install-row"><input id="install-url" readonly value="'+esc(install(pid))+'"><button class="button plain small" data-act="copy">Copy URL</button></div><p>Website origin: <b>'+esc(p.origin)+'</b>. '+(liveHost()?'Use the same origin when configuring the installer.':'This loopback workspace is for local development only.')+'</p><button class="button plain small" data-edit="'+esc(pid)+'">Edit project</button><details class="mcp-config"><summary>Codex MCP configuration</summary><p>Clone <a class="mcp-doc-link" target="_blank" rel="noopener noreferrer" href="https://github.com/kunalraha-ai/GrowthSent#readme">GrowthSent</a> and install its Python dependencies first. Replace the absolute paths below with your own, add the entry to your MCP configuration, then restart your coding agent.</p><label for="mcp-config-text">Project-specific configuration</label><textarea id="mcp-config-text" readonly rows="5">'+esc(mcpConfig())+'</textarea><button class="button plain small" data-act="copy-mcp">Copy configuration</button></details></div><div class="setup-card"><h2>2. Review your installation plan</h2><p>Ask your agent to inspect your app, recommend support spaces, and show the files it would change. Choose an overlay only or an overlay with a separate full page. Do not apply the plan until you approve its fingerprint below.</p><p id="setup-status" class="setup-check" role="status">'+esc(setupStatus())+'</p><button class="button plain small" data-act="check-setup">Recheck target</button> <a class="button plain small" target="_blank" rel="noopener noreferrer" href="'+esc(install(pid))+'/widget?spaces=general,apps,billing,privacy,bugs">Preview visitor form</a><p>The preview displays every space. Submitting it creates a real conversation here.</p></div>'+approvalForm()+'<a class="button plain small" href="'+dest(pid)+'">'+icon('inbox',16)+' Back to inbox</a></main>'}
function emptyList(){
 const searching=query.trim()!=='';
 const message=searching?'No conversations match this search.':status==='closed'?'No closed conversations here.':DATA[space].empty;
 const action=searching?'<button class="button plain small" data-act="clear-search">Clear search</button>':'';
 return '<div class="empty">'+icon('inbox',25)+'<p>'+esc(message)+'</p>'+action+'</div>'
}
function listPane(){
 return '<section class="thread-list" aria-label="Conversations"><div class="list-head"><div class="list-title"><h1>'+label(space)+'</h1><button class="iconbtn refresh-btn" data-act="refresh" aria-label="Refresh inbox" title="Refresh inbox">'+icon('refresh',18)+'</button></div><p>'+esc(DATA[space].description)+'</p><p class="mobile-project">'+esc(project().name)+'</p><div class="list-tabs" aria-label="Conversation status">'+['open','closed'].map(s=>'<button data-status="'+s+'" aria-pressed="'+(s===status)+'" class="'+(s===status?'on':'')+'">'+(s==='open'?'Open':'Closed')+'</button>').join('')+'</div></div><div class="rows" aria-busy="'+listBusy+'">'+(listError?'<div class="empty" role="alert"><p>'+esc(listError)+'</p><button class="button plain small" data-act="refresh">Retry</button></div>':listBusy&&!rows.length?'<div class="empty"><p>Loading conversations…</p></div>':rows.length?rows.map(t=>'<button class="thread '+(t.id===selected?'active':'')+'" data-thread="'+esc(t.id)+'" aria-pressed="'+(t.id===selected)+'"><span class="avatar '+cls(t.space)+'">'+esc(initials(t.name))+'</span><span class="thread-main"><span class="sender"><b>'+esc(who(t.name))+'</b></span><strong>'+esc(t.subject)+'</strong></span><span class="thread-meta"><time>'+esc(when(t.updated_at))+'</time></span><span class="thread-badge">'+badge(t.space)+'</span></button>').join(''):emptyList())+'</div>'+((hasMore||offset>0)?'<nav class="pager" aria-label="Conversation pages">'+(offset?'<button class="button plain small" data-act="prev">Previous</button>':'')+(rows.length?'<span aria-hidden="true">'+(offset+1)+'–'+(offset+rows.length)+'</span><span class="visually-hidden">Showing conversations '+(offset+1)+' to '+(offset+rows.length)+'</span>':'')+(hasMore?'<button class="button plain small" data-act="next">Next</button>':'')+'</nav>':'')+'</section>'
}
function supportComposer(t,imported,visitor){
 const mode=imported?'note':(composeModes.get(t.id)||'reply'),privateMode=mode==='note';
 const choice=imported?'':'<div class="compose-tabs" role="group" aria-label="Message visibility">'+['reply','note'].map(k=>'<button type="button" data-compose="'+k+'" aria-pressed="'+(mode===k)+'">'+(k==='note'?'Private note':'Visitor reply')+'</button>').join('')+'</div>';
 return '<form id="reply" data-mode="'+mode+'" class="reply '+(privateMode?'private-mode':'')+'">'+choice+'<label for="reply-text">'+(privateMode?'Internal note':'Reply to '+esc(visitor))+'</label><textarea id="reply-text" name="body" rows="2" required maxlength="8000" placeholder="'+(privateMode?'Write an internal note…':'Write a reply…')+'">'+esc(drafts.get(draftKey(pid,t.id,mode))||'')+'</textarea><p role="alert" class="form-err"></p><div><small>'+icon('privacy',14)+' '+(privateMode?'Only your support desk can see this.':'Visible to the visitor in this conversation.')+'</small><button type="submit" class="button primary small">'+(privateMode?'Add internal note':'Send reply')+'</button></div></form>'
}
function moveForm(t){return '<form id="move-ticket" class="move-ticket"><label>Space <select name="space">'+['general','apps','billing','privacy','bugs'].map(k=>opt(k,label(k),t.space===k)).join('')+'</select></label><button class="button plain small" type="submit">Move</button><small class="form-err" role="alert"></small></form>'}
function reader(){
 const t=data; if(!t)return '<section class="reader reader-empty" aria-label="Reading pane">'+(reading?'<button class="button plain small mobile-back" data-act="back">Back to messages</button>':'')+'<span class="feature-icon">'+icon(detailBusy?'clock':'inbox',25)+'</span><h2>'+esc(detailBusy?'Opening conversation…':detailError?'Could not open conversation':'No conversation selected')+'</h2><p>'+esc(detailError||(!detailBusy?'Choose a conversation to read and reply.':''))+'</p>'+(detailError?'<button class="button plain small" data-act="retry-detail">Retry</button>':'')+'</section>';
 const closed=t.status==='closed',visitor=who(t.name),imported=t.source_kind==='email';
 return '<section class="reader" aria-label="Reading pane"><div class="reader-toolbar"><button class="iconbtn mobile-back" aria-label="Back to messages" data-act="back">'+icon('back')+'</button><span class="trail">'+esc(label(t.space))+' <span> / </span> Conversation</span><div class="icon-actions">'+(!imported?'<button class="button plain small" data-act="revoke">Revoke visitor link</button>':'')+'<button class="button plain small" data-act="toggle">'+icon(closed?'clock':'check',16)+' '+(closed?'Reopen':'Close')+'</button></div></div><div class="letter"><div class="letter-tags">'+badge(t.space)+'<span class="status '+(closed?'done':'')+'">'+(closed?'Closed':'Open')+'</span></div><h2>'+esc(t.subject)+'</h2><div class="author"><span class="avatar '+cls(t.space)+'">'+esc(initials(visitor))+'</span><span><b>'+esc(visitor)+'</b><small>'+esc(imported?'Imported email · sender unverified':t.source_path||'Website widget')+'</small></span><time>'+esc(when(t.created_at))+'</time></div>'+(imported?importNotice(t):moveForm(t))+'<div class="conversation-messages" aria-label="Conversation messages">'+(t.messages||[]).map(m=>'<article class="reply-note '+(m.kind==='internal_note'?'private-msg':m.author==='owner'?'owner-msg':'visitor-msg')+'"><b>'+esc(m.kind==='internal_note'?'You · internal note':m.kind==='imported_email'?'Imported email · unverified':m.author==='owner'?'You':visitor)+'</b><p>'+esc(m.body)+'</p><small>'+esc(when(m.created_at))+'</small></article>').join('')+'</div></div>'+(closed?'<p class="closed-note">This conversation is closed. Reopen it to continue.</p>':supportComposer(t,imported,visitor))+'</section>'
}
paths.refresh='<path d="M3 10a9 9 0 1 1 .7 6M3 4v6h6"/>';
function mailbox(){
 const title=space==='setup'?'Widget setup':label(space);
 return '<div class="dash">'+sidebar()+(drawer?'<button class="drawer-overlay" data-act="drawer" aria-label="Close navigation"></button>':'')+'<div class="main-shell"><header class="app-header"><button class="iconbtn mobile-menu" data-act="drawer" aria-controls="workspace-nav" aria-expanded="'+drawer+'" aria-label="Open navigation">'+icon('menu')+'</button><div class="app-crumb">'+esc(project().name)+' <span>/</span> <b>'+esc(title)+'</b></div>'+(space==='setup'?'':'<label class="search">'+icon('search',17)+'<input id="search" type="search" maxlength="200" aria-label="Search this space" placeholder="Search this space…" value="'+esc(query)+'"><kbd>/</kbd></label>')+'<a class="app-home" href="#projects" aria-label="All projects">'+icon('apps',17)+'<span>Projects</span></a></header>'+(space==='setup'?setup():'<main id="main" class="desk '+(reading?'reading':'')+'">'+listPane()+reader()+'</main>')+'</div></div>'
}
function paint(){
 const pages={home:landing,login:loginPage,projects:projectsPage,box:mailbox,mail:mailPage,
   'mail-unavailable':()=>block('Mail unavailable','<p>Mail is not yet implemented in the Atlas-backed workspace. No emails can be sent or received.</p><a class="button plain small" href="#projects">Back to projects</a>'),
   wait:()=>block('Opening workspace…','<p>Checking your account and projects.</p>'),
   unavailable:()=>block('Workspace unavailable','<p role="alert">'+esc(projectError)+'</p><button class="button plain small" data-act="retry">Try again</button>'),
   missing:()=>block('Mailbox unavailable','<p>This project is not available to the signed-in account.</p><a class="button plain small" href="#projects">Back to projects</a>')};
 document.title=(view==='mail'?mailFolders[mail.folder]+' · Mail · '+project().name:view==='box'?(space==='setup'?'Widget setup':label(space))+' · '+project().name:view==='projects'?'Projects':view==='login'?'Sign in':'Private support inbox')+' | GrowthSent';
 root.innerHTML=(pages[view]||pages.home)();
 if(view==='mail')syncMailSelection()
}
function paintList(){if(view!=='box')return;const old=root.querySelector('.thread-list');if(old)old.outerHTML=listPane()}
function paintReader(){if(view!=='box')return;const old=root.querySelector('.reader');if(old)old.outerHTML=reader();root.querySelector('.desk')?.classList.toggle('reading',reading)}
function active(b,projectId){return b===epoch&&view==='box'&&pid===projectId}
async function navigate(){
 const e=++epoch;resetBox();document.querySelectorAll('dialog[open]').forEach(d=>d.close());const route=location.hash.slice(1).split('/');
 if(!route[0]||route[0]==='home'){view='home';paint();return}
 view='wait';paint();
 try{
  if(!founderAuthMode){const cfg=await api('/auth-config');if(e!==epoch)return;if(!['local','clerk'].includes(cfg.mode))throw new Error('Cannot identify the workspace sign-in method.');if(cfg.mode==='clerk'){clerkConfigured=Boolean(cfg.publishable_key);await loadClerkClient(cfg)}if(e!==epoch)return;founderAuthMode=cfg.mode}
  const identity=await api('/me');if(e!==epoch)return;user=identity.user;if(founderAuthMode==='clerk'&&user?.email?.endsWith('@identity.invalid'))user={...user,email:window.Clerk?.user?.primaryEmailAddress?.emailAddress||'Founder'};mailEnabled=identity.capabilities?.mail!==false;searchMode=identity.capabilities?.search==="atlas"?"atlas":"local";awsSetup=identity.capabilities?.aws_setup===true;
  const result=await api('/projects');if(e!==epoch)return;projects=result.projects;
  if(route[0]!=='project'){view='projects';paint();return}
  try{pid=decodeURIComponent(route[1]||'')}catch{pid=''}
  if(!project()){view='missing';paint();return}
  if(route[2]==='mail'){lastProject=pid;if(!mailEnabled){view='mail-unavailable';paint();return}view='mail';await enterMail(route[3]);return}
  space=keys.concat('setup').includes(route[2])?route[2]:'inbox';
  lastProject=pid;view='box';if(space!=='setup')listBusy=true;paint();
  if(space==='setup'){await checkSetup()}else{await loadList(); if(e===epoch&&route[3]){if(route[3]===selected){reading=true;paintReader()}else{await openLinkedThread(route[3],e)}}}
 }catch(err){if(e!==epoch)return;if(err.status===401){if(clerkConfigured&&founderAuthMode==='clerk'){location.assign('/sign-in.html');return}user=null;projects=[];lastProject='';view='login'}else{projectError=err.message;view='unavailable'}paint()}
}
function clearSearch(){
 clearTimeout(searchTimer);
 query='';offset=0;
 const input=document.getElementById('search');
 input.value='';
 input.focus();
 return loadList()
}
async function loadList(keep=false){
 if(view!=='box'||space==='setup')return;
 const b=epoch,p=pid,n=++listRun;const wanted=keep?selected:'';
 ++detailRun;selected='';data=null;detailBusy=false;detailError='';listBusy=true;listError='';rows=[];hasMore=false;
 if(!keep)reading=false;paintList();paintReader();
 const args=new URLSearchParams({limit:String(pageSize+1),offset:String(offset),status});
 if(space!=='inbox')args.set('space',space);if(query.trim())args.set('q',query.trim());
 try{const result=await api(ws(p)+'/threads?'+args);
  if(!active(b,p)||n!==listRun)return;const all=result.threads;rows=all.slice(0,pageSize);hasMore=all.length>pageSize;
  listBusy=false;if(!rows.length&&offset>0){offset=Math.max(0,offset-pageSize);return loadList()}
  paintList();const first=rows.find(t=>t.id===wanted)||rows[0];if(first)await openThread(first.id,reading);
  else{reading=false;paintReader()}
 }catch(err){if(!active(b,p)||n!==listRun||fail(err))return;listBusy=false;listError=err.message;paintList()}
}
async function openThread(id,drill=true){
 const b=epoch,p=pid,n=++detailRun;if(!rows.some(t=>t.id===id))return;
 selected=id;data=null;reading=drill;detailError='';detailBusy=true;paintList();paintReader();
 try{const d=await api(ws(p)+'/threads/'+enc(id));if(!active(b,p)||n!==detailRun||selected!==id)return;data=d;detailBusy=false;paintReader()}
 catch(err){if(!active(b,p)||n!==detailRun||fail(err))return;detailBusy=false;detailError=err.message;paintReader()}
}
function formError(f,s){const out=f.querySelector('.form-err');if(out)out.textContent=s}
function lock(f,v){const button=f.querySelector('button:not([type="button"])');if(button)button.disabled=v}
async function saveForm(f){
 const b=epoch,p=pid,id=selected,n=detailRun;const fd=new FormData(f);
 if(f.dataset.busy)return;f.dataset.busy='1';lock(f,true);formError(f,'');
 try{
  if(f.id==='login'){
   const email=String(fd.get('email')).trim(),password=String(fd.get('password'));await api('/login',{method:'POST',body:{email,password}});
   if(b!==epoch)return;f.reset();if(location.hash.startsWith('#project/'))await navigate();else go('#projects')
  }else if(f.id==='project-form'){
   const target=f.dataset.id,name=String(fd.get('name')).trim(),origin=String(fd.get('origin')).trim();
   if(!name)throw new Error('Enter a project name.');if(liveHost()&&!origin)throw new Error('Enter your website origin.');
   const payload={name};if(origin){let parsed;try{parsed=new URL(origin)}catch{throw new Error('Enter a full website origin, such as http://127.0.0.1:3000.')}
    if(!['http:','https:'].includes(parsed.protocol)||parsed.username||parsed.password||parsed.search||parsed.hash||parsed.pathname!=='/')throw new Error('Use the origin only, without a page path or credentials.');
    payload.origin=parsed.origin
   }
   const {project:newP}=await api(target?ws(target):'/projects',{method:target?'PATCH':'POST',body:payload});
   if(b!==epoch)return;f.closest('dialog')?.close();
   if(target){projects=projects.map(pr=>pr.id===target?newP:pr);paint();notify('Project updated.');if(space==='setup'&&view==='box'){await checkSetup()}}
   else{go(dest(newP.id));notify('Project created. Your support desk is ready.')}
  }else if(f.id==='move-ticket'){
   if(!data||data.id!==id||data.source_kind==='email')return;
   const target=String(fd.get('space'));
   if(target===data.space){notify('Already in '+label(target)+'.');return}
   await api(ws(p)+'/threads/'+enc(id),{method:'PATCH',body:{space:target}});
   if(!active(b,p)||selected!==id||n!==detailRun)return;
   notify('Conversation moved to '+label(target)+'.');await loadList(true)
  }else if(f.id==='reply'){
   const imported=data?.source_kind==='email',privateMode=imported||f.dataset.mode==='note';
   const body=String(fd.get('body')).trim();if(!body)throw new Error(privateMode?'Write an internal note before saving.':'Write a reply before sending.');
   if(!data||data.id!==id)return;
   const scope=[p,id,privateMode,body].join('\u0000');
   if(supportWrite?.scope!==scope)supportWrite={scope,key:crypto.randomUUID()};
   const d=await api(ws(p)+'/threads/'+enc(id)+(imported?'/notes':privateMode?'/private-notes':'/replies'),{method:'POST',headers:{'Idempotency-Key':supportWrite.key},body:{body}}); if(supportWrite?.scope===scope)supportWrite=null;
   if(!active(b,p)||n!==detailRun||selected!==id)return;drafts.delete(draftKey(p,id,privateMode?'note':'reply'));data=d;rows=[d,...rows.filter(t=>t.id!==id)];paintList();paintReader();notify(privateMode?'Internal note saved. No message was sent to the visitor.':'Reply added to the visitor’s private conversation.')
  }
 }catch(err){if(b!==epoch||!f.isConnected)return;if(f.id!=='login'&&fail(err))return;formError(f,err.message)}
 finally{if(f.isConnected){delete f.dataset.busy;lock(f,false)}}
}
async function toggle(button){
 const b=epoch,p=pid,id=selected,n=detailRun;if(!data||button.disabled)return;button.disabled=true;const next=data.status==='closed'?'open':'closed';
 try{await api(ws(p)+'/threads/'+enc(id),{method:'PATCH',body:{status:next}});if(!active(b,p)||n!==detailRun||selected!==id)return;notify(next==='closed'?'Conversation closed.':'Conversation reopened.');await loadList()}
 catch(err){if(!active(b,p)||n!==detailRun||fail(err))return;notify(err.message)}
 finally{if(button.isConnected)button.disabled=false}
}
async function signout(button){
 if(button.disabled)return;const b=epoch;button.disabled=true;
 try{if(founderAuthMode==='clerk'){if(!window.Clerk?.loaded)throw new Error('Sign out using your Clerk dashboard client.');await window.Clerk.signOut()}else await api('/logout',{method:'POST',body:{}});logoutLocal();notify('You’re signed out.')}
 catch(err){if(err.status===401){logoutLocal();return}if(b===epoch)notify(err.message)}
 finally{if(button.isConnected)button.disabled=false}
}
document.addEventListener('submit',e=>{if(['login','project-form','reply','move-ticket'].includes(e.target.id)){e.preventDefault();saveForm(e.target)}});
document.addEventListener('change',e=>{if(e.target.id==='project-switch')go(dest(e.target.value,space))});
document.addEventListener('input',e=>{if(e.target.id==='project-search'){filterProjects(e.target.value);return}if(e.target.id==='reply-text'&&data){const mode=e.target.form.dataset.mode;drafts.set(draftKey(pid,data.id,mode),e.target.value);return}if(e.target.id!=='search')return;query=e.target.value;offset=0;clearTimeout(searchTimer);++listRun;++detailRun;selected='';data=null;listBusy=true;listError=detailError='';rows=[];hasMore=false;reading=false;paintList();paintReader();searchTimer=setTimeout(()=>loadList(),170)});
document.addEventListener('click',async e=>{
 const link=e.target.closest('a[href^="#"]');
 if(drawer&&link&&link.hash===location.hash){root.querySelector('.close-nav')?.click();return}
 const el=e.target.closest('button');if(!el)return;
 if(el.dataset.compose&&data&&data.source_kind!=='email'){
  if(el.closest('form')?.dataset.busy)return;composeModes.set(data.id,el.dataset.compose==='note'?'note':'reply');paintReader();document.getElementById('reply-text')?.focus();return
 }
 if(el.dataset.thread){await openThread(el.dataset.thread);if(matchMedia('(max-width:760px)').matches)root.querySelector('.mobile-back')?.focus();return}
 if(el.dataset.status){status=el.dataset.status;offset=0;await loadList();return}
 if(el.dataset.edit){edit(el,el.dataset.edit);return}
 switch(el.dataset.act){
  case 'features':document.getElementById('features')?.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});break;
  case 'clerk-signin':if(clerkConfigured){location.assign('/sign-in.html');break}try{await window.Clerk.redirectToSignIn({redirectUrl:location.origin+location.pathname+'#projects'})}catch{notify('Clerk sign-in could not start.')}break;
  case 'logout':await signout(el);break;
  case 'new-project':edit(el);break;
  case 'cancel':el.closest('dialog')?.close();break;
  case 'retry':await navigate();break;
  case 'retry-detail':await openThread(selected,reading);break;
  case 'clear-search':await clearSearch();break;
  case 'clear-projects':clearProjects();break;
  case 'refresh':await loadList(true);break;
  case 'prev':offset=Math.max(0,offset-pageSize);await loadList();break;
  case 'next':offset+=pageSize;await loadList();break;
  case 'drawer':drawer=!drawer;root.querySelector('.sidebar')?.classList.toggle('drawer',drawer);root.querySelector('.mobile-menu')?.setAttribute('aria-expanded',String(drawer));if(drawer){root.querySelector('.sidebar')?.insertAdjacentHTML('afterend','<button class="drawer-overlay" data-act="drawer" aria-label="Close navigation"></button>');root.querySelector('.close-nav')?.focus()}else{root.querySelector('.drawer-overlay')?.remove();root.querySelector('.mobile-menu')?.focus()}break;
  case 'back':reading=false;root.querySelector('.desk')?.classList.remove('reading');root.querySelector('.thread.active')?.focus();break;
  case 'revoke':await revokeLink(el);break;
  case 'toggle':await toggle(el);break;
  case 'check-setup':el.disabled=true;try{await checkSetup()}finally{if(el.isConnected)el.disabled=false}break;
  case 'copy-grant':case 'copy-mcp':case 'copy':{const cfg=el.dataset.act==='copy-mcp',grant=el.dataset.act==='copy-grant',i=document.getElementById(grant?'install-grant-value':cfg?'mcp-config-text':'install-url');if(!i)break;const b=epoch;try{await navigator.clipboard.writeText(i.value);if(b===epoch)notify(grant?'One-use grant copied. Keep it private.':cfg?'MCP configuration copied.':'Project install URL copied.')}catch{if(b===epoch){if(grant)i.type='text';i.focus();i.select();notify('Text selected. Use your device’s Copy command.')}}break}
 }
});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&drawer&&!document.querySelector('dialog[open]'))root.querySelector('.close-nav')?.click();if(e.key==='/')focusSearch(e)});
function focusSearch(e){
 if(e.defaultPrevented||e.ctrlKey||e.altKey||e.metaKey||document.querySelector('dialog[open]'))return;
 const active=document.activeElement;
 if(active?.isContentEditable||active?.closest?.('input,textarea,select,dialog'))return;
 // Mail renders #mq and Support Desk renders #search. A hidden field has no client rects.
 const field=['mq','search'].map(id=>document.getElementById(id)).find(el=>el?.getClientRects().length);
 if(field){e.preventDefault();field.focus()}
}
document.querySelector('.skip').addEventListener('click',e=>{e.preventDefault();const m=document.getElementById('main');if(m){m.tabIndex=-1;m.focus()}});
window.addEventListener('hashchange',()=>{navigate();window.scrollTo(0,0)});
window.addEventListener('pageshow',e=>{if(e.persisted)navigate()});
navigate();
