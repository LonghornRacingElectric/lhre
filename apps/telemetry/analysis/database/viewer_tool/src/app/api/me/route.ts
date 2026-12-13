import { NextRequest, NextResponse } from "next/server";
import { accessUser } from "@/lib/access";

export function GET(req: NextRequest) {
  return NextResponse.json(accessUser(req.headers), { headers: { "cache-control": "no-store" } });
}
