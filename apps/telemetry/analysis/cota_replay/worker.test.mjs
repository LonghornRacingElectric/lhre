import assert from "node:assert/strict";
import test from "node:test";
import { replay } from "./worker.mjs";

const video = new Uint8Array([1, 2, 3, 4, 5, 6, 7]);
const key = "media/GX010162.mp4";
const BUCKET = {
  head(name) {
    return name === key ? { size: video.length, httpEtag: '"demo"' } : null;
  },
  get(name, { range }) {
    return {
      body: range
        ? video.slice(range.offset, range.offset + range.length)
        : video,
    };
  },
};
const viewer = replay({ "index.html": "viewer" });
const request = (path, method = "GET", headers = {}) =>
  viewer.fetch(
    new Request("https://example.test/" + path, { method, headers }),
    { BUCKET },
  );
test("The viewer serves the page and rejects changes and unknown files", async () => {
  assert.equal(await (await request("")).text(), "viewer");
  assert.equal((await request(key, "POST")).status, 405);
  assert.equal((await request("worker.mjs")).status, 404);
  assert.equal((await request("data/R01.js")).status, 404);
});
test("The player can inspect a clip before it selects a range", async () => {
  const result = await request(key, "HEAD");
  assert.equal(result.headers.get("content-type"), "video/mp4");
  assert.equal(result.headers.get("content-length"), "7");
  assert.equal(result.body, null);
  assert.deepEqual(
    new Uint8Array(await (await request(key)).arrayBuffer()),
    video,
  );
});
test("Seeking returns the requested bytes including the end byte", async () => {
  for (const [range, span, expected] of [
    ["2-4", "2-4", [3, 4, 5]],
    ["5-", "5-6", [6, 7]],
    ["-3", "4-6", [5, 6, 7]],
    ["6-10", "6-6", [7]],
  ]) {
    const result = await request(key, "GET", { Range: "bytes=" + range });
    assert.equal(result.status, 206);
    assert.equal(result.headers.get("content-range"), "bytes " + span + "/7");
    assert.deepEqual([...new Uint8Array(await result.arrayBuffer())], expected);
  }
});
test("Impossible and reversed ranges return 416", async () => {
  for (const range of ["7-", "3-1", "-0"]) {
    const result = await request(key, "GET", { Range: "bytes=" + range });
    assert.equal(result.status, 416);
    assert.equal(result.headers.get("content-range"), "bytes */7");
  }
});
