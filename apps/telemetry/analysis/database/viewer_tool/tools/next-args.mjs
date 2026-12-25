/** Arguments for the `next` command. */
export function nextArgs(mode, extra = []) {
  // `next` listens on every interface by default. Development has no sign-in,
  // and a deployed viewer is behind the sign-in proxy on the same computer. So
  // listen on this computer only, unless the caller names a hostname.
  const named = extra.some(a => /^(-H|--hostname)(=|$)/.test(a));
  return [mode, ...(mode === 'dev' ? ['--turbopack', '--port', '3001'] : []), ...(named ? [] : ['--hostname', '127.0.0.1']), ...extra];
}
