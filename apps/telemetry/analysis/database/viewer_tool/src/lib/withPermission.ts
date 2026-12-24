// Server side of the access matrix. The middleware runs on the Edge runtime and cannot read
// Postgres, so each write route wraps its handler in withPermission. tests/access/routes.test.ts
// fails if a write route has no wrapper and is not on its open list.

import { NextRequest, NextResponse } from "next/server";
import pool from "@/lib/db-telemetry";
import { accessUser, type AccessUser } from "@/lib/access";
import { resolvePermissions, subjectsOf, type AccessRule, type Permission } from "@/lib/permissions";

// pg accepts a time limit on one query, but its type does not have it. The other queries on this
// pool can take longer than 2 s, so the limit is not on the pool.
const QUERY_LIMIT = { query_timeout: 2000 };

/**
 * What this person may do now. If Postgres does not answer in time, or the access_rule table is not
 * there, the default matrix applies and `accessError` is set. The race plan and the dash libraries
 * are files, so the telemetry team can still change them when Postgres stops at the track. The
 * defaults keep every person outside the team away from the car. A deny row does not apply until
 * Postgres is back.
 */
// ponytail: one small query for each write and each /api/me. Add a short cache if writes become frequent.
export async function permissionsOf(user: AccessUser): Promise<{ permissions: Permission[]; accessError?: string }> {
  try {
    const { rows } = await pool.query<AccessRule>({
      text: "SELECT subject, permission, effect FROM access_rule WHERE subject = ANY($1)",
      values: [subjectsOf(user)],
      ...QUERY_LIMIT,
    });
    return { permissions: resolvePermissions(user, rows) };
  } catch (error) {
    console.error("Cannot read access_rule. The default matrix applies:", error);
    return {
      permissions: resolvePermissions(user, []),
      accessError: "The viewer cannot read its access rules, so the default matrix applies. Do step 3 of apps/telemetry/stack/oauth2_proxy/README.md.",
    };
  }
}

/** The response that refuses this request, or null if the person has the permission. */
export async function refusal(req: NextRequest, permission: Permission): Promise<Response | null> {
  const user = accessUser(req.headers);
  if (!user) return NextResponse.json({ error: "Sign in at https://telemetry.lhre.org." }, { status: 401 });
  const { permissions } = await permissionsOf(user);
  if (permissions.includes(permission)) return null;
  return NextResponse.json({ error: `You need the ${permission} permission. Ask the telemetry team.` }, { status: 403 });
}

/** Run the handler only for a person with the permission. */
export function withPermission<Rest extends unknown[]>(
  permission: Permission,
  handler: (req: NextRequest, ...rest: Rest) => Response | Promise<Response>,
) {
  return async (req: NextRequest, ...rest: Rest): Promise<Response> =>
    (await refusal(req, permission)) ?? handler(req, ...rest);
}
