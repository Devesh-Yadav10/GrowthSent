/* GrowthSent's dependency-free launcher. No cookies or page-content inspection. */
(() => {
  "use strict";
  const script = document.currentScript;
  if (!script || !script.src) return;
  const base = new URL(script.src);
  if (base.protocol !== "https:" &&
      !(base.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(base.hostname))) return;

  let config;
  try { config = JSON.parse(script.getAttribute("data-config") || "{}"); } catch { return; }
  if (!config || typeof config !== "object") return;
  const allowed = ["general", "billing", "bugs", "privacy", "apps"];
  const spaces = [...new Set((Array.isArray(config.spaces) ? config.spaces : []).filter(s => allowed.includes(s)))];
  if (!spaces.length) spaces.push("general");
  const rules = (Array.isArray(config.rules) ? config.rules : []).slice(0, 512)
    .filter(r => r && spaces.includes(r.space) && typeof r.prefix === "string" && /^\/(?!\/)[^?#\\]*$/.test(r.prefix))
    .map(r => ({prefix: r.prefix.replace(/\/+$/, "") || "/", space: r.space}))
    .sort((a,b) => b.prefix.length - a.prefix.length);
  const pageLabels = new Set(("app apps account dashboard projects settings profile billing pricing payment payments subscription subscriptions invoice invoices checkout privacy legal terms security bugs bug reports support help contact careers jobs apply founder general feedback docs products integrations features home about faq plans").split(" "));
  function context() {
    const path = location.pathname;
    const match = rules.find(r => r.prefix === "/" || path === r.prefix || path.startsWith(r.prefix + "/"));
    const clean = path.split("/").filter(Boolean).slice(0, 8).map(p => pageLabels.has(p) ? p : ":page");
    return {mode: config.mode === "overlay_and_page" ? "overlay_and_page" : "overlay", spaces: spaces.join(","), space: match ? match.space : (spaces.includes("general") ? "general" : spaces[0]), path: "/" + clean.join("/")};
  }

  function mount() {
    if (!document.body || document.querySelector("[data-growthsent-launcher]")) return;
    const host = document.createElement("div");
    host.setAttribute("data-growthsent-launcher", "");
    const root = host.attachShadow({mode:"open"});
    const css = document.createElement("link");
    css.rel = "stylesheet"; css.href = new URL("launcher.css", base).href;
    css.referrerPolicy = "no-referrer";
    const wrap = document.createElement("div"), row = document.createElement("div");
    const toggle = document.createElement("button"), handle = document.createElement("button");
    const icon = document.createElement("span"), label = document.createElement("span");
    const live = document.createElement("span");
    icon.className = "mark"; icon.setAttribute("aria-hidden","true"); label.textContent = "Support";
    wrap.className = "wrap"; row.className = "row";
    toggle.type = "button"; toggle.setAttribute("aria-expanded", "false");
    handle.type = "button"; handle.className = "handle";
    handle.setAttribute("aria-label", "Move support launcher. Drag, or use arrow keys. Press Home to reset its position.");
    handle.setAttribute("aria-keyshortcuts", "ArrowUp ArrowDown ArrowLeft ArrowRight Home");
    handle.title = "Drag to move support. Double-click to reset.";
    live.className = "live"; live.setAttribute("aria-live", "polite");
    toggle.append(icon,label); row.append(handle,toggle); wrap.append(row,live); root.append(css,wrap); document.body.append(host);
    if (!host.style) Object.defineProperty(host, "style", {value:{}});
    let frame, last, moved = false, drag = null;
    const desktop = () => !(window.innerWidth > 0 && window.innerWidth <= 640);
    function rect() {
      const r = wrap.getBoundingClientRect ? wrap.getBoundingClientRect() : null;
      return r && r.width ? r : {left:16, top:16, width:180, height:46};
    }
    function place(left, top) {
      const r = rect(), margin = 8;
      const maxLeft = Math.max(margin, (window.innerWidth || r.width) - r.width - margin);
      const maxTop = Math.max(margin, (window.innerHeight || r.height) - r.height - margin);
      host.style.left = Math.min(Math.max(margin, left), maxLeft) + "px";
      host.style.top = Math.min(Math.max(margin, top), maxTop) + "px";
      host.style.right = "auto"; host.style.bottom = "auto"; moved = true;
    }
    function clamp() { if (moved && desktop()) { const r = rect(); place(r.left, r.top); } }
    function reset(announce) {
      host.style.left = ""; host.style.top = ""; host.style.right = ""; host.style.bottom = "";
      moved = false; if (announce) live.textContent = "Support launcher position reset.";
    }
    handle.addEventListener("pointerdown", e => {
      if (!desktop() || (e.button !== undefined && e.button !== 0)) return;
      const r = rect(); drag = {id:e.pointerId, dx:e.clientX - r.left, dy:e.clientY - r.top};
      if (handle.setPointerCapture) handle.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    function clearDrag() {
      if (!drag) return;
      const id = drag.id; drag = null;
      if (handle.releasePointerCapture) {
        try { handle.releasePointerCapture(id); } catch { /* capture already lost */ }
      }
    }
    handle.addEventListener("pointermove", e => {
      if (!drag || e.pointerId !== drag.id) return;
      if (!desktop()) { clearDrag(); reset(false); return; }
      place(e.clientX - drag.dx, e.clientY - drag.dy);
    });
    const endDrag = e => {
      if (!drag || e.pointerId !== drag.id) return;
      drag = null; live.textContent = "Support launcher moved.";
    };
    handle.addEventListener("pointerup", endDrag);
    handle.addEventListener("pointercancel", endDrag);
    handle.addEventListener("lostpointercapture", e => {
      if (drag && e.pointerId === drag.id) drag = null;
    });
    handle.addEventListener("dblclick", () => { if (desktop()) reset(true); });
    handle.addEventListener("keydown", e => {
      if (!desktop()) return;
      if (e.key === "Home") { reset(true); e.preventDefault(); return; }
      const step = e.shiftKey ? 64 : 16;
      const delta = {ArrowLeft:[-step,0], ArrowRight:[step,0], ArrowUp:[0,-step], ArrowDown:[0,step]}[e.key];
      if (!delta) return;
      const r = rect(); place(r.left + delta[0], r.top + delta[1]);
      live.textContent = "Support launcher moved."; e.preventDefault();
    });
    window.addEventListener("resize", () => {
      if (desktop()) clamp(); else { clearDrag(); reset(false); }
    });
    function close() {
      if (!frame || frame.hidden) return;
      frame.hidden = true; toggle.setAttribute("aria-expanded","false"); label.textContent = "Support"; toggle.focus();
    }
    toggle.addEventListener("click", () => {
      if (frame && !frame.hidden) { close(); return; }
      const ctx = context();
      if (!frame) {
        const url = new URL("widget", base);
        url.search = new URLSearchParams(ctx).toString();
        frame = document.createElement("iframe"); frame.id = "growthsent-support";
        frame.title = "GrowthSent support conversation"; frame.referrerPolicy = "no-referrer"; frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox");
        frame.src = url.href; wrap.insertBefore(frame,row); toggle.setAttribute("aria-controls",frame.id);
      } else if (last !== JSON.stringify(ctx)) {
        // Route changes update untouched forms only; never discard a draft or conversation.
        frame.contentWindow.postMessage({type:"growthsent:route",context:ctx}, base.origin);
      }
      last = JSON.stringify(ctx); frame.hidden = false; clamp();
      toggle.setAttribute("aria-expanded","true"); label.textContent = "Close support"; frame.focus();
    });
    toggle.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
    window.addEventListener("message", e => {
      if (frame && e.origin === base.origin && e.source === frame.contentWindow && e.data === "growthsent:close") close();
    });
  }
  if (document.body) mount(); else document.addEventListener("DOMContentLoaded", mount, {once:true});
})();
