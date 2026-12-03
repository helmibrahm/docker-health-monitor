"""Export a dashboard JSON snapshot from a synthetic fixture, without Docker."""

import argparse
import json
from pathlib import Path
import sys

from monitor import MonitorError, replay_fixture

HEALTH_LABELS = ('healthy', 'unhealthy', 'starting', 'inactive', 'not_configured', 'unknown')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--fixture', type=Path, required=True, metavar='PATH',
                        help='synthetic inspection JSON Lines fixture')
    args = parser.parse_args(argv)
    try:
        rows = replay_fixture(args.fixture)
    except MonitorError as exc:
        print(f'dashboard-snapshot: {exc}', file=sys.stderr)
        return 2

    counts = dict.fromkeys(HEALTH_LABELS, 0)
    containers = []
    for row in sorted(rows, key=lambda item: (item['name'], item['id'])):
        counts[row['health']] += 1
        containers.append({key: row[key] for key in ('name', 'state', 'health', 'restart_count')})
    print(json.dumps({
        'schema_version': 1,
        'source': 'synthetic_fixture',
        'container_count': len(containers),
        'health_counts': counts,
        'containers': containers,
    }, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
