import { PrismaClient } from "../../../.prisma/artemis-client";
import { prismaUrl } from "./url";

declare global {
  var artemis_prisma: PrismaClient | undefined;
}

if (!global.artemis_prisma) {
  global.artemis_prisma = new PrismaClient({ datasources: { db: { url: prismaUrl("artemis") } } });
}

const artemisPrisma: PrismaClient = global.artemis_prisma!;
export default artemisPrisma;
