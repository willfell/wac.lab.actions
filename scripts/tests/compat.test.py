"""check_compat fails a change that could break a consumer pinned at main and passes an additive one."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / '.github' / 'scripts' / 'check_compat.py'

WORKFLOW = """name: gate
on:
  workflow_call:
    inputs:
      runner:
        type: string
        default: ''
      mode:
        type: string
        default: fleet
    secrets:
      token:
        required: false
    outputs:
      result:
        value: ${{ jobs.run.outputs.result }}
jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - run: echo
"""

ACTION = """name: tool
description: a tool
inputs:
  tools:
    description: what to install
    required: true
  flags:
    description: extra flags
    default: ''
outputs:
  path:
    description: where
    value: ${{ steps.go.outputs.path }}
runs:
  using: composite
  steps:
    - id: go
      shell: bash
      run: echo
"""


def git(root, *args):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True, env=env)


def write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class Repo:
    def __init__(self, test):
        self.dir = tempfile.TemporaryDirectory()
        test.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        git(self.root, 'init', '-q', '-b', 'main')
        git(self.root, 'config', 'user.email', 'a@b.c')
        git(self.root, 'config', 'user.name', 'a')
        write(self.root, '.github/workflows/gate.yml', WORKFLOW)
        write(self.root, 'tool/action.yml', ACTION)
        git(self.root, 'add', '-A')
        git(self.root, 'commit', '-q', '-m', 'base')
        git(self.root, 'branch', 'origin-main')
        git(self.root, 'checkout', '-q', '-b', 'pr')

    def edit(self, relative, old, new):
        path = self.root / relative
        text = path.read_text()
        self.assert_present(old, text)
        path.write_text(text.replace(old, new))

    def assert_present(self, old, text):
        if old not in text:
            raise AssertionError(f'{old!r} not in fixture')

    def commit(self):
        git(self.root, 'add', '-A')
        git(self.root, 'commit', '-q', '-m', 'change')

    def run(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        return subprocess.run(
            [sys.executable, '-I', str(SCRIPT), '--base', 'origin-main'],
            cwd=self.root, capture_output=True, text=True, env=env,
        )


class CompatTests(unittest.TestCase):
    def test_unchanged_passes(self):
        done = Repo(self).run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.strip(), '')

    def test_additive_passes(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "      mode:\n", "      extra:\n        type: boolean\n        default: false\n      mode:\n")
        repo.edit('.github/workflows/gate.yml', "    outputs:\n", "    outputs:\n      more:\n        value: ${{ jobs.run.outputs.more }}\n")
        repo.edit('tool/action.yml', "outputs:\n", "  more:\n    description: new optional\n    required: false\noutputs:\n")
        write(repo.root, 'fresh/action.yml', ACTION.replace('name: tool', 'name: fresh'))
        write(repo.root, '.github/workflows/new.yml', WORKFLOW.replace('name: gate', 'name: new'))
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.strip(), '')

    def test_removed_input_workflow(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "      mode:\n        type: string\n        default: fleet\n", '')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('gate', done.stdout)
        self.assertIn('mode', done.stdout)
        self.assertNotIn('runner', done.stdout)

    def test_removed_input_action(self):
        repo = Repo(self)
        repo.edit('tool/action.yml', "  flags:\n    description: extra flags\n    default: ''\n", '')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('tool', done.stdout)
        self.assertIn('flags', done.stdout)

    def test_removed_secret(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "    secrets:\n      token:\n        required: false\n", '')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('token', done.stdout)

    def test_new_required_input(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "      mode:\n", "      must:\n        type: string\n        required: true\n      mode:\n")
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('gate', done.stdout)
        self.assertIn('must', done.stdout)

    def test_new_required_input_action(self):
        repo = Repo(self)
        repo.edit('tool/action.yml', "outputs:\n", "  must:\n    description: new\n    required: true\noutputs:\n")
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('must', done.stdout)

    def test_new_required_input_with_a_default_passes_for_an_action(self):
        repo = Repo(self)
        repo.edit('tool/action.yml', "outputs:\n", "  must:\n    description: new\n    required: true\n    default: x\noutputs:\n")
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_optional_input_made_required(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "      runner:\n        type: string\n        default: ''\n", "      runner:\n        type: string\n        required: true\n")
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('runner', done.stdout)

    def test_removed_workflow(self):
        repo = Repo(self)
        git(repo.root, 'rm', '-q', '.github/workflows/gate.yml')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('gate', done.stdout)

    def test_workflow_no_longer_callable(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "on:\n  workflow_call:\n", "on:\n  workflow_dispatch:\n")
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('gate', done.stdout)

    def test_removed_action_directory(self):
        repo = Repo(self)
        git(repo.root, 'rm', '-q', '-r', 'tool')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('tool', done.stdout)

    def test_renaming_a_workflow_between_yml_and_yaml_fails(self):
        repo = Repo(self)
        git(repo.root, 'mv', '.github/workflows/gate.yml', '.github/workflows/gate.yaml')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('gate.yml', done.stdout)

    def test_a_workflow_and_an_action_with_one_name_are_checked_apart(self):
        repo = Repo(self)
        write(repo.root, 'gate/action.yml', ACTION.replace('name: tool', 'name: gate'))
        git(repo.root, 'add', '-A')
        git(repo.root, 'commit', '-q', '-m', 'base2')
        git(repo.root, 'branch', '-f', 'origin-main')
        repo.edit('.github/workflows/gate.yml', "      mode:\n        type: string\n        default: fleet\n", '')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('mode', done.stdout)

    def test_a_changed_input_type_fails(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "      mode:\n        type: string\n        default: fleet\n", "      mode:\n        type: boolean\n        default: false\n")
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('mode', done.stdout)
        self.assertIn('type', done.stdout)

    def test_an_unchanged_input_type_passes(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "        default: fleet\n", "        default: other\n")
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_removed_output(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "    outputs:\n      result:\n        value: ${{ jobs.run.outputs.result }}\n", '')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('result', done.stdout)

    def test_removed_action_output(self):
        repo = Repo(self)
        repo.edit('tool/action.yml', "outputs:\n  path:\n    description: where\n    value: ${{ steps.go.outputs.path }}\n", '')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('path', done.stdout)

    def test_names_every_finding(self):
        repo = Repo(self)
        repo.edit('.github/workflows/gate.yml', "      mode:\n        type: string\n        default: fleet\n", '')
        repo.edit('tool/action.yml', "  flags:\n    description: extra flags\n    default: ''\n", '')
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 1)
        self.assertIn('mode', done.stdout)
        self.assertIn('flags', done.stdout)

    def test_compares_with_the_merge_base_not_the_base_tip(self):
        repo = Repo(self)
        git(repo.root, 'checkout', '-q', 'origin-main')
        write(repo.root, '.github/workflows/gate.yml', WORKFLOW.replace("      runner:\n", "      later:\n        type: string\n        default: ''\n      runner:\n"))
        repo.commit()
        git(repo.root, 'checkout', '-q', 'pr')
        repo.edit('tool/action.yml', "description: a tool", "description: a changed tool")
        repo.commit()
        done = repo.run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == '__main__':
    unittest.main()
