// The sign-in proxy stands in front of the viewer, signs people in with GitHub
// and says who is on the telemetry team (ADR-045). The viewer only checks that a
// request came through that proxy. It has no passwords or sessions of its own.
// What each person may do is in permissions.ts.

import { TELEMETRY, type Member } from "./permissions";

export type AccessUser = Member;

const ORG = "longhornracingelectric";

/**
 * The person's teams. oauth2-proxy reads them from GitHub at sign-in and nginx passes them as
 * `org:team` in X-Telemetry-Teams. nginx checks the telemetry team again on each request, so that
 * team comes only from the role. A team list can be up to 24 h old, but a removal from the
 * telemetry team applies within 1 min.
 */
function teamsOf(headers: Headers): string[] {
  const teams = (headers.get("x-telemetry-teams") ?? "")
    .split(",")
    .map((group) => group.trim().toLowerCase())
    .filter((group) => group.startsWith(`${ORG}:`))
    .map((group) => group.slice(ORG.length + 1))
    .filter((team) => team && team !== TELEMETRY);
  if (headers.get("x-telemetry-role") === "Admin") teams.push(TELEMETRY);
  return [...new Set(teams)];
}

/** Compare in constant time. The middleware runs on the Edge runtime, which has no `node:crypto`. */
function sameText(a: string, b: string): boolean {
  let different = a.length ^ b.length;
  for (let i = 0; i < b.length; i++) different |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return different === 0;
}

/** Who sent a request, or null if it did not come through the sign-in proxy. */
export function accessUser(headers: Headers): AccessUser | null {
  const secret = process.env.SIGN_IN_PROXY_SECRET;
  if (!secret) {
    // `next build` fixes NODE_ENV, so a deployed viewer with no secret refuses everyone.
    return process.env.NODE_ENV === "development" ? { name: "local", teams: [TELEMETRY] } : null;
  }
  // The proxy sends `Basic <GitHub login>:<secret>`. It replaces these headers if the browser sent its own.
  const encoded = headers.get("authorization")?.match(/^Basic (\S+)$/)?.[1];
  if (!encoded) return null;
  let decoded: string;
  try {
    decoded = atob(encoded);
  } catch {
    return null;
  }
  const colon = decoded.indexOf(":");
  if (colon < 1 || !sameText(decoded.slice(colon + 1), secret)) return null;
  return { name: decoded.slice(0, colon), teams: teamsOf(headers) };
}
