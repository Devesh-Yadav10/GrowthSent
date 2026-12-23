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
    const css = document.createElement("style");
    css.textContent = `
      :host{all:initial;position:fixed;bottom:max(16px,env(safe-area-inset-bottom));right:max(16px,env(safe-area-inset-right));z-index:2147483000;color-scheme:light;font:600 14px/1.3 system-ui,sans-serif}
      *,*::before,*::after{box-sizing:border-box}[hidden]{display:none!important}
      button{font:inherit;color:#fff;background:#252537;border:1px solid #545367;border-radius:9999px;cursor:pointer;min-height:46px;padding:0 19px;box-shadow:0 4px 16px #14132436}
      button:hover{background:#39384d}button:focus-visible,iframe:focus-visible{outline:3px solid #7762e8;outline-offset:3px}
      .wrap{display:grid;justify-items:end;gap:8px}
      iframe{display:block;background:white;width:min(385px,calc(100vw - 32px));height:min(576px,calc(100vh - 98px));height:min(576px,calc(100dvh - 98px));border:1px solid #d6d5de;border-radius:18px;box-shadow:0 16px 64px #1c193c2b}
      .mark{display:inline-block;vertical-align:middle;margin-right:8px;position:relative;width:16px;height:12px;border:1.8px solid currentColor;border-radius:4px}
      .mark::after{content:"";display:block;position:absolute;bottom:-4px;left:3px;width:4px;height:4px;border-left:2px solid currentColor;transform:skewY(-32deg)}
    `;
    const wrap = document.createElement("div"), toggle = document.createElement("button");
    const icon = document.createElement("span"), label = document.createElement("span");
    icon.className = "mark"; icon.setAttribute("aria-hidden","true"); label.textContent = "Support";
    wrap.className = "wrap"; toggle.type = "button"; toggle.setAttribute("aria-expanded", "false");
    toggle.append(icon,label); wrap.append(toggle); root.append(css,wrap); document.body.append(host);
    let frame, last;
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
        frame.src = url.href; wrap.insertBefore(frame,toggle); toggle.setAttribute("aria-controls",frame.id);
      } else if (last !== JSON.stringify(ctx)) {
        // Route changes update untouched forms only; never discard a draft or conversation.
        frame.contentWindow.postMessage({type:"growthsent:route",context:ctx}, base.origin);
      }
      last = JSON.stringify(ctx); frame.hidden = false;
      toggle.setAttribute("aria-expanded","true"); label.textContent = "Close support"; frame.focus();
    });
    toggle.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
    window.addEventListener("message", e => {
      if (frame && e.origin === base.origin && e.source === frame.contentWindow && e.data === "growthsent:close") close();
    });
  }
  if (document.body) mount(); else document.addEventListener("DOMContentLoaded", mount, {once:true});
})();
