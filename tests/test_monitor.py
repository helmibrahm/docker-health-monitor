import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import monitor

FIXTURE_PATH = Path(__file__).resolve().parents[1] / 'examples/inspect.jsonl'
FIXTURE = FIXTURE_PATH.read_text(encoding='utf-8')
IDS = [json.loads(line)['Id'] for line in FIXTURE.splitlines()]


def result(stdout='', stderr='', code=0):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class MonitorTests(unittest.TestCase):
    def call(self, responses, *args):
        out, err = io.StringIO(), io.StringIO()
        with patch('monitor.subprocess.run', side_effect=responses) as run:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = monitor.main(list(args))
        return code, out.getvalue(), err.getvalue(), run.call_args_list

    def test_inventory_compares_health_and_restarts(self):
        code, out, err, calls = self.call([result('\n'.join(IDS)), result(FIXTURE)], '--format', 'json')
        self.assertEqual((code, err), (1, ''))
        report = json.loads(out)
        self.assertEqual((report['schema_version'], report['unhealthy_count']), (1, 1))
        rows = {row['name']: row for row in report['containers']}
        self.assertEqual(rows['frontend']['restart_count'], 3)
        self.assertEqual(rows['frontend']['health'], 'unhealthy')
        self.assertEqual(rows['worker']['state'], 'exited')
        self.assertEqual(rows['worker']['health'], 'inactive')
        self.assertEqual(rows['scratch']['health'], 'not_configured')
        self.assertEqual(rows['pending']['health'], 'starting')
        self.assertEqual(calls[0].args[0][-5:], ['container','ls','--all','--quiet','--no-trunc'])
        self.assertIn('inspect', calls[1].args[0])
        self.assertEqual(calls[1].args[0][-4:], IDS)
        self.assertEqual(calls[0].kwargs['timeout'], 5)

    def test_fixture_replays_without_launching_docker(self):
        code, out, err, calls = self.call([], '--fixture', str(FIXTURE_PATH), '--format', 'json')
        self.assertEqual((code, err, calls), (1, '', []))
        report = json.loads(out)
        self.assertEqual(report['unhealthy_count'], 1)
        self.assertEqual([row['name'] for row in report['containers']],
                         ['frontend', 'pending', 'scratch', 'worker'])

    def test_fixture_line_limit_counts_utf8_bytes_and_line_endings(self):
        row = json.loads(FIXTURE.splitlines()[0])
        row['Health'] = 'sant\u00e9'
        raw = json.dumps(row, ensure_ascii=False).encode('utf-8')
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / 'offline.jsonl'
            for ending in (b'\n', b'\r\n', b''):
                with self.subTest(ending=ending), patch.object(
                    monitor, 'MAX_FIXTURE_LINE_BYTES', len(raw + ending),
                ):
                    fixture.write_bytes(raw + ending)
                    self.assertEqual(monitor.replay_fixture(fixture), [monitor.normalize(row)])
                    fixture.write_bytes(raw + b' ' + ending)
                    with self.assertRaisesRegex(monitor.MonitorError, '^fixture exceeds size limits$'):
                        monitor.replay_fixture(fixture)

    def test_fixture_total_limit_fails_closed_one_byte_over(self):
        first, second, *_ = FIXTURE.splitlines()
        exact = (first + '\r\n' + second).encode('utf-8')
        with tempfile.TemporaryDirectory() as folder, patch.object(
            monitor, 'MAX_FIXTURE_BYTES', len(exact),
        ):
            fixture = Path(folder) / 'offline.jsonl'
            fixture.write_bytes(exact)
            self.assertEqual([row['id'] for row in monitor.replay_fixture(fixture)], IDS[:2])
            fixture.write_bytes(exact + b' ')
            code, out, err, calls = self.call([], '--fixture', str(fixture), '--format', 'json')
            self.assertEqual((code, out, err, calls),
                             (2, '', 'docker-health-monitor: fixture exceeds size limits\n', []))

    def test_invalid_fixture_never_prints_partial_or_raw_data(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / 'offline.jsonl'
            first = FIXTURE.splitlines()[0].encode()
            for payload in (first + b'\nsynthetic-private\n', first + b'\n' + first, b'\xff'):
                with self.subTest(payload=payload):
                    fixture.write_bytes(payload)
                    code, out, err, calls = self.call([], '--fixture', str(fixture))
                    self.assertEqual((code, out, calls), (2, '', []))
                    self.assertIn('malformed fixture', err)
                    self.assertNotIn('synthetic-private', err)

    def test_missing_fixture_is_a_safe_error(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / 'synthetic-private.jsonl'
            code, out, err, calls = self.call([], '--fixture', str(missing))
        self.assertEqual((code, out, calls), (2, '', []))
        self.assertIn('could not read fixture', err)
        self.assertNotIn('synthetic-private', err)

    def test_empty_inventory_text_is_success_and_no_inspect(self):
        code, out, err, calls = self.call([result()])
        self.assertEqual((code, out, err, len(calls)), (0, 'No containers.\n', '', 1))

    def test_text_report_has_names_states_and_restarts(self):
        code, out, err, _ = self.call([result('\n'.join(IDS)), result(FIXTURE)])
        self.assertEqual((code, err), (1, ''))
        self.assertIn('RESTARTS', out)
        self.assertRegex(out, r'frontend\s+running\s+unhealthy\s+3')

    def test_unknown_health_is_incomplete_not_healthy(self):
        row = json.loads(FIXTURE.splitlines()[0]); row['Health'] = None
        code, out, _, _ = self.call([result(IDS[0]), result(json.dumps(row))], '--format', 'json')
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)['containers'][0]['health'], 'unknown')

    def test_permission_daemon_timeout_and_cli_missing_are_safe_errors(self):
        cases = [(result(stderr='permission denied synthetic-private',code=1),'permission'),
                 (result(stderr='Cannot connect to the Docker daemon synthetic-private',code=1),'daemon'),
                 (subprocess.TimeoutExpired('opaque',2),'timed out'), (FileNotFoundError('opaque'),'not found')]
        for failure, message in cases:
            with self.subTest(message=message):
                code, out, err, _ = self.call([failure])
                self.assertEqual((code, out), (2, ''))
                self.assertIn(message, err)
                self.assertNotIn('synthetic-private', err)

    def test_failed_inspect_never_emits_a_partial_report(self):
        code, out, err, _ = self.call([result('\n'.join(IDS)), result(FIXTURE.splitlines()[0])])
        self.assertEqual((code, out), (2, ''))
        self.assertIn('inventory changed', err)

    def test_invalid_list_id_never_becomes_an_argument(self):
        code, out, err, calls = self.call([result('--help')])
        self.assertEqual((code, out, len(calls)), (2, '', 1))
        self.assertIn('invalid container ID', err)

    def test_remote_docker_env_cannot_redirect_the_local_read(self):
        with patch.dict('os.environ', {'DOCKER_HOST':'tcp://example.invalid:2375', 'DOCKER_CONTEXT':'demo'}):
            code, _, _, calls = self.call([result()], '--timeout', '2')
        self.assertEqual(code, 0)
        call = calls[0]
        self.assertNotIn('DOCKER_CONTEXT', call.kwargs['env'])
        self.assertNotIn('DOCKER_HOST', call.kwargs['env'])
        self.assertIn(call.args[0][call.args[0].index('--host')+1],
                      ('unix:///var/run/docker.sock','npipe:////./pipe/docker_engine'))
        self.assertEqual(call.kwargs['timeout'], 2)
