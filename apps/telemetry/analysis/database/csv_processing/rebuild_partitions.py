import argparse
import sys

from analysis.sql_utils.db_session import get_db
from stack.ingest.partition_manager import PartitionManager


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild the Orion partitions from the gaps between packets.")
    parser.add_argument("--gap-seconds", type=int, default=300, help="A longer gap than this starts a new partition")
    parser.add_argument("--dry-run", action="store_true", help="Print the new partitions and write nothing")
    args = parser.parse_args()

    manager = PartitionManager(args.gap_seconds)
    with get_db("Orion") as session:
        if args.dry_run:
            runs = manager.find_runs(session)
            for run in runs:
                print(f"{run.partition_name}  {(run.end_time - run.start_time) / 60_000:8.1f} min")
            print(f"{len(runs)} partitions. Nothing was written.")
            return
        count = manager.rebuild(session)
    if count == 0:
        sys.exit("No runs were found, so the partitions did not change.")
    print(f"Wrote {count} partitions.")


if __name__ == "__main__":
    main()
