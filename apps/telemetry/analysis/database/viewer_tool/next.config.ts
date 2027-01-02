import type { NextConfig } from "next";

import path from 'path';
import dotenv from 'dotenv';

// Load the repo-root .env (shared with the docker compose stack)
dotenv.config({ path: path.resolve(__dirname, '../../../../../.env') });

const {
  POSTGRES_USER,
  POSTGRES_PASSWORD,
  POSTGRES_HOST,
  POSTGRES_PORT,
  POSTGRES_DB,
} = process.env;

if (POSTGRES_USER && POSTGRES_PASSWORD && POSTGRES_DB) {
  process.env.TELEMETRY_DATABASE_URL = `postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${POSTGRES_HOST}:${POSTGRES_PORT}/${POSTGRES_DB}?schema=public`;
} else {
  console.warn(
    "⚠️ Missing database env vars: POSTGRES_USER, POSTGRES_PASSWORD, or POSTGRES_DB"
  );
}

const nextConfig: NextConfig = {
  /* config options here */
  compress: false, // Disable compression to prevent buffering of SSE
  // The optimizer reads the source image without the sign-in headers, so src/middleware.ts refuses it.
  images: { unoptimized: true },
  // Next cuts a body off at this size when middleware runs. The default is 10 MB, and a live session save can be larger.
  experimental: { middlewareClientMaxBodySize: "100mb" },
};

export default nextConfig;
