// Thin reverse-proxy from the viewer to the logsync worker service.
//
// Keeps the browser same-origin (no CORS) and requires the same sign-in as the
// pages. Streams responses through untouched so SSE
// (`/events`) and large file downloads (`/jobs/{id}/files/{name}`, `/archive`)
// work without buffering.
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

import { NextRequest } from "next/server";
import { accessUser } from "@/lib/access";
import { withPermission } from "@/lib/withPermission";

const LOGSYNC_URL = (process.env.LOGSYNC_URL ?? "http://localhost:8095").replace(/\/$/, "");

// Upstream headers worth surfacing to the browser.
const PASS_THROUGH = [
  "content-type",
  "content-disposition",
  "content-length",
  "cache-control",
  "x-accel-buffering",
];

async function proxy(req: NextRequest, path: string[]) {
  // src/middleware.ts checks this too. This route can delete log files, so it does not rely on that alone.
  if (!accessUser(req.headers)) {
    return new Response(JSON.stringify({ error: "sign in required" }), {
      status: 401,
      headers: { "content-type": "application/json" },
    });
  }

  const search = req.nextUrl.search; // includes leading '?'
  const target = `${LOGSYNC_URL}/${path.join("/")}${search}`;

  const init: RequestInit & { duplex?: "half" } = {
    method: req.method,
    headers: {},
    // upstream SSE/downloads can take a long while
    signal: req.signal,
  };

  if (req.method !== "GET" && req.method !== "HEAD") {
    const body = await req.text();
    if (body) {
      init.body = body;
      const ct = req.headers.get("content-type");
      (init.headers as Record<string, string>)["content-type"] =
        ct ?? "application/json";
    }
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch (e) {
    return new Response(
      JSON.stringify({ error: `logsync worker unreachable: ${String(e)}` }),
      { status: 502, headers: { "content-type": "application/json" } },
    );
  }

  const headers = new Headers();
  for (const h of PASS_THROUGH) {
    const v = upstream.headers.get(h);
    if (v) headers.set(h, v);
  }

  return new Response(upstream.body, { status: upstream.status, headers });
}

type Ctx = { params: Promise<{ path: string[] }> };

export async function GET(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export const POST = withPermission("driveday.edit", async function POST(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
});
export const PUT = withPermission("driveday.edit", async function PUT(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
});
export const DELETE = withPermission("driveday.edit", async function DELETE(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
});
