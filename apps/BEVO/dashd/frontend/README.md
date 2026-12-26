# Dash frontend

The React screen that the driver sees. [Vite](https://vite.dev) builds it and
Vitest tests it. It gets its data from [dashd](../README.md) at
`ws://localhost:8001`.

```bash
npm ci --ignore-scripts
npm start        # dev server at http://localhost:3000
npm test         # all tests, once
npm run build    # type-check, then write build/
```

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
