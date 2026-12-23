// Server side of the access matrix. The middleware runs on the Edge runtime and cannot read
// Postgres, so each write route wraps its handler in withPermission. tests/access/routes.test.ts
// fails if a write route has no wrapper and is not on its open list.

import { NextRequest, NextResponse } from "next/server";
import pool from "@/lib/db-telemetry";
import { accessUser, type AccessUser } from "@/lib/access";
import { resolvePermissions, subjectsOf, type AccessRule, type Permission } from "@/lib/permissions";

/** What this person may do now. Throws if Postgres or the access_rule table is not there. */
// ponytail: one small query for each write and each /api/me. Add a short cache if writes become frequent.
export async function permissionsOf(user: AccessUser): Promise<Permission[]> {
  const { rows } = await pool.query<AccessRule>(
    "SELECT subject, permission, effect FROM access_rule WHERE subject = ANY($1)",
    [subjectsOf(user)],
  );
  return resolvePermissions(user, rows);
}

/** The response that refuses this request, or null if the person has the permission. */
export async function refusal(req: NextRequest, permission: Permission): Promise<Response | null> {
  const user = accessUser(req.headers);
  if (!user) return NextResponse.json({ error: "Sign in at https://telemetry.lhre.org." }, { status: 401 });
  let permissions: Permission[];
  try {
    permissions = await permissionsOf(user);
  } catch (error) {
    // Fail closed: with no rules, the viewer cannot know about a deny.
    console.error("Cannot read access_rule:", error);
    return NextResponse.json(
      { error: "The viewer cannot read its access rules. Do step 3 of apps/telemetry/stack/oauth2_proxy/README.md." },
      { status: 503 },
    );
  }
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
