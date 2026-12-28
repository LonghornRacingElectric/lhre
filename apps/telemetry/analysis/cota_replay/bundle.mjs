// Generate a single Worker module with the UI and run index embedded.
import { readFile, writeFile } from "node:fs/promises";
const [indexPath, out] = process.argv.slice(2);
if (!indexPath || !out)
  throw Error("Usage: node bundle.mjs PATH_TO_INDEX_DATA_JS OUTPUT_MJS");
const read = (name) => readFile(new URL(name, import.meta.url), "utf8");
const assets = { "index-data.js": await readFile(indexPath, "utf8") };
for (const name of ["app.js", "index.html", "style.css"])
  assets[name] = await read(name);
await writeFile(
  out,
  (await read("worker.mjs")) +
    "\nexport default replay(" +
    JSON.stringify(assets) +
    ");\n",
);
