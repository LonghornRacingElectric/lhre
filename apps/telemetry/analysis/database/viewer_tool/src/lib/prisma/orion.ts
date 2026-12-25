import { PrismaClient } from "../../../.prisma/orion-client";
import { prismaUrl } from "./url";
declare global { var orion_prisma: PrismaClient | undefined; }
if (!global.orion_prisma) {
  global.orion_prisma = new PrismaClient({ datasources: { db: { url: prismaUrl("orion") } } });
}
const client: PrismaClient = global.orion_prisma!;
export default client;
