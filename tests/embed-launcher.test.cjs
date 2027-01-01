const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {runInNewContext} = require('node:vm');

const launcher = readFileSync(join(__dirname, '../growthsent_mcp/embed.js'), 'utf8');
const css = readFileSync(join(__dirname, '../growthsent_mcp/launcher.css'), 'utf8');

function harness(width = 1200, height = 800) {
  const nodes = [];
  let activeElement = null;
  function element(tag) {
    const e = {
      tag, attrs: {}, events: {}, children: [], style: {}, className: '', textContent: '',
      setAttribute(k, v) { this.attrs[k] = v; },
      addEventListener(k, f) { this.events[k] = f; },
      append(...children) { for (const c of children) c.parent = this; this.children.push(...children); },
      attachShadow() { return element('shadow-root'); },
      setPointerCapture(id) { this.captured = id; },
      releasePointerCapture(id) { if (this.captured === id) this.captured = undefined; this.released = id; },
      insertBefore(child, before) {
        // Mirror the real DOM: the reference node must be a direct child.
        if (!this.children.includes(before)) {
          const err = new Error('The node before which the new node is to be inserted is not a child of this node.');
          err.name = 'NotFoundError'; throw err;
        }
        child.parent = this;
        this.children.splice(this.children.indexOf(before), 0, child);
      },
      focus() {activeElement = this;},
      getBoundingClientRect() {
        const left = parseFloat(this.style.left) || width - 196;
        const top = parseFloat(this.style.top) || height - 62;
        return {left, top, width: 180, height: 46};
      },
    };
    nodes.push(e);
    return e;
  }
  const window = element('window');
  window.innerWidth = width; window.innerHeight = height;
  const document = {
    currentScript: {src: 'https://desk.example/p/1234/embed.js',
      getAttribute: k => k === 'data-config' ? '{}' : null},
    body: element('body'), createElement: element, querySelector: () => null,
  };
  runInNewContext(launcher, {document, window, location: {pathname: '/dashboard'}, URL, URLSearchParams});
  const host = nodes.find(e => e.attrs['data-growthsent-launcher'] !== undefined);
  const handle = nodes.find(e => e.className === 'handle');
  const toggle = nodes.find(e => e.tag === 'button' && e !== handle);
  const wrap = nodes.find(e => e.className === 'wrap');
  const row = nodes.find(e => e.className === 'row');
  const live = nodes.find(e => e.className === 'live');
  return {
    nodes, window, host, handle, toggle, wrap, row, live,
    get activeElement() {return activeElement;},
  };
}
const event = extra => ({preventDefault() {}, ...extra});

test('desktop drag moves and clamps the launcher inside the viewport', () => {
  const {host, handle} = harness();
  handle.events.pointerdown(event({button: 0, pointerId: 1, clientX: 1010, clientY: 744}));
  handle.events.pointermove(event({pointerId: 1, clientX: 5000, clientY: -500}));
  assert.equal(host.style.left, '1012px'); // 1200 - 180 - 8 margin
  assert.equal(host.style.top, '8px');
  assert.equal(host.style.right, 'auto');
  handle.events.pointerup(event({pointerId: 1}));
});

test('keyboard arrows move, shift moves further, Home and double-click reset', () => {
  const {host, handle} = harness();
  handle.events.keydown(event({key: 'ArrowLeft'}));
  assert.equal(host.style.left, '988px');
  handle.events.keydown(event({key: 'ArrowUp', shiftKey: true}));
  assert.equal(host.style.top, '674px');
  handle.events.keydown(event({key: 'Home'}));
  assert.equal(host.style.left, '');
  assert.equal(host.style.bottom, '');
  handle.events.keydown(event({key: 'ArrowLeft'}));
  handle.events.dblclick(event({}));
  assert.equal(host.style.left, '');
});

test('resize clamps on desktop and restores mobile anchoring', () => {
  const x = harness();
  x.handle.events.keydown(event({key: 'ArrowLeft'}));
  x.window.innerWidth = 800; x.window.innerHeight = 500;
  x.window.events.resize();
  assert.equal(x.host.style.left, '612px');
  assert.equal(x.host.style.top, '446px');
  x.window.innerWidth = 390;
  x.window.events.resize();
  assert.equal(x.host.style.left, '');
  assert.match(css, /@media \(max-width:640px\)\{\.handle\{display:none\}\}/);
});

test('mobile ignores drag and keyboard, toggle still opens sandboxed panel', () => {
  const {nodes, host, handle, toggle} = harness(390, 844);
  handle.events.pointerdown(event({button: 0, pointerId: 1, clientX: 200, clientY: 800}));
  handle.events.pointermove(event({pointerId: 1, clientX: 50, clientY: 50}));
  handle.events.keydown(event({key: 'ArrowLeft'}));
  assert.equal(host.style.left, undefined);
  toggle.events.click();
  const frame = nodes.find(e => e.tag === 'iframe');
  assert.ok(frame);
  assert.match(frame.attrs.sandbox, /allow-scripts/);
  assert.equal(toggle.attrs['aria-expanded'], 'true');
  toggle.events.click();
  assert.equal(frame.hidden, true);
  assert.equal(toggle.attrs['aria-expanded'], 'false');
});

