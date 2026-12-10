"""Exercise the offline dashboard exporter as a standalone command."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DashboardSnapshotTests(unittest.TestCase):
    def export(self, fixture):
        return subprocess.run(
            [sys.executable, '-B', str(ROOT / 'dashboard_snapshot.py'), '--fixture', str(fixture)],
            capture_output=True, text=True, encoding='utf-8', timeout=10,
        )

    def test_sample_emits_dashboard_counts_and_sorted_rows_without_container_ids(self):
        result = self.export(ROOT / 'examples' / 'inspect.jsonl')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        snapshot = json.loads(result.stdout)
        self.assertEqual(snapshot['schema_version'], 1)
        self.assertEqual(snapshot['source'], 'synthetic_fixture')
        self.assertEqual(snapshot['container_count'], 4)
        self.assertEqual(snapshot['health_counts'], {
            'healthy': 0, 'unhealthy': 1, 'starting': 1, 'inactive': 1,
            'not_configured': 1, 'unknown': 0,
        })
        self.assertEqual([row['name'] for row in snapshot['containers']],
                         ['frontend', 'pending', 'scratch', 'worker'])
        self.assertEqual(snapshot['containers'][0], {
            'name': 'frontend', 'state': 'running', 'health': 'unhealthy', 'restart_count': 3,
        })
        self.assertTrue(all('id' not in row for row in snapshot['containers']))

    def test_invalid_fixture_never_emits_a_partial_snapshot_or_raw_input(self):
        sample = (ROOT / 'examples' / 'inspect.jsonl').read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / 'invalid.jsonl'
            fixture.write_text(sample.rstrip() + '\nprivate-marker\n', encoding='utf-8')
            result = self.export(fixture)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
        self.assertIn('malformed fixture', result.stderr)
        self.assertNotIn('private-marker', result.stderr)

    def test_empty_fixture_emits_zero_counts_for_all_categories(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / 'empty.jsonl'
            fixture.touch()
            result = self.export(fixture)
        self.assertEqual(result.returncode, 0, result.stderr)
        snapshot = json.loads(result.stdout)
        self.assertEqual(snapshot['container_count'], 0)
        self.assertEqual(snapshot['containers'], [])
        self.assertEqual(list(snapshot['health_counts'].values()), [0] * 6)

    def test_oversize_line_fails_closed_in_both_json_exporters(self):
        first, second, *_ = (ROOT / 'examples' / 'inspect.jsonl').read_bytes().splitlines()
        second = second.ljust(8 * 1024, b' ') + b'\n'
        commands = (
            ('monitor.py', ['--format', 'json'], 'docker-health-monitor'),
            ('dashboard_snapshot.py', [], 'dashboard-snapshot'),
        )
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / 'private-marker.jsonl'
            fixture.write_bytes(first + b'\n' + second)
            for script, options, label in commands:
                with self.subTest(script=script):
                    result = subprocess.run(
                        [sys.executable, '-B', str(ROOT / script), '--fixture', str(fixture), *options],
                        capture_output=True, text=True, encoding='utf-8', timeout=10,
                    )
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (2, '', f'{label}: fixture exceeds size limits\n'))

    def test_fixture_argument_is_required(self):
        result = subprocess.run(
            [sys.executable, '-B', str(ROOT / 'dashboard_snapshot.py')],
            capture_output=True, text=True, encoding='utf-8', timeout=10,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
        self.assertIn('--fixture', result.stderr)
