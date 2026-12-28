// Run the UI against the published COTA dataset without a bucket or a build.
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
const base = "https://orion-cota-replay.kumonaldenbridge.chatgpt.site/";
const read = (name) => readFile(new URL(name, import.meta.url));
const checksums = JSON.parse(await read("checksums.json"));
const pages = {
  "index.html": "text/html",
  "style.css": "text/css",
  "app.js": "text/javascript",
};
const port = 8615;
const host = "127.0.0.1";
const origin = "http://" + host + ":" + port;
createServer(async (req, res) => {
  if (
    req.headers.host !== host + ":" + port ||
    !["GET", "HEAD"].includes(req.method)
  )
    return res.writeHead(403).end();
  const key = new URL(req.url, origin).pathname.slice(1) || "index.html";
  try {
    if (Object.hasOwn(pages, key)) {
      const bytes = await read(key);
      return res
        .writeHead(200, { "Content-Type": pages[key] + "; charset=utf-8" })
        .end(bytes);
    }
    if (Object.hasOwn(checksums, key)) {
      // Data files are executable scripts. Only serve the original snapshot.
      const response = await fetch(base + key, {
        redirect: "error",
        signal: AbortSignal.timeout(30000),
      });
      if (!response.ok) throw Error("HTTP " + response.status);
      const bytes = Buffer.from(await response.arrayBuffer());
      if (createHash("sha256").update(bytes).digest("hex") !== checksums[key])
        throw Error("Unexpected data checksum");
      return res
        .writeHead(200, {
          "Content-Type": "text/javascript; charset=utf-8",
          "Cache-Control": "private, max-age=3600",
        })
        .end(bytes);
    }
    if (
      /^(media\/GX\d{6}\.mp4|data\/(R\d\d\.csv|orion\.csv\.gz|alignment\.json|orion-raw\.zip))$/.test(
        key,
      )
    ) {
      // Let the browser request video ranges directly from the host.
      return res.writeHead(307, { Location: base + key }).end();
    }
    res.writeHead(404).end();
  } catch (error) {
    console.error(key, error.message);
    res.writeHead(502).end("Cannot load the COTA snapshot.");
  }
}).listen(port, host, () => console.log(origin + "/"));
