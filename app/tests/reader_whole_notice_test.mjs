// The reader's whole-page notice and its section link, run from the shipped web/app.js with stand-ins for the DOM (#403).
// The notice is built from DOM text and attributes, so whatever the route carries shows as plain text and makes no element.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const app = readFileSync(new URL('../../web/app.js', import.meta.url), 'utf8').replace(/\r\n/g, '\n');   // a Windows checkout may have CRLF
const cut = (from, to) => { const s = app.indexOf(from), e = app.indexOf(to, s + from.length); assert.ok(s >= 0 && e > s, from); return app.slice(s, e) };
const notice = cut('function wholeNotice(page, href) {', '\n}\n') + '\n}\n';
const link = cut('async function sectionLink(id, page, me) {', '\n}\n') + '\n}\n';
let checks = 0;

// A small DOM: elements made only through createElement, text kept as text nodes.
const made = [];
class El {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.children = []; this.className = ''; made.push(this) }
  setAttribute(k, v) { this.attrs[k] = String(v) }
  set textContent(t) { this.children = [String(t)] }
  get textContent() { return this.children.map(c => typeof c === 'string' ? c : c.textContent).join('') }
  append(...xs) { for (const x of xs) this.children.push(x instanceof El ? x : String(x)) }
  set innerHTML(_) { throw Error('the notice must not be built as HTML') }
}
const document = { createElement: tag => new El(tag) };

// 1. The notice: a route-borne section "number" carrying markup stays text.
{
  const ctx = vm.createContext({ document });
  vm.runInContext(notice, ctx, { filename: 'wholeNotice from app.js' });
  const evil = '2<img src=x onerror="globalThis.hit=1">', href = '#/read/doc%3Cb%3E?p=1&view=web';
  const n = ctx.wholeNotice(evil, href);
  assert.deepEqual(made.map(e => e.tag), ['div', 'a']);             // no other element, whatever the text says
  assert.equal(n.className, 'notice');
  assert.ok('data-whole' in n.attrs);
  const a = n.children.find(c => c instanceof El);
  assert.equal(a.attrs.href, href);
  assert.equal(a.textContent, 'show it as the saved web page');
  assert.ok(n.textContent.startsWith('Section ' + evil + ' can’t be opened on its own right now'));
  assert.equal(ctx.hit, undefined);
  checks++;
}

// 2. The reader puts it in with the DOM, not in the page's HTML string.
{
  const reader = cut('async function reader(id, page, from, view) {', '\n}\n');
  assert.ok(!/data-whole/.test(reader), 'no notice markup left in reader()');
  assert.match(reader, /body\.prepend\(wholeNotice\(page, go\(1, 'web'\)\)\)/);
  checks++;
}

// 3. The section link: an answer that comes back after the person has moved on leaves the new reader's link alone.
for (const moved of [false, true]) {
  const orig = { href: 'file:///manual.html' };
  let release;
  const ctx = vm.createContext({
    $: sel => sel === '#origLink' ? orig : null, routeSeq: 1, stale: me => me !== ctx.routeSeq,
    api: () => new Promise(r => { release = r }),
  });
  vm.runInContext(link, ctx, { filename: 'sectionLink from app.js' });
  const done = ctx.sectionLink('manual', 3, 1);
  if (moved) ctx.routeSeq = 2;   // another document opened while the section's text was on its way
  release({ text: 'Apply a tourniquet above the wound' });
  await done;
  assert.equal(orig.href, moved ? 'file:///manual.html' : 'file:///manual.html#:~:text=' + encodeURIComponent('Apply a tourniquet above the wound'));
  checks++;
}

console.log(`ok ${checks}`);
