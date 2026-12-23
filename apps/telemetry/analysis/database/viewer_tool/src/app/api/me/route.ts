import { NextRequest, NextResponse } from "next/server";
import { accessUser } from "@/lib/access";
import type { Me } from "@/lib/permissions";
import { permissionsOf } from "@/lib/withPermission";

export async function GET(req: NextRequest) {
  const user = accessUser(req.headers);
  let me: Me | null = null;
  if (user) me = { ...user, ...(await permissionsOf(user)) };
  return NextResponse.json(me, { headers: { "cache-control": "no-store" } });
}
