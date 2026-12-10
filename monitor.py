"""Read-only health inventory of containers on the local Docker engine."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

# Projection deliberately excludes image labels, environment, health logs and commands.
PROJECTION = (
    '{"Id":{{json .Id}},"Name":{{json .Name}},"State":{{json .State.Status}},'
    '"Health":{{with .State.Health}}{{json .Status}}{{else}}null{{end}},'
    '"Check":{{with .Config.Healthcheck}}{{with .Test}}{{json (index . 0)}}'
    '{{else}}null{{end}}{{else}}null{{end}},"Restarts":{{json .RestartCount}}}'
)
ID = re.compile(r'[0-9a-f]{64}')
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')
STATES = {'created', 'running', 'paused', 'restarting', 'removing', 'exited', 'dead'}
FIELDS = {'Id', 'Name', 'State', 'Health', 'Check', 'Restarts'}
BATCH_SIZE = 50
MAX_FIXTURE_LINE_BYTES = 8 * 1024
MAX_FIXTURE_BYTES = 4 * 1024 * 1024


class MonitorError(Exception):
    pass


def docker(base, args, env, timeout):
    try:
        result = subprocess.run(base + args, env=env, timeout=timeout, check=False,
                                capture_output=True, text=True, encoding='utf-8')
    except subprocess.TimeoutExpired:
        raise MonitorError('Docker command timed out') from None
    except FileNotFoundError:
        raise MonitorError('Docker CLI not found on PATH') from None
    except PermissionError:
        raise MonitorError('permission denied launching the Docker CLI') from None
    except (OSError, UnicodeError):
        raise MonitorError('could not read Docker CLI output') from None
    if result.returncode:
        reason = result.stderr.lower()
        if 'permission denied' in reason or 'access is denied' in reason:
            raise MonitorError('permission denied accessing the local Docker daemon')
        if any(s in reason for s in ('cannot connect', 'error during connect', 'failed to connect', 'connection refused', 'daemon is not running')):
            raise MonitorError('local Docker daemon is unavailable')
        raise MonitorError('Docker could not complete the inventory; retry if containers changed')
    return result.stdout


def normalize(row):
    if not isinstance(row, dict) or row.keys() != FIELDS:
        raise ValueError
    ident, name, state, health, check, restarts = (row[k] for k in (
        'Id', 'Name', 'State', 'Health', 'Check', 'Restarts'))
    if (not isinstance(ident, str) or not ID.fullmatch(ident)
            or not isinstance(name, str) or not NAME.fullmatch(name.removeprefix('/'))
            or not isinstance(state, str) or state not in STATES
            or type(restarts) is not int or restarts < 0):
        raise ValueError
    if check in (None, 'NONE'):
        status = 'not_configured'
    elif check not in ('CMD', 'CMD-SHELL'):
        raise ValueError
    elif state != 'running':
        status = 'inactive'
    elif health in ('healthy', 'unhealthy', 'starting'):
        status = health
    else:
        status = 'unknown'
    return {'id': ident, 'name': name.removeprefix('/'), 'state': state,
            'health': status, 'restart_count': restarts}


def inventory(timeout):
    host = 'npipe:////./pipe/docker_engine' if os.name == 'nt' else 'unix:///var/run/docker.sock'
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('DOCKER_', 'OTEL_'))}
    with tempfile.TemporaryDirectory(prefix='docker-health-') as config:
        base = ['docker', '--host', host, '--config', config]
        ids = docker(base, ['container', 'ls', '--all', '--quiet', '--no-trunc'], env, timeout).splitlines()
        if any(not ID.fullmatch(i) for i in ids) or len(set(ids)) != len(ids):
            raise MonitorError('Docker returned an invalid container ID list')
        rows = []
        for offset in range(0, len(ids), BATCH_SIZE):
            batch = ids[offset:offset + BATCH_SIZE]
            output = docker(base, ['container', 'inspect', '--format', PROJECTION, *batch], env, timeout)
            try:
                group = parse_rows(output)
            except (ValueError, RecursionError):
                raise MonitorError('Docker returned malformed inspection data') from None
            if sorted(row['id'] for row in group) != sorted(batch):
                raise MonitorError('Docker inventory changed during inspection; retry')
            rows.extend(group)
    return rows


def parse_rows(text):
    return [normalize(json.loads(line)) for line in text.splitlines()]


def replay_fixture(path):
    rows = []
    ids = set()
    remaining = MAX_FIXTURE_BYTES
    try:
        with path.open('rb') as fixture:
            while True:
                limit = min(MAX_FIXTURE_LINE_BYTES, remaining)
                # One extra byte distinguishes an exact fit from an oversized input.
                line = fixture.readline(limit + 1)
                if not line:
                    break
                if len(line) > limit:
                    raise MonitorError('fixture exceeds size limits')
                remaining -= len(line)
                row = normalize(json.loads(line.decode('utf-8')))
                if row['id'] in ids:
                    raise ValueError
                ids.add(row['id'])
                rows.append(row)
    except OSError:
        raise MonitorError('could not read fixture') from None
    except (ValueError, RecursionError):
        raise MonitorError('malformed fixture; expected projected JSON Lines with unique IDs') from None
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--format', choices=('text', 'json'), default='text')
    parser.add_argument('--fixture', type=Path, metavar='PATH',
                        help='replay a synthetic inspection JSONL file without calling Docker')
    parser.add_argument('--timeout', type=int, metavar='SECONDS', default=5,
                        help='per Docker command, 1–60 seconds (default: 5)')
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= 60:
        parser.error('--timeout must be between 1 and 60 seconds')
    try:
        rows = replay_fixture(args.fixture) if args.fixture is not None else inventory(args.timeout)
    except (MonitorError, OSError) as exc:
        print(f'docker-health-monitor: {exc if isinstance(exc, MonitorError) else "local setup failed"}', file=sys.stderr)
        return 2
    rows.sort(key=lambda row: (row['name'], row['id']))
    unhealthy = sum(row['health'] == 'unhealthy' for row in rows)
    unknown = any(row['health'] == 'unknown' for row in rows)
    if args.format == 'json':
        print(json.dumps({'schema_version': 1, 'unhealthy_count': unhealthy, 'containers': rows}, indent=2))
    elif not rows:
        print('No containers.')
    else:
        width = max(4, *(len(row['name']) for row in rows))
        print(f'{"NAME":<{width}}  {"STATE":<10}  {"HEALTH":<14}  RESTARTS  ID')
        for row in rows:
            print(f'{row["name"]:<{width}}  {row["state"]:<10}  {row["health"]:<14}  '
                  f'{row["restart_count"]:<8}  {row["id"][:12]}')
    if unknown:
        print('docker-health-monitor: health is unknown for a running container', file=sys.stderr)
    return 2 if unknown else int(unhealthy > 0)


if __name__ == '__main__':
    raise SystemExit(main())
