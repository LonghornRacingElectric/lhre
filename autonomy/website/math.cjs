// stdin: [[latex, display], ...]   stdout: [mathml, ...]
const temml = require('temml');
const items = JSON.parse(require('fs').readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(items.map(([t, d]) => temml.renderToString(t, { displayMode: d, throwOnError: true, annotate: false }))));
