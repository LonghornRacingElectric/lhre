// Light or dark: what a click does, and what the browser keeps. The script runs here as the browser runs it, in a small stand-in.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const code = readFileSync(new URL('./theme.js', import.meta.url), 'utf8');
/** A page that opens in a browser with this system setting and this storage. Null is a browser that forbids it. */
function open(systemIsDark, storage) {
  const told = [], listeners = {}, system = { matches: systemIsDark, addEventListener: (_, f) => { listeners.system = f; } }, root = { dataset: {} };
  const context = { document: { documentElement: root }, matchMedia: () => system, addEventListener: (name, f) => { listeners[name] = f; }, get localStorage() { if (!storage) throw new Error('forbidden'); return { getItem: k => storage[k] ?? null, setItem: (k, v) => { storage[k] = v; }, removeItem: k => { delete storage[k]; } }; } };
  context.window = context;
  vm.runInNewContext(code, context);
  context.theme.watch(() => told.push('draw'));
  return { theme: context.theme, root, system, listeners, told, shown: () => root.dataset.scheme ?? (system.matches ? 'dark' : 'light') };
}

test('without a choice the site follows the system', () => {
  for (const dark of [false, true]) {
    const page = open(dark, {});
    assert.equal(page.root.dataset.scheme, undefined);
    assert.equal(page.theme.isDark(), dark);
  }
  const page = open(false, {});
  page.system.matches = true;
  page.listeners.system();
  assert.deepEqual([page.shown(), page.theme.isDark(), page.told], ['dark', true, ['draw']]);
});

test('a click changes it in both directions, and the browser keeps the choice', () => {
  for (const dark of [false, true]) {
    const storage = {}, page = open(dark, storage), [one, other] = dark ? ['dark', 'light'] : ['light', 'dark'];
    page.theme.change();
    assert.deepEqual([page.shown(), open(dark, storage).shown()], [other, other]);
    // The choice holds also when the system changes.
    page.system.matches = !dark;
    assert.equal(page.shown(), other);
    page.system.matches = dark;
    page.theme.change();
    // Back to what the system shows: then the site follows the system again.
    assert.deepEqual([page.shown(), storage, open(!dark, storage).shown()], [one, {}, other]);
    page.system.matches = !dark;
    assert.equal(page.shown(), other);
  }
});

test('a browser that forbids the storage, and a strange value in it', () => {
  const page = open(false, null);
  page.theme.change();
  assert.equal(page.shown(), 'dark');
  page.theme.change();
  assert.equal(page.shown(), 'light');
  assert.equal(open(false, { 'color-scheme': '"><script>' }).shown(), 'light');
});

test('a choice in another tab counts here too', () => {
  const page = open(false, {});
  page.listeners.storage({ key: 'color-scheme', newValue: 'dark' });
  assert.deepEqual([page.shown(), page.told], ['dark', ['draw']]);
  page.listeners.storage({ key: 'something else', newValue: 'light' });
  assert.equal(page.shown(), 'dark');
  page.listeners.storage({ key: null, newValue: null });
  assert.equal(page.shown(), 'light');
});

test('the choice is made before the first picture, and by no script inside the page', () => {
  const page = readFileSync(new URL('./index.html', import.meta.url), 'utf8');
  assert.ok(page.indexOf('<script src="/theme.js"></script>') > 0 && page.indexOf('/theme.js') < page.indexOf('rel="stylesheet"'));
  const style = readFileSync(new URL('./style.css', import.meta.url), 'utf8');
  for (const name of ['light', 'dark']) assert.ok(style.includes(`:root[data-scheme="${name}"] { color-scheme: ${name}; }`));
  // All colors follow `color-scheme`. A rule for the setting of the system would not follow the choice.
  assert.doesNotMatch(style, /prefers-color-scheme/);
});
