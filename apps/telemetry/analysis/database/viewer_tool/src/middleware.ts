import { NextRequest, NextResponse } from "next/server";
import { accessUser } from "@/lib/access";

// There is no `matcher`, so this runs for every path: pages, /api, static
// files and the image optimizer. A new route is closed until someone opens it here.
// Do not set `runtime: "nodejs"`. With Next 15.5.29, it makes POSTs of 1 MB or more fail with a 500.
export default function middleware(req: NextRequest) {
  if (accessUser(req.headers)) return NextResponse.next();
  // Scripts send QUERY_API_TOKEN to these routes. gatewayRequest checks its value.
  if (/^\/api\/query(\/|$)/.test(req.nextUrl.pathname) && req.headers.has("authorization")) return NextResponse.next();
  return NextResponse.json({ error: "Sign in at https://telemetry.lhre.org." }, { status: 401 });
}
