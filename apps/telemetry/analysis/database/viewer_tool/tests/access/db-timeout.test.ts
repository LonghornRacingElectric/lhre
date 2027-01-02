import { once } from "node:events";
import { createServer, type AddressInfo, type Server, type Socket } from "node:net";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PERMISSIONS } from "../../src/lib/permissions";

/*
 * The time limits on Postgres, against a small server that speaks the Postgres protocol. A server that
 * refuses the connection fails at once. One that accepts it and does not answer needs a limit.
 * The sockets are real and only the timers are fake, so no test waits 2 s.
 */

const message = (type: string, body = Buffer.alloc(0)) => {
  const length = Buffer.alloc(4);
  length.writeInt32BE(body.length + 4);
  return Buffer.concat([Buffer.from(type), length, body]);
};
const READY = message("Z", Buffer.from("I"));
const SIGNED_IN = Buffer.concat([message("R", Buffer.alloc(4)), READY]);
const NO_ROWS = Buffer.concat([message("1"), message("2"), message("n"), message("C", Buffer.from("SELECT 0\0")), READY]);

const lead = { name: "lead", teams: ["telemetry"] };
const driver = { name: "driver", teams: [] };
let server: Server;
let sockets: Socket[];

/** Load the viewer's pool and permission check against a new server. */
async function start(onConnection: (socket: Socket) => void) {
  sockets = [];
  server = createServer((socket) => {
    sockets.push(socket.on("error", () => {}));
    onConnection(socket);
  });
  await once(server.listen(0, "127.0.0.1"), "listening");
  vi.stubEnv("TELEMETRY_DATABASE_URL", `postgresql://viewer@127.0.0.1:${(server.address() as AddressInfo).port}/telemetry`);
  vi.resetModules();
  delete (globalThis as { pool?: unknown }).pool;
  const { permissionsOf } = await import("../../src/lib/withPermission");
  const { default: pool } = await import("../../src/lib/db-telemetry");
  pool.on("error", () => {}); // The cleanup closes a connection that the pool still holds.
  return { permissionsOf, pool };
}

/** True if the promise is still open after the waiting I/O. */
async function waits(promise: Promise<unknown>) {
  let settled = false;
  promise.then(() => (settled = true), () => (settled = true));
  for (let i = 0; i < 20; i++) await new Promise(setImmediate);
  return !settled;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  sockets.forEach((socket) => socket.destroy());
  server.close();
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("a Postgres that accepts connections and does not answer", () => {
  it("gives the default matrix 2 s after the connection opens", async () => {
    const connected = Promise.withResolvers<void>();
    const { permissionsOf } = await start((socket) => socket.once("data", () => connected.resolve()));
    const answer = permissionsOf(lead);
    await connected.promise;
    vi.advanceTimersByTime(1999);
    expect(await waits(answer)).toBe(true);
    vi.advanceTimersByTime(1);
    expect(await answer).toEqual({ permissions: [...PERMISSIONS], accessError: expect.stringContaining("default matrix") });
  });

  it("gives the default matrix 2 s after a query that gets no answer", async () => {
    const asked = Promise.withResolvers<void>();
    const { permissionsOf } = await start((socket) => {
      socket.once("data", () => {
        socket.write(SIGNED_IN);
        socket.once("data", () => asked.resolve());
      });
    });
    const answer = permissionsOf(driver);
    await asked.promise;
    vi.advanceTimersByTime(1999);
    expect(await waits(answer)).toBe(true);
    vi.advanceTimersByTime(1);
    expect(await answer).toEqual({ permissions: ["driveday.edit"], accessError: expect.stringContaining("default matrix") });
  });
});

it("does not stop a long query of another route", async () => {
  const asked = Promise.withResolvers<Socket>();
  const { pool } = await start((socket) => {
    socket.once("data", () => {
      socket.write(SIGNED_IN);
      socket.once("data", () => asked.resolve(socket));
    });
  });
  const answer = pool.query("SELECT day_id FROM drive_day WHERE day_id = $1", [1]);
  const socket = await asked.promise;
  vi.advanceTimersByTime(60_000);
  expect(await waits(answer)).toBe(true);
  socket.write(NO_ROWS);
  expect((await answer).rows).toEqual([]);
});
