"""required fails on any job that did not pass or skip, and on input it cannot read."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / 'required.py'


def run(results):
    env = {key: value for key, value in os.environ.items() if key != 'RESULTS'}
    if results is not None:
        env['RESULTS'] = results
    return subprocess.run(
        [sys.executable, '-I', str(SCRIPT)], env=env, capture_output=True, text=True
    )


def needs(**results):
    return json.dumps({name: {'result': result, 'outputs': {}} for name, result in results.items()})


class RequiredTests(unittest.TestCase):
    def test_fails_on_failure(self):
        done = run(needs(build='success', test='failure', lint='success'))
        self.assertEqual(done.returncode, 1)
        self.assertIn('test', done.stderr)
        self.assertNotIn('build', done.stderr)
        self.assertNotIn('lint', done.stderr)

    def test_fails_on_cancelled(self):
        done = run(needs(build='cancelled', test='success'))
        self.assertEqual(done.returncode, 1)
        self.assertIn('build', done.stderr)
        self.assertNotIn('test', done.stderr)

    def test_names_every_failing_job(self):
        done = run(needs(a='failure', b='cancelled', c='success'))
        self.assertEqual(done.returncode, 1)
        self.assertIn('a', done.stderr)
        self.assertIn('b', done.stderr)

    def test_passes_success_and_skipped(self):
        done = run(needs(build='success', docs='skipped', test='success'))
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_fails_on_an_unknown_result(self):
        done = run(needs(build='success', test='pending'))
        self.assertEqual(done.returncode, 1)
        self.assertIn('test', done.stderr)

    def test_fails_on_bad_input(self):
        for label, value in (
            ('unset', None),
            ('empty', ''),
            ('blank', '   '),
            ('not json', 'success skipped'),
            ('a list', '["success"]'),
            ('a string', '"success"'),
            ('no jobs', '{}'),
            ('a job without a result', json.dumps({'build': {'outputs': {}}})),
            ('a job that is not an object', json.dumps({'build': 'success'})),
        ):
            with self.subTest(case=label):
                done = run(value)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn('::error::', done.stderr)


if __name__ == '__main__':
    unittest.main()
