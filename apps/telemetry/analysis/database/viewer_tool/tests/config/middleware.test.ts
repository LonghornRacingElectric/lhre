// Pins which paths the auth middleware covers. The middleware requires a
// signed-in session on every path its matcher includes. A path is "open" when
// the matcher excludes it, so the middleware never runs there.
//
// The bug this guards against: the matcher once excluded all of `/api`, so
// every API route answered with no session. The fix excludes only `/api/auth`
// (NextAuth's own routes) and `/api/query` (Bearer-token gateway routes). This
// test reads the real matcher string from src/middleware.ts, so it fails if a
// later edit reopens `/api`.

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const source = readFileSync(
  fileURLToPath(new URL("../../src/middleware.ts", import.meta.url)),
  "utf-8",
);

function matcherPattern(): string {
  // Grab the single string inside `matcher: [ "..." ]`.
  const match = source.match(/matcher:\s*\[\s*"((?:[^"\\]|\\.)*)"\s*\]/);
  if (!match) throw new Error("could not find the matcher string in middleware.ts");
  // The file text escapes backslashes for a JS string literal. Undo that one
  // level so the pattern matches what Next compiles at runtime.
  return match[1].replace(/\\\\/g, "\\");
}

// Next treats each matcher entry as a full-path regex.
const matcher = new RegExp(`^${matcherPattern()}$`);
const covered = (path: string) => matcher.test(path);

describe("auth middleware matcher", () => {
  it("covers the API routes that carry writes and telemetry reads", () => {
    for (const path of [
      "/api/handshake",
      "/api/dash/messages",
      "/api/set-event-status",
      "/api/new-drive-day",
      "/api/motec/live/session-cache",
      "/api/reset-buffer",
      // A `.png` suffix must not exempt an API route: the day route reads
      // `date.split("-")`, so `2026-12-01-extra.png` resolves to 2026-12-01.
      "/api/motec/day/2026-12-01-extra.png",
    ]) {
      expect(covered(path), `${path} must require a session`).toBe(true);
    }
  });

  it("leaves NextAuth and the token gateway routes open", () => {
    for (const path of [
      "/api/auth/session",
      "/api/auth/callback/credentials",
      "/api/query",
      "/api/query/sessions",
      "/api/query/stream",
    ]) {
      expect(covered(path), `${path} must stay reachable without a session`).toBe(false);
    }
  });

  it("covers the pages and leaves the public login and assets open", () => {
    expect(covered("/"), "the home page must require a session").toBe(true);
    expect(covered("/dashboards"), "pages must require a session").toBe(true);
    expect(covered("/login"), "the login page must stay public").toBe(false);
    expect(covered("/favicon.ico"), "favicon must stay public").toBe(false);
    expect(covered("/logo.png"), "static images must stay public").toBe(false);
    expect(covered("/images/live.png"), "nested static images must stay public").toBe(false);
  });
});
