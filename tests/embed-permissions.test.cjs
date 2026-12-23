const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { runInNewContext } = require('node:vm');

const launcher = readFileSync(join(__dirname, '../growthsent_mcp/embed.js'), 'utf8');
const project = 'https://desk.example/p/1234/';
const allowed = ['allow-forms', 'allow-popups', 'allow-popups-to-escape-sandbox',
                 'allow-same-origin', 'allow-scripts'];

for (const mode of ['overlay', 'overlay_and_page']) {
  test(mode + ': opening Support mounts the project’s sandboxed form', () => {
    const nodes = [];
    function element(tag) {
      const e = {
        tag, attrs: {}, events: {}, children: [],
        setAttribute(k, v) { this.attrs[k] = v; },
        addEventListener(k, f) { this.events[k] = f; },
        append(...children) { this.children.push(...children); },
        attachShadow() { return element('shadow-root'); },
        insertBefore(child, before) { this.children.splice(this.children.indexOf(before), 0, child); },
        focus() {},
      };
      nodes.push(e);
      return e;
    }
    const document = {
      currentScript: {
        src: project + 'embed.js', getAttribute: k => k === 'data-config' ? JSON.stringify({mode}) : null,
      },
      body: element('body'), createElement: element, querySelector: () => null,
    };
    runInNewContext(launcher, {document, window: element('window'), location: {pathname:'/dashboard'}, URL, URLSearchParams});
    const toggle = nodes.find(e => e.tag === 'button');
    assert.ok(toggle, 'the visitor can open the launcher');
    toggle.events.click();
    const frame = nodes.find(e => e.tag === 'iframe');
    assert.ok(frame, 'the visitor sees an embedded support panel');
    const url = new URL(frame.src);
    assert.equal(url.origin + url.pathname, project + 'widget');
    assert.equal(url.searchParams.get('mode'), mode);
    assert.equal(frame.referrerPolicy, 'no-referrer');
    assert.deepEqual(frame.attrs.sandbox.split(/\s+/).sort(), allowed);
  });
}
