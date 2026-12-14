import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer, type AddressInfo, type Server } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { TLSSocket } from "node:tls";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { getSettings } from "../../src/lib/motec/config";
import { ReadOnlyDatabase } from "../../src/lib/motec/db";
import { prismaUrl } from "../../src/lib/prisma/url";

/* With TLS on, the viewer must check who the database server is before it sends the password. The servers here
   speak just enough of the Postgres protocol to accept a login and to answer each query with no rows. */

let dir: string;
const servers: Server[] = [];
const logins: string[] = [];

function makeCert(name: string, altName: string) {
  execFileSync("openssl", [
    "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
    "-subj", `/CN=${name}`, "-addext", `subjectAltName=${altName}`,
    "-keyout", path.join(dir, `${name}.key`), "-out", path.join(dir, `${name}.crt`),
  ], { stdio: "ignore" });
}

async function startServer(name: string): Promise<number> {
  const key = readFileSync(path.join(dir, `${name}.key`));
  const cert = readFileSync(path.join(dir, `${name}.crt`));
  const server = createServer(socket => {
    socket.on("error", () => {});
    socket.once("data", () => {
      socket.write("S");
      const tls = new TLSSocket(socket, { isServer: true, key, cert });
      tls.on("error", () => {});
      tls.once("data", () => {
        logins.push(name);
        tls.write(Buffer.from("R\0\0\0\x08\0\0\0\0Z\0\0\0\x05I", "latin1"));
        tls.on("data", () => tls.write(Buffer.from("C\0\0\0\x0dSELECT 0\0Z\0\0\0\x05I", "latin1")));
      });
    });
  });
  servers.push(server);
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  return (server.address() as AddressInfo).port;
}

beforeAll(() => {
  dir = mkdtempSync(path.join(tmpdir(), "db-tls-"));
  makeCert("by-address", "IP:127.0.0.1");
  makeCert("other-host", "DNS:localhost");
});
afterEach(() => { vi.unstubAllEnvs(); logins.length = 0; });
afterAll(() => { servers.forEach(server => server.close()); rmSync(dir, { recursive: true, force: true }); });

describe("database TLS", () => {
  // Pools are kept per host and port, so each case starts its own server.
  async function query(cert: string, env: Record<string, string>) {
    const port = await startServer(cert);
    vi.stubEnv("ORION_DATABASE_URL", "");
    vi.stubEnv("ORION_DB_HOST", "127.0.0.1");
    vi.stubEnv("ORION_DB_PORT", String(port));
    vi.stubEnv("ORION_DB_PASSWORD", "test");
    for (const [name, value] of Object.entries(env)) vi.stubEnv(name, value.replace("PORT", String(port)));
    return new ReadOnlyDatabase(getSettings("orion")).query("SELECT 1");
  }

  it.each(["require", "prefer", "verify-full"])("refuses a certificate from an unknown CA with sslmode %s", async sslmode => {
    await expect(query("by-address", { ORION_DB_SSLMODE: sslmode })).rejects.toThrow(/self-signed certificate/);
    expect(logins).toEqual([]);
  });

  it("connects when the CA file is given", async () => {
    const ca = path.join(dir, "by-address.crt");
    expect(await query("by-address", { ORION_DB_SSLMODE: "require", ORION_DB_SSLROOTCERT: ca })).toEqual([]);
    expect(await query("by-address", {
      ORION_DATABASE_URL: `postgres://viewer:test@127.0.0.1:PORT/orion?sslmode=require&sslrootcert=${encodeURIComponent(ca)}`,
    })).toEqual([]);
    expect(logins).toEqual(["by-address", "by-address"]);
  });

  it("refuses a trusted certificate that is for a different host", async () => {
    await expect(query("other-host", {
      ORION_DB_SSLMODE: "require", ORION_DB_SSLROOTCERT: path.join(dir, "other-host.crt"),
    })).rejects.toThrow(/does not match certificate/);
    expect(logins).toEqual([]);
  });
});

describe("CA file setting", () => {
  it("is separate for each car", () => {
    vi.stubEnv("ARTEMIS_DATABASE_URL", "");
    vi.stubEnv("ORION_DB_SSLROOTCERT", "/ca/orion.pem");
    vi.stubEnv("ARTEMIS_DB_SSLROOTCERT", "/ca/artemis.pem");
    expect(getSettings("orion").dbSslrootcert).toBe("/ca/orion.pem");
    expect(getSettings("artemis").dbSslrootcert).toBe("/ca/artemis.pem");
  });
});

describe("Prisma connection URL", () => {
  it("does not change when TLS is off", () => {
    vi.stubEnv("ORION_DATABASE_URL", "");
    vi.stubEnv("ORION_DB_HOST", "db.test");
    vi.stubEnv("ORION_DB_PASSWORD", "p@ss");
    expect(prismaUrl("orion")).toBe("postgresql://analysis:p%40ss@db.test:5432/orion?sslmode=disable");
    vi.stubEnv("ORION_DATABASE_URL", "postgres://u:p%40ss@db.test:1234/orion?connect_timeout=5");
    expect(prismaUrl("orion")).toBe("postgres://u:p%40ss@db.test:1234/orion?connect_timeout=5");
  });

  it("makes Prisma check the certificate when TLS is on", () => {
    vi.stubEnv("ORION_DATABASE_URL", "");
    vi.stubEnv("ORION_DB_SSLMODE", "verify-full");
    const params = () => Object.fromEntries(new URL(prismaUrl("orion")).searchParams);
    expect(params()).toEqual({ sslmode: "require", sslaccept: "strict" });
    vi.stubEnv("ORION_DATABASE_URL", "postgres://u:p@db.test/orion?sslmode=require&sslaccept=accept_invalid_certs&sslrootcert=/ca.pem");
    expect(params()).toEqual({ sslmode: "require", sslaccept: "strict", sslcert: "/ca.pem", sslrootcert: "/ca.pem" });
  });
});
