// What a click on the button does, and what the browser keeps. The script runs here as a browser runs it, in a small stand-in.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const read = name => readFileSync(new URL(name, import.meta.url), 'utf8');
/** A page that opens with this system setting and this storage. Null is a browser that forbids it. */
function open(dark, storage) {
  const on = {}, root = { dataset: {} }, system = { matches: dark, addEventListener: (_, f) => { on.system = f; } };
  const page = {
    root, told: 0, document: { documentElement: root }, matchMedia: () => system, addEventListener: (name, f) => { on[name] = f; },
    get localStorage() {
      if (!storage) throw new Error('forbidden');
      return { getItem: k => storage[k] ?? null, setItem: (k, v) => { storage[k] = v; }, removeItem: k => { delete storage[k]; } };
    },
    setSystem: to => { system.matches = to; on.system(); }, otherTab: event => on.storage(event),
  };
  page.window = page;
  vm.runInNewContext(read('theme.js'), page);
  page.theme.watch(() => page.told++);
  page.shown = () => root.dataset.scheme;
  return page;
}

test('without a choice the site follows the system', () => {
  for (const dark of [false, true]) {
    const page = open(dark, {});
    assert.equal(page.theme.isDark(), dark);
    page.setSystem(!dark);
    assert.deepEqual([page.theme.isDark(), page.told], [!dark, 1]);
  }
});

test('a click changes it, and the next page and a change of the system keep the choice', () => {
  for (const [dark, one, other] of [[false, 'light', 'dark'], [true, 'dark', 'light']]) {
    const storage = {}, page = open(dark, storage);
    page.theme.change();
    assert.deepEqual([page.shown(), page.told, open(dark, storage).shown()], [other, 1, other]);
    page.setSystem(!dark);
    page.setSystem(dark);
    assert.equal(page.shown(), other);
    page.theme.change();
    assert.deepEqual([page.shown(), storage], [one, {}]); // it follows the system again
    page.setSystem(!dark);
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
  page.otherTab({ key: 'color-scheme', newValue: 'dark' });
  page.otherTab({ key: 'something else', newValue: 'light' });
  assert.deepEqual([page.shown(), page.told], ['dark', 1]);
  page.otherTab({ key: null, newValue: null }); // the other tab deleted everything
  assert.equal(page.shown(), 'light');
});

test('the script runs before the styles, and nothing else asks the system', () => {
  const frame = read('template.html');
  assert.ok(frame.indexOf('{{theme}}') > 0 && frame.indexOf('{{theme}}') < frame.indexOf('rel="stylesheet"'));
  const pages = readdirSync(new URL('pages', import.meta.url)).map(key => `pages/${key}/page.html`);
  assert.ok(pages.length > 5);
  for (const file of ['site.css', 'core.js', 'chart.js', ...pages]) assert.ok(!read(file).includes('prefers-color-scheme'), file);
});
