// `npm run dev` warns when the installed packages differ from package-lock.json.
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";
import { outdatedPackage } from "../../tools/installed-packages.mjs";

let dir: string;
beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "viewer-packages-"));
  mkdirSync(join(dir, "node_modules"));
});
afterEach(() => rmSync(dir, { recursive: true, force: true }));

function write(wanted: object, installed: object) {
  const lock = { "": { version: "0.1.0" }, ...wanted };
  writeFileSync(join(dir, "package-lock.json"), JSON.stringify({ packages: lock }));
  writeFileSync(join(dir, "node_modules/.package-lock.json"), JSON.stringify({ packages: installed }));
}

it("finds no difference after npm ci", () => {
  // CI runs this suite right after `npm ci`. On your computer, a failure here
  // means that you must run `npm ci`.
  expect(outdatedPackage()).toBeNull();
});

it("names a package with another version", () => {
  write({ "node_modules/next": { version: "15.5.31" } }, { "node_modules/next": { version: "15.5.7" } });
  expect(outdatedPackage(dir)).toBe("next");
});

it("names a missing package, but not an optional one for another system", () => {
  write({ "node_modules/@next/swc-win32": { version: "1.0.0", optional: true }, "node_modules/a/node_modules/@b/c": { version: "1.0.0" } }, {});
  expect(outdatedPackage(dir)).toBe("@b/c");
});

it("reports a folder with no install", () => {
  write({}, {});
  rmSync(join(dir, "node_modules"), { recursive: true });
  expect(outdatedPackage(dir)).toBe("node_modules");
});
