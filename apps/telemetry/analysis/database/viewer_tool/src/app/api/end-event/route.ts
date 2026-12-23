import { NextRequest, NextResponse } from 'next/server';
import prismaTelemetry from '@/lib/prisma/telemetry';
import {
  findLatestPacketId,
  normalizeCar,
  resolveCarFromCarId,
} from '@/lib/prisma/carPrisma';
import { withPermission } from '@/lib/withPermission';

export const POST = withPermission("driveday.edit", async function POST(req: NextRequest) {
  try {
    const body = await req.json().catch(() => ({}));
    const now = Date.now();

    // Find the latest active drive day (status 2)
    const activeDay = await prismaTelemetry.drive_day.findFirst({
      where: { status: 2 },
      orderBy: { day_id: 'desc' },
      select: {
        day_id: true,
        car_id: true,
        car: { select: { car_name: true } },
      },
    });

    if (!activeDay) {
      return new NextResponse(null, { status: 204 }); // a 204 can't carry a body
    }

    const car =
      normalizeCar(body?.car) ??
      normalizeCar(activeDay.car?.car_name) ??
      (await resolveCarFromCarId(activeDay.car_id));

    // Capture packet end from the selected car stream when possible.
    const lastPacketId = await findLatestPacketId(car);
    const packet_end = lastPacketId ?? BigInt(1);

    await prismaTelemetry.drive_day.update({
      where: { day_id: activeDay.day_id },
      data: {
        end_time: BigInt(now),
        status: 0,
        packet_end: car === "orion" ? packet_end : null,
      },
    });

    return NextResponse.json({ success: true }, { status: 200 });
  } catch (error) {
    console.error('Error ending drive day:', error);
    return NextResponse.json({ error: 'Failed to end drive day' }, { status: 500 });
  }
});
