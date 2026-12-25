// The rows of the access matrix, for /admin/access. Only a person with access.manage can read or
// change them. A row replaces the default for one cell (permissions.ts).
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

import { NextRequest, NextResponse } from "next/server";
import pool from "@/lib/db-telemetry";
import { accessUser } from "@/lib/access";
import { isLocked, isPermission, SUBJECT } from "@/lib/permissions";
import { withPermission } from "@/lib/withPermission";

const noStore = { headers: { "cache-control": "no-store" } };
const fail = (error: string) => NextResponse.json({ error }, { status: 400 });

export const GET = withPermission("access.manage", async function GET() {
  const { rows } = await pool.query(
    "SELECT subject, permission, effect, changed_by, changed_at FROM access_rule ORDER BY subject, permission",
  );
  return NextResponse.json({ rows }, noStore);
});

/** Set one cell. Body: `{ subject, permission, effect }`. */
export const PUT = withPermission("access.manage", async function PUT(req: NextRequest) {
  const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
  const subject = typeof body.subject === "string" ? body.subject.trim().toLowerCase() : "";
  const { permission, effect } = body;
  if (!SUBJECT.test(subject)) return fail("The subject must be org, team:<team slug> or user:<GitHub login>.");
  if (!isPermission(permission)) return fail("Unknown permission.");
  if (effect !== "allow" && effect !== "deny" && effect !== "inherit") return fail("The effect must be allow, deny or inherit.");
  if (subject === "org" && effect === "inherit") return fail("The org row has nothing to inherit from. Choose allow or deny.");
  if (isLocked(subject, permission)) return fail("The telemetry team always has access.manage.");
  const { rows } = await pool.query(
    `INSERT INTO access_rule (subject, permission, effect, changed_by, changed_at)
     VALUES ($1, $2, $3, $4, now())
     ON CONFLICT (subject, permission)
     DO UPDATE SET effect = EXCLUDED.effect, changed_by = EXCLUDED.changed_by, changed_at = EXCLUDED.changed_at
     RETURNING subject, permission, effect, changed_by, changed_at`,
    [subject, permission, effect, accessUser(req.headers)?.name ?? "unknown"],
  );
  return NextResponse.json(rows[0], noStore);
});
