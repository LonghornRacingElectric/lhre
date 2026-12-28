const types = {
  html: "text/html; charset=utf-8",
  css: "text/css; charset=utf-8",
  js: "text/javascript; charset=utf-8",
  mp4: "video/mp4",
  zip: "application/zip",
  gz: "application/gzip",
  csv: "text/csv; charset=utf-8",
  json: "application/json",
};
const plain = (status) => new Response(null, { status });
const allowed =
  /^(?:data\/(?:[RB]\d\d\.js|R\d\d\.csv|orion-raw\.zip|orion\.csv\.gz|alignment\.json)|media\/GX0[12]01[67]\d\.mp4)$/;
export function replay(assets) {
  return {
    async fetch(req, env) {
      const url = new URL(req.url),
        key = url.pathname.slice(1) || "index.html";
      if (!["GET", "HEAD"].includes(req.method)) return plain(405);
      const head = req.method === "HEAD";
      const headers = new Headers({
        "Content-Type":
          types[key.split(".").pop()] || "application/octet-stream",
        "X-Content-Type-Options": "nosniff",
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
      });
      if (Object.hasOwn(assets, key)) {
        headers.set("Cache-Control", "no-cache");
        return new Response(head ? null : assets[key], { headers });
      }
      if (!allowed.test(key)) return plain(404);
      if (/\.(zip|gz|csv)$/.test(key))
        headers.set(
          "Content-Disposition",
          'attachment; filename="' + key.slice(5) + '"',
        );
      const store = env.BUCKET,
        meta = await store.head(key);
      if (!meta) return plain(404);
      const { size, httpEtag } = meta;
      headers.set("ETag", httpEtag);
      headers.set("Accept-Ranges", "bytes");
      headers.set("Cache-Control", "public, max-age=86400");
      if (req.headers.get("If-None-Match") === httpEtag)
        return new Response(null, { status: 304, headers });
      const match =
        !head && /^bytes=(\d*)-(\d*)$/.exec(req.headers.get("Range") || "");
      let offset = 0,
        end = size - 1;
      if (match) {
        if (match[1]) {
          offset = Number(match[1]);
          if (match[2]) end = Math.min(end, Number(match[2]));
        } else offset = Math.max(0, size - Number(match[2]));
        if (offset > end) {
          headers.set("Content-Range", "bytes */" + size);
          return new Response(null, { status: 416, headers });
        }
        headers.set(
          "Content-Range",
          "bytes " + offset + "-" + end + "/" + size,
        );
      }
      const length = end - offset + 1;
      headers.set("Content-Length", String(length));
      const obj = head
        ? null
        : await store.get(key, match ? { range: { offset, length } } : {});
      return new Response(obj?.body || null, {
        headers,
        status: match ? 206 : 200,
      });
    },
  };
}
