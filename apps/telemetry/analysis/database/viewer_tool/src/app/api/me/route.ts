import { NextRequest, NextResponse } from "next/server";
import { accessUser } from "@/lib/access";
import type { Me } from "@/lib/permissions";
import { permissionsOf } from "@/lib/withPermission";

export async function GET(req: NextRequest) {
  const user = accessUser(req.headers);
  let me: Me | null = null;
  if (user) {
    try {
      me = { ...user, permissions: await permissionsOf(user) };
    } catch (error) {
      console.error("Cannot read access_rule:", error);
      me = { ...user, permissions: [], accessError: "The viewer cannot read its access rules." };
    }
  }
  return NextResponse.json(me, { headers: { "cache-control": "no-store" } });
}
