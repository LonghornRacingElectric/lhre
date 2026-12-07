// The viewer reads the repo-root .env (next.config.ts). Next.js loads a .env
// in this directory first, and dotenv does not replace a variable that is
// already set. A committed .env here therefore replaces the server's database
// and sign-in settings on the next production build.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

const viewerDir = fileURLToPath(new URL("../..", import.meta.url));

function git(...args: string[]): string {
  return execFileSync("git", args, { cwd: viewerDir, encoding: "utf8" });
}

function ignored(path: string): boolean {
  try {
    git("check-ignore", "-q", "--no-index", path);
    return true;
  } catch {
    return false;
  }
}

it("ignores every dotenv file in the viewer directory", () => {
  for (const name of [".env", ".env.local", ".env.production"]) expect(ignored(name), name).toBe(true);
});

it("tracks no dotenv file in the viewer directory", () => {
  expect(git("ls-files", "--", ".env*").trim()).toBe("");
});
