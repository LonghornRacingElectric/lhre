// The viewer reads the repo-root .env (next.config.ts). Next.js loads a .env
// in this directory first, and dotenv does not replace a variable that is
// already set. A committed .env here therefore replaces the server's database
// and sign-in settings on the next production build.
import { execFileSync } from "node:child_process";
import { isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

const viewerDir = fileURLToPath(new URL("../..", import.meta.url));
const repoRoot = fileURLToPath(new URL("../../../../../../..", import.meta.url));

function git(cwd: string, ...args: string[]): string {
  return execFileSync("git", args, { cwd, encoding: "utf8" });
}

// True when a committed .gitignore ignores the path. A global excludes file or
// .git/info/exclude on a developer's computer must not make this pass, so
// check which file holds the deciding rule.
function ignored(cwd: string, path: string): boolean {
  const out = execFileSync("git", ["check-ignore", "-v", "-n", "--no-index", "-z", "--stdin"], {
    cwd,
    encoding: "utf8",
    input: `${path}\0`,
  }).split("\0");
  const [source, , pattern] = out;
  // A repository rule comes from a tracked .gitignore, named by a relative
  // path. A global excludes file is named by an absolute path, and it is not
  // tracked, even when it is also called .gitignore.
  const fromRepo = /(^|\/)\.gitignore$/.test(source) && !isAbsolute(source)
    && git(cwd, "ls-files", "--", `:(top)${source}`).trim() !== "";
  return fromRepo && !pattern.startsWith("!");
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
  const tracked = git(viewerDir, "ls-files", "-z", "--", ":(glob)**/.env*").split("\0").filter(Boolean);
  expect(tracked.filter((path) => path.split("/").pop() !== ".env.example")).toEqual([]);
});
