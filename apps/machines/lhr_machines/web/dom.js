// A page is a function from data to a tree of plain objects. `render` changes only what differs
// in the document, so an update keeps the scroll position, open rows, focus and selected text.
// Text from a machine can only become a text node here. Nothing in this folder parses HTML.
// A node carries a symbol, which no JSON can hold. So a record that looks like a node is not one.

const SVG = 'http://www.w3.org/2000/svg';

const NODE = Symbol('node');

/** A node, or a text. An object that `h` did not make has no text that a reader could use. */
const kid = k => k?.[NODE] || typeof k === 'string' ? k : typeof k === 'number' ? String(k) : 'unknown';

export function h(tag, attrs, ...kids) {
  return { [NODE]: true, tag, attrs: attrs || {}, kids: kids.flat(9).filter(k => k != null && k !== false && k !== '').map(kid) };
}

/** The address, or null if it could run code or leave for a site that we do not know. */
export function safeHref(url) {
  // A browser drops tabs and line ends, so `/<tab>/example.org` would leave the site.
  return /^(\/(?![/\\])|\?|#|https:\/\/github\.com\/)[^\x00-\x20\\]*$/.test(url) ? url : null;
}

// These characters turn the direction of the text around them, so that `gnp.exe` can read as `exe.png`.
const plain = text => text.replace(/[\u202a-\u202e\u2066-\u2069]/g, '\ufffd');

const fits = (node, kid) => typeof kid === 'object' ? node.vnode?.tag === kid.tag : node.nodeType === 3;

function setAttr(el, name, value, old) {
  if (['key', 'draw', 'after', 'own'].includes(name)) return;
  if (name === 'style') {
    // One property at a time, because a strict Content-Security-Policy forbids a style attribute.
    for (const k of Object.keys(old || {})) if (!(k in (value || {}))) el.style.removeProperty(k);
    for (const [k, v] of Object.entries(value || {})) if (v !== old?.[k]) el.style.setProperty(k, v);
  } else if (name.startsWith('on')) el[name] = value || null;
  else if (name === 'value') el.value = value ?? '';
  else {
    if (name === 'href' && value != null) value = safeHref(value);
    if (value == null || value === false) el.removeAttribute(name);
    else el.setAttribute(name, value === true ? '' : value);
  }
}

function patch(parent, kids, later, ns) {
  const old = [...parent.childNodes], keyed = new Map(), loose = [];
  for (const n of old) n.vnode?.attrs.key != null ? keyed.set(n.vnode.attrs.key, n) : loose.push(n);
  const next = kids.map(kid => {
    const key = kid.attrs?.key;
    if (key != null) {
      const n = keyed.get(key);
      if (!n || !fits(n, kid)) return null;
      keyed.delete(key);
      return n;
    }
    const i = loose.findIndex(n => fits(n, kid));
    return i < 0 ? null : loose.splice(0, i + 1)[i];
  });
  // Remove first. Then the nodes that stay are in place and do not move, so they keep the focus.
  const keep = new Set(next);
  for (const n of old) if (!keep.has(n)) n.remove();
  let at = parent.firstChild;
  kids.forEach((kid, i) => {
    let n = next[i];
    if (typeof kid !== 'object') {
      const text = plain(kid);
      if (!n) n = document.createTextNode(text);
      else if (n.data !== text) n.data = text;
    } else {
      const space = kid.tag === 'svg' ? SVG : ns;
      n ||= space ? document.createElementNS(space, kid.tag) : document.createElement(kid.tag);
      const was = n.vnode?.attrs || {};
      for (const k of Object.keys(was)) if (!(k in kid.attrs)) setAttr(n, k, null, was[k]);
      // The children come first, because a select takes its value from its options.
      if (!kid.attrs.draw && !kid.attrs.own) patch(n, kid.kids, later, space);
      for (const [k, v] of Object.entries(kid.attrs)) if (v !== was[k]) setAttr(n, k, v, was[k]);
      n.vnode = kid;
      if (kid.attrs.draw || kid.attrs.after) later.push(n);
    }
    if (n === at) at = at.nextSibling;
    else parent.insertBefore(n, at);
  });
}

/**
 * Make the children of `root` equal to `kids`. An element with `draw` gets its children from
 * `draw(width)`, when its width is known. `after(element)` runs when all is in place. With `own`,
 * `after` takes care of the children.
 */
export function render(root, kids) {
  const later = [];
  patch(root, h('', null, kids).kids, later, null);
  const widths = later.map(el => el.wide = el.clientWidth);
  later.forEach((el, i) => el.vnode.attrs.draw && patch(el, h('', null, el.vnode.attrs.draw(widths[i])).kids, [], null));
  for (const el of later) el.vnode.attrs.after?.(el);
}

/** Draw the charts again and nothing else, in the widths of the last `render`. So the axis can move in each picture. */
export function repaint(root) {
  for (const el of root.querySelectorAll('.plot')) if (el.vnode?.attrs.draw) patch(el, h('', null, el.vnode.attrs.draw(el.wide)).kids, [], null);
}