test('desktop toggle opens the panel before the row and closes it again', () => {
  const {nodes, toggle, wrap, row} = harness(1200, 800);
  toggle.events.click();
  const frame = nodes.find(e => e.tag === 'iframe');
  assert.ok(frame);
  assert.equal(frame.parent, wrap);
  assert.ok(wrap.children.indexOf(frame) < wrap.children.indexOf(row));
  assert.equal(frame.hidden, false);
  assert.equal(toggle.attrs['aria-expanded'], 'true');
  assert.equal(toggle.attrs['aria-controls'], frame.id);
  toggle.events.click();
  assert.equal(frame.hidden, true);
  assert.equal(toggle.attrs['aria-expanded'], 'false');
  toggle.events.click();
  assert.equal(frame.hidden, false);
  assert.equal(toggle.attrs['aria-expanded'], 'true');
});

test('resizing to mobile during an active drag clears it and restores anchoring', () => {
  const {window, host, handle, live} = harness();
  handle.events.pointerdown(event({button: 0, pointerId: 7, clientX: 1010, clientY: 744}));
  handle.events.pointermove(event({pointerId: 7, clientX: 600, clientY: 400}));
  assert.notEqual(host.style.left, '');
  window.innerWidth = 390; window.innerHeight = 844;
  window.events.resize();
  assert.equal(host.style.left, '');
  assert.equal(host.style.top, '');
  assert.equal(handle.released, 7);
  // The still-captured pointer must not re-apply an inline position.
  handle.events.pointermove(event({pointerId: 7, clientX: 100, clientY: 100}));
  assert.equal(host.style.left, '');
  assert.equal(host.style.top, '');
  handle.events.pointerup(event({pointerId: 7}));
  assert.equal(live.textContent, '');
});

test('pointermove at a mobile width ends the drag even without a resize event', () => {
  const {window, host, handle} = harness();
  handle.events.pointerdown(event({button: 0, pointerId: 3, clientX: 1010, clientY: 744}));
  handle.events.pointermove(event({pointerId: 3, clientX: 600, clientY: 400}));
  assert.notEqual(host.style.left, '');
  window.innerWidth = 390;
  handle.events.pointermove(event({pointerId: 3, clientX: 100, clientY: 100}));
  assert.equal(host.style.left, '');
  assert.equal(host.style.top, '');
  window.innerWidth = 1200;
  handle.events.pointermove(event({pointerId: 3, clientX: 500, clientY: 300}));
  assert.equal(host.style.left, '');
});

test('lost pointer capture ends the drag without moving the launcher', () => {
  const {host, handle} = harness();
  handle.events.pointerdown(event({button: 0, pointerId: 5, clientX: 1010, clientY: 744}));
  handle.events.lostpointercapture(event({pointerId: 5}));
  handle.events.pointermove(event({pointerId: 5, clientX: 100, clientY: 100}));
  assert.equal(host.style.left, undefined);
  assert.equal(host.style.top, undefined);
});

test('closing the panel with the toggle restores focus to Support', () => {
  const x = harness();

  x.toggle.events.click();
  const frame = x.nodes.find(e => e.tag === 'iframe');

  assert.ok(frame);
  assert.equal(x.activeElement, frame);
  assert.equal(x.toggle.attrs['aria-expanded'], 'true');

  x.toggle.events.click();

  assert.equal(frame.hidden, true);
  assert.equal(x.activeElement, x.toggle);
  assert.equal(x.toggle.attrs['aria-expanded'], 'false');

  x.toggle.events.click();

  assert.equal(frame.hidden, false);
  assert.equal(x.toggle.attrs['aria-expanded'], 'true');
  assert.equal(x.activeElement, frame);
  assert.equal(x.nodes.filter(e => e.tag === 'iframe').length, 1);
});

test('closing the panel with Escape restores focus to Support', () => {
  const x = harness();

  x.toggle.events.click();
  const frame = x.nodes.find(e => e.tag === 'iframe');

  assert.ok(frame);
  assert.equal(x.activeElement, frame);
  assert.equal(x.toggle.attrs['aria-expanded'], 'true');

  x.toggle.events.keydown(event({key: 'Escape'}));

  assert.equal(frame.hidden, true);
  assert.equal(x.activeElement, x.toggle);
  assert.equal(x.toggle.attrs['aria-expanded'], 'false');

  x.toggle.events.click();

  assert.equal(frame.hidden, false);
  assert.equal(x.toggle.attrs['aria-expanded'], 'true');
  assert.equal(x.activeElement, frame);
  assert.equal(x.nodes.filter(e => e.tag === 'iframe').length, 1);
});
