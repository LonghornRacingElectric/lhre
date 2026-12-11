"""Compare the skidpad planners on each default-gate recording."""

import argparse
import csv
from pathlib import Path

from lhr_cpp import parity
from lhr_skidpad_planner.parity import SkidpadAdapter

ROS_WORKSPACE = Path(__file__).resolve().parents[2] / 'ros2'
TOLERANCES = ROS_WORKSPACE / 'src/lhr_skidpad_planner/tolerances.yaml'


def main():
    """Write comparison counts and errors for every skidpad recording."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True, help='Output CSV')
    parser.add_argument('campaigns', nargs='+', type=Path, help='Gate output directories')
    args = parser.parse_args()
    campaigns = []
    for campaign in args.campaigns:
        recordings = sorted(campaign.glob('runs/skidpad_r*/bag'))
        if not recordings:
            parser.error(f'{campaign} has no skidpad recordings.')
        campaigns.append((campaign, recordings))

    tolerances = parity.Tolerances.from_yaml(TOLERANCES)
    adapter = SkidpadAdapter({'color_topic': '/lhr/perception/cones_fused'})
    passed = True
    with args.out.open('w', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow([
            'campaign', 'run', 'messages', 'ticks', 'outputs', 'mismatched', 'skipped',
            'max_path_error_m', 'passed',
        ])
        for campaign, recordings in campaigns:
            for recording in recordings:
                result = parity.run(adapter, [recording], tolerances, sim_time=True)
                print(f'{campaign.name}/{recording.parent.name}: {result.summary()}')
                writer.writerow([
                    campaign.name, recording.parent.name, result.messages, result.ticks,
                    result.outputs, result.mismatched, result.skipped,
                    result.max_error.get('path[*][*]'), result.passed,
                ])
                passed &= result.passed
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
