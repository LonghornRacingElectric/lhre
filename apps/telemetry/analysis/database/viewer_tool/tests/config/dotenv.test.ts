// The viewer reads the repo-root .env (next.config.ts). Next.js loads a .env
// in this directory first, and dotenv does not replace a variable that is
// already set. A committed .env here therefore replaces the server's database
// and sign-in settings on the next production build.
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { devNull, tmpdir } from "node:os";
import { isAbsolute, join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

const viewerDir = fileURLToPath(new URL("../..", import.meta.url));
const repoRoot = fileURLToPath(new URL("../../../../../../..", import.meta.url));

function git(cwd: string, ...args: string[]): string {
  return execFileSync("git", args, { cwd, encoding: "utf8" });
}

// The output of `git check-ignore -v -n -z` for one path. Git exits with 1
// when no rule ignores the path, but it still prints the output.
function checkIgnore(cwd: string, path: string, env: NodeJS.ProcessEnv, options: string[] = []): string {
  try {
    return execFileSync("git", [...options, "check-ignore", "-v", "-n", "--no-index", "-z", "--stdin"], {
      cwd,
      env,
      encoding: "utf8",
      input: `${path}\0`,
    });
  } catch (error) {
    const { status, stdout } = error as { status?: number; stdout?: string };
    if (status === 1 && stdout !== undefined) return stdout;
    throw error;
  }
}

// True when a committed .gitignore ignores the path. A developer's global
// excludes file or .git/info/exclude must not make this pass. So turn off the
// global file, and check that the deciding rule comes from a tracked
// .gitignore. That check alone is not enough: core.excludesFile can name a
// tracked .gitignore by a relative path.
function ignored(cwd: string, path: string, env: NodeJS.ProcessEnv = process.env): boolean {
  const [source, , pattern] = checkIgnore(cwd, path, env, ["-c", `core.excludesFile=${devNull}`]).split("\0");
  // A repository rule comes from a tracked .gitignore, named by a relative
  // path. .git/info/exclude is not called .gitignore.
  const fromRepo = /(^|\/)\.gitignore$/.test(source) && !isAbsolute(source)
    && git(cwd, "ls-files", "--", `:(top)${source}`).trim() !== "";
  return fromRepo && !pattern.startsWith("!");
}

it("does not count a rule from a global excludes file", () => {
  // Many people call their global file .gitignore. Test it by an absolute
  // path, and by a relative path to a tracked .gitignore.
  const dir = mkdtempSync(join(tmpdir(), "dotenv-test-"));
  try {
    execFileSync("git", ["init", "-q", dir]);
    mkdirSync(join(dir, "sub"));
    writeFileSync(join(dir, "sub", ".gitignore"), "only-global-ignores-this\n");
    execFileSync("git", ["add", "-f", "sub/.gitignore"], { cwd: dir });
    for (const excludes of [join(dir, "sub", ".gitignore"), "sub/.gitignore"]) {
      const env = { ...process.env, GIT_CONFIG_COUNT: "1", GIT_CONFIG_KEY_0: "core.excludesFile", GIT_CONFIG_VALUE_0: excludes };
      // Without the override, git names the global file as the source.
      const [source] = checkIgnore(dir, "only-global-ignores-this", env).split("\0");
      expect(source, excludes).toBe(excludes);
      expect(ignored(dir, "only-global-ignores-this", env), excludes).toBe(false);
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

it("does not count a rule from .git/info/exclude", () => {
  const dir = mkdtempSync(join(tmpdir(), "dotenv-test-"));
  try {
    execFileSync("git", ["init", "-q", dir]);
    writeFileSync(join(dir, ".git", "info", "exclude"), "only-this-clone-ignores-this\n");
    const [source] = checkIgnore(dir, "only-this-clone-ignores-this", process.env).split("\0");
    expect(source).toBe(".git/info/exclude");
    expect(ignored(dir, "only-this-clone-ignores-this")).toBe(false);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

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
