// server_devtool.sh type-checks with tsconfig.deploy-check.json before a
// deploy. It must check the same sources as tsconfig.json, but not the live
// build's .next/types: those may import routes that the new change removed,
// and next build regenerates them anyway.
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { expect, it } from "vitest";

const viewerDir = fileURLToPath(new URL("../..", import.meta.url));

function parse(dir: string, name: string) {
  const config = ts.getParsedCommandLineOfConfigFile(join(dir, name), {}, {
    ...ts.sys,
    onUnRecoverableConfigFileDiagnostic: (d) => {
      throw new Error(ts.flattenDiagnosticMessageText(d.messageText, "\n"));
    },
  });
  if (!config) throw new Error(`cannot read ${name}`);
  return config;
}

it("includes what tsconfig.json includes, except .next/types", () => {
  const base = parse(viewerDir, "tsconfig.json").raw.include as string[];
  const check = parse(viewerDir, "tsconfig.deploy-check.json").raw.include as string[];
  expect(check).toEqual(base.filter((pattern) => !pattern.startsWith(".next/")));
});

it("leaves out a stale .next/types validator that tsconfig.json picks up", () => {
  const dir = mkdtempSync(join(tmpdir(), "viewer-tsconfig-"));
  for (const name of ["tsconfig.json", "tsconfig.deploy-check.json"]) {
    writeFileSync(join(dir, name), ts.sys.readFile(join(viewerDir, name)) ?? "");
  }
  mkdirSync(join(dir, "src"));
  writeFileSync(join(dir, "src", "page.ts"), "export const page = 1;\n");
  mkdirSync(join(dir, ".next", "types"), { recursive: true });
  writeFileSync(join(dir, ".next", "types", "validator.ts"), 'import "../../src/removed-route";\n');

  const stale = (name: string) => parse(dir, name).fileNames.some((file) => file.includes("/.next/types/"));
  expect(stale("tsconfig.json")).toBe(true);
  expect(stale("tsconfig.deploy-check.json")).toBe(false);
});
