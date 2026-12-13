// oauth2-proxy stands in front of the viewer and signs people in with GitHub
// (ADR-042). The viewer only checks that a request came through that proxy. It
// has no passwords, users or sessions of its own.

export interface AccessUser {
  name: string;
  isAdmin: boolean;
}

// Members of this GitHub team are admins. The proxy sends each team as `Org:team`.
const ADMIN_TEAM = "LonghornRacingElectric:telemetry";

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
    return process.env.NODE_ENV === "development" ? { name: "local", isAdmin: true } : null;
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
  const teams = (headers.get("x-forwarded-groups") ?? "").split(/,\s*/);
  return { name: decoded.slice(0, colon), isAdmin: teams.includes(ADMIN_TEAM) };
}
