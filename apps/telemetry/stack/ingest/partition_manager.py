import datetime

from sqlalchemy import delete, text

from analysis.sql_utils.models import Partitions


RUNS = text("""
    WITH ordered AS (
        SELECT time, LAG(time) OVER (ORDER BY time) AS previous
        FROM packet
        WHERE time IS NOT NULL
    ),
    starts AS (
        SELECT time AS start_time, previous
        FROM ordered
        WHERE previous IS NULL OR time - previous > :gap_ms
    )
    SELECT
        start_time,
        -- A run ends at its last packet, which is the one before the next start.
        COALESCE(LEAD(previous) OVER (ORDER BY start_time), (SELECT MAX(time) FROM packet)) AS end_time
    FROM starts
    ORDER BY start_time
""")


def partition_name(start_ms: int) -> str:
    """Name a run by its UTC start, so that each computer gives it the same name."""
    return datetime.datetime.fromtimestamp(start_ms / 1000, datetime.UTC).strftime('%Y-%m-%d %H:%M:%S')


class PartitionManager:
    def __init__(self, gap_seconds: int = 300):
        self.partition_gap_ms = int(gap_seconds) * 1000

    def record_packet_time(self, session, packet_time_ms: int) -> None:
        latest = session.query(Partitions).order_by(Partitions.end_time.desc()).first()

        if latest is None:
            session.add(
                Partitions(
                    partition_name=partition_name(packet_time_ms),
                    start_time=packet_time_ms,
                    end_time=packet_time_ms,
                )
            )
            return

        if packet_time_ms - int(latest.end_time) > self.partition_gap_ms:
            session.add(
                Partitions(
                    partition_name=partition_name(packet_time_ms),
                    start_time=packet_time_ms,
                    end_time=packet_time_ms,
                )
            )
            return

        if packet_time_ms > int(latest.end_time):
            latest.end_time = packet_time_ms

    def set_latest_end_time(self, session, packet_time_ms: int) -> None:
        latest = session.query(Partitions).order_by(Partitions.end_time.desc()).first()
        if latest is not None and packet_time_ms > int(latest.end_time):
            latest.end_time = packet_time_ms

    def record_batch(self, session, packet_times) -> None:
        """Advance session windows once per batch, flushing newly created windows."""
        latest = session.query(Partitions).order_by(Partitions.end_time.desc()).first()
        for packet_time in sorted(set(packet_times)):
            if latest is None or packet_time - int(latest.end_time) > self.partition_gap_ms:
                latest = Partitions(
                    partition_name=partition_name(packet_time),
                    start_time=packet_time, end_time=packet_time,
                )
                session.add(latest)
            elif packet_time > int(latest.end_time):
                latest.end_time = packet_time
        session.flush()

    def find_runs(self, session) -> list[Partitions]:
        """Split all packets into runs. A run of one packet has nothing to plot, so leave it out."""
        return [
            Partitions(partition_name=partition_name(start), start_time=start, end_time=end)
            for start, end in session.execute(RUNS, {"gap_ms": self.partition_gap_ms})
            if end > start
        ]

    def rebuild(self, session) -> int:
        """Replace all partitions in one transaction. Keep them if there are no runs."""
        runs = self.find_runs(session)
        if runs:
            session.execute(delete(Partitions))
            session.add_all(runs)
        session.commit()
        return len(runs)
