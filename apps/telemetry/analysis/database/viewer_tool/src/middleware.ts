import { withAuth } from "next-auth/middleware"
import { NextResponse } from 'next/server';

export default withAuth(
  function middleware(req) {
    // console.log("Middleware: ", req.nextUrl.pathname, req.nextauth.token);
  },
  {
    callbacks: {
      authorized: ({ token }) => !!token,
    },
  }
);

// The middleware runs on every path this matcher includes and requires a
// signed-in session there. It must run on the API too: `/api/**` carries
// drive-day writes, live-cache control and telemetry reads, so excluding all
// of `/api` left those open with no session. Only two prefixes stay excluded:
//   - `/api/auth`  — NextAuth's own sign-in/callback routes, which must be
//                    reachable before a session exists.
//   - `/api/query` — the Artemis query gateway routes, which authenticate a
//                    script with a Bearer token (see lib/query/gateway.ts) and
//                    must stay reachable for token clients, not only sessions.
// The `.png` exemption serves public images (for example the login page logo).
// It is anchored to non-`/api` paths: `(?!(?!api/).*\.png$)` exempts a `.png`
// path only when it does not start with `api/`. Without that anchor a request
// like `/api/motec/day/2026-12-01-extra.png` would skip the middleware, and
// the day route has no session check of its own, so it would leak telemetry.
// tests/config/middleware.test.ts pins which prefixes are and are not covered.
export const config = { matcher: ["/((?!api/auth|api/query|login|_next/static|_next/image|favicon.ico)(?!(?!api/).*\\.png$).*)"] };