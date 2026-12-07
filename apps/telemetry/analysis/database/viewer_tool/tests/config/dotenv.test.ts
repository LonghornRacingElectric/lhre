// The viewer reads the repo-root .env (next.config.ts). Next.js loads a .env
// in this directory first, and dotenv does not replace a variable that is
// already set. A committed .env here therefore replaces the server's database
// and sign-in settings on the next production build.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

const viewerDir = fileURLToPath(new URL("../..", import.meta.url));
const repoRoot = fileURLToPath(new URL("../../../../../../..", import.meta.url));

function git(cwd: string, ...args: string[]): string {
  return execFileSync("git", args, { cwd, encoding: "utf8" });
}

function ignored(cwd: string, path: string): boolean {
  try {
    git(cwd, "check-ignore", "-q", "--no-index", path);
    return true;
  } catch {
    return false;
  }
}

it("ignores every dotenv file in the viewer directory, but not templates", () => {
  for (const name of [".env", ".env.local", ".env.production", "config/.env"]) expect(ignored(viewerDir, name), name).toBe(true);
  expect(ignored(viewerDir, ".env.example")).toBe(false);
});

it("ignores dotenv files in every folder of the repository, but not templates", () => {
  // These paths are outside the viewer, so only the root .gitignore applies.
  for (const name of [".env", "apps/telemetry/stack/.env", "apps/telemetry/stack/.env.local"]) {
    expect(ignored(repoRoot, name), name).toBe(true);
  }
  expect(ignored(repoRoot, "apps/telemetry/stack/.env.example")).toBe(false);
});

it("tracks no dotenv file anywhere in the viewer directory", () => {
  const tracked = git(viewerDir, "ls-files", "--", ":(glob)**/.env*").split("\n").filter(Boolean);
  expect(tracked.filter((path) => path.split("/").pop() !== ".env.example")).toEqual([]);
});
