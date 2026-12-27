# Dash frontend

The React screen that the driver sees. [Vite](https://vite.dev) builds it and
Vitest tests it. It gets its data from [dashd](../README.md) at
`ws://localhost:8001`.

```bash
npm ci --ignore-scripts
npm start        # dev server at http://localhost:3000
npm test         # unit and build tests
npm run build    # type-check, then write build/
```

After the build, run `npx playwright install --only-shell chromium` once
and `npm run test:smoke` to test the production files in Chromium at 800x480.
Playwright intercepts the dash WebSocket and sends synthetic frames. This
checks the browser without a running dashd. Test the Pi and real data separately.

With no dashd, press `D` for demo data. Press `Enter` for the next screen.

## Limits on the build

Two places use `build/`: the [car](../deploy/README.md) and the
[BeamNG mod](../../../../simulation/beamng/README.md#dash-screen).

- The Pi builds the app with the Node of its OS, which can be Node 18. Vite 7
  and later do not support Node 18, so Vite stays at version 6.
- BeamNG opens the page from its mod folder, with no web server. The script
  tag must be a classic script with a relative path. `build.test.ts` checks this.
- The browser on the car can be old. `vite.config.mts` sets the oldest
  JavaScript and CSS that the build can write.

npm 10 can stop with `Cannot read properties of null (reading 'edgesOut')`
when it makes a new `package-lock.json`. Use `npx npm@11 install` for that.
`npm ci` works with npm 9 and later.
