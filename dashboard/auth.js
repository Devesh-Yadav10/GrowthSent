/* Clerk's official prebuilt components, on a dedicated hash-routed auth page. */
(async()=>{
 const status=document.getElementById('auth-status'),mount=document.getElementById('auth-mount'),help=document.getElementById('auth-help');
 const mode=document.body.dataset.mode;const signedIn=location.origin+'/#projects';
 let issuer;
 const showError=()=>{
  status.textContent='We couldn’t load your sign-in. Please try again or continue through Clerk.';
  if(issuer){const domain=issuer.replace('https://clerk.','https://accounts.');if(domain!==issuer){const link=new URL(mode==='sign-up'?'/sign-up':'/sign-in',domain);link.searchParams.set('redirect_url',signedIn);document.getElementById('auth-fallback').href=link.href;help.classList.add('visible');}}
 };
 const load=(path,key)=>new Promise((resolve,reject)=>{
  const script=document.createElement('script');script.src=issuer+path;script.crossOrigin='anonymous';
  if(key)script.setAttribute('data-clerk-publishable-key',key);
  const t=setTimeout(()=>{script.remove();reject(new Error('Timeout'))},15000);
  script.onload=()=>{clearTimeout(t);resolve()};script.onerror=()=>{clearTimeout(t);reject(new Error('Load failed'))};document.head.appendChild(script);
 });
 try{
  const r=await fetch('/api/workspace/auth-config',{credentials:'same-origin',cache:'no-store'});if(!r.ok)throw Error('Configuration');
  const cfg=await r.json();if(cfg.mode!=='clerk'||!cfg.publishable_key)throw Error('Clerk unavailable');
  const match=cfg.publishable_key.match(/^pk_(?:live|test)_([A-Za-z0-9+/=]+)$/);if(!match)throw Error('Key');
  const decoded=atob(match[1]);if(!decoded.endsWith('$'))throw Error('Invalid key');const host=decoded.slice(0,-1);
  if(!/^[a-z0-9.-]+$/.test(host)||cfg.frontend_api!=='https://'+host)throw Error('Issuer');
  issuer=cfg.frontend_api;
  await load('/npm/@clerk/ui@1/dist/ui.browser.js');
  await load('/npm/@clerk/clerk-js@6/dist/clerk.browser.js',cfg.publishable_key);
  const signInUrl=location.origin+'/sign-in.html',signUpUrl=location.origin+'/sign-up.html';
  await window.Clerk.load({ui:{ClerkUI:window.__internal_ClerkUICtor},signInUrl,signUpUrl,signInFallbackRedirectUrl:signedIn,signUpFallbackRedirectUrl:signedIn});
  if(window.Clerk.isSignedIn){location.replace(signedIn);return;}
  const appearance={options:{elevation:'flush',autoFocus:false},variables:{colorPrimary:'#6050cb',colorForeground:'#19192A',colorMutedForeground:'#726e82',colorBorder:'#e4e0ef',colorBackground:'#ffffff',borderRadius:'0.65rem',fontFamily:'Inter, system-ui, sans-serif',fontSize:'0.92rem'},elements:{rootBox:{width:'100%'},cardBox:{width:'100%'},headerTitle:{fontSize:'1.65rem',fontWeight:700,letterSpacing:'-0.045em'},headerSubtitle:{fontSize:'0.875rem'},formButtonPrimary:{minHeight:'44px',fontWeight:650},socialButtonsBlockButton:{minHeight:'44px'},formFieldInput:{minHeight:'44px'},footerActionLink:{fontWeight:650,color:'#5843ca'}}};
  const props={routing:'hash',appearance,signInUrl,signUpUrl,signInForceRedirectUrl:signedIn,signUpForceRedirectUrl:signedIn,fallbackRedirectUrl:signedIn,forceRedirectUrl:signedIn};
  status.hidden=true;
  if(mode==='sign-up')window.Clerk.mountSignUp(mount,props);else window.Clerk.mountSignIn(mount,props);
 }catch(e){console.warn('GrowthSent auth initialization failed');showError()}
})();
