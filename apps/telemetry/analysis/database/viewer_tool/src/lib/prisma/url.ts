import { getSettings, type CarId } from "@/lib/motec/config";

/** The Prisma connection URL of a car database. With TLS on, Prisma checks the server certificate. */
export function prismaUrl(car: CarId): string {
  const settings = getSettings(car);
  const given = process.env[`${car.toUpperCase()}_DATABASE_URL`];
  const url = new URL(given || `postgresql://${settings.dbHost}:${settings.dbPort}/${settings.dbName}`);
  if (!given) {
    url.username = settings.dbUser;
    url.password = settings.dbPassword;
    url.searchParams.set("sslmode", settings.dbSslmode);
  }
  if (settings.dbSslmode !== "disable") {
    // By default Prisma accepts any certificate, also with sslmode=verify-full. It ignores the libpq name sslrootcert.
    url.searchParams.set("sslmode", "require");
    url.searchParams.set("sslaccept", "strict");
    if (settings.dbSslrootcert) url.searchParams.set("sslcert", settings.dbSslrootcert);
  }
  return url.toString();
}
