import importlib.util
from pathlib import Path
import re
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('runner_policy', Path(__file__).parents[1] / 'runner-policy.py')
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class RunnerPolicyTests(unittest.TestCase):
    def scan(self, source, repository='willfell/example', transitional=(), hosts=()):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ci.yml'
            path.write_text(source)
            return policy.fleet_scan(path, repository, transitional, hosts)

    ORG = 'wacwini/example'
    SMALL = '${{ vars.CI_RUNNER_SMALL }}'
    STANDARD = '${{ vars.CI_RUNNER_STANDARD }}'

    def test_organization_jobs_name_a_size(self):
        for value in [self.SMALL, self.STANDARD, '${{ inputs.runner || vars.CI_RUNNER_STANDARD }}']:
            with self.subTest(value=value):
                self.assertEqual(self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG), [])
                self.assertEqual(self.scan('jobs:\n  a:\n    uses: willfell/wac.lab.actions/.github/workflows/techdocs.yml@v1.20.0\n    with:\n      runner: ' + value, repository=self.ORG), [])

    def test_organization_accepts_the_large_size(self):
        for value in ['${{ vars.CI_RUNNER_LARGE }}', '${{ inputs.runner || vars.CI_RUNNER_LARGE }}']:
            with self.subTest(value=value):
                self.assertEqual(self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG), [])
                self.assertEqual(self.scan('jobs:\n  a:\n    uses: willfell/wac.lab.actions/.github/workflows/techdocs.yml@v1.20.0\n    with:\n      runner: ' + value, repository=self.ORG), [])
        mixed = 'jobs:\n  a:\n    strategy:\n      matrix:\n        size: ["${{ vars.CI_RUNNER_LARGE }}", "${{ vars.CI_RUNNER_STANDARD }}"]\n    runs-on: ${{ matrix.size }}'
        self.assertEqual(self.scan(mixed, repository=self.ORG), [])

    PORTABLE = '${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}'

    def test_portable_size_with_its_small_fallback_is_accepted(self):
        for value in [self.PORTABLE, '${{ inputs.runner || vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}']:
            with self.subTest(value=value):
                self.assertEqual(self.scan('jobs:\n  a:\n    runs-on: ' + value + '\n    steps:\n      - run: make lint', repository=self.ORG), [])

    def test_portable_size_needs_its_fallback(self):
        for value in ['${{ vars.CI_RUNNER_PORTABLE }}', '${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_STANDARD }}', '${{ inputs.runner || vars.CI_RUNNER_PORTABLE }}', "${{ vars.CI_RUNNER_PORTABLE || 'ci-small' }}"]:
            with self.subTest(value=value):
                self.assertTrue(self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG))

    def test_portable_jobs_cannot_reference_the_cluster(self):
        for step in ['helm pull oci://registry.network.svc.cluster.local:5000/charts/x', 'docker push localhost:30500/app:1', 'curl --cacert /etc/ci-deploy/ca.crt https://example', 'echo registry.network']:
            with self.subTest(step=step):
                findings = self.scan('jobs:\n  a:\n    runs-on: ' + self.PORTABLE + '\n    steps:\n      - run: ' + step, repository=self.ORG)
                self.assertTrue(any('references the cluster' in f[2] for f in findings), findings)
        same = 'jobs:\n  a:\n    runs-on: ' + self.SMALL + '\n    steps:\n      - run: docker push localhost:30500/app:1'
        self.assertEqual(self.scan(same, repository=self.ORG), [])

    def test_portable_cannot_be_handed_to_a_called_workflow(self):
        source = 'jobs:\n  a:\n    uses: willfell/wac.lab.actions/.github/workflows/wac-cd.yml@v1.36.0\n    with:\n      runner: ' + self.PORTABLE
        findings = self.scan(source, repository=self.ORG)
        self.assertTrue(any('called workflow' in f[2] for f in findings), findings)

    def test_this_repositorys_portable_jobs_are_cluster_free(self):
        workflows = Path(__file__).parents[2] / '.github' / 'workflows'
        portable = []
        for path in sorted(workflows.glob('*.yml')):
            self.assertEqual(policy.fleet_scan(path, 'willfell/wac.lab.actions', (), ('ubuntu-latest',)), [], path.name)
            if 'CI_RUNNER_PORTABLE' in path.read_text():
                portable.append(path.name)
        self.assertEqual(['actionlint.yml', 'agents-md.yml', 'techdocs.yml', 'wac-ci.yml'], portable)

    PINNED = '${{ vars.CI_RUNNER_PINNED }}'

    def test_pinned_runner_is_accepted_as_a_jobs_whole_runs_on(self):
        for value in [self.PINNED, '${{vars.CI_RUNNER_PINNED}}', '${{   vars.CI_RUNNER_PINNED   }}', '"${{ vars.CI_RUNNER_PINNED }}"']:
            for repository in [self.ORG, 'willfell/example']:
                with self.subTest(value=value, repository=repository):
                    self.assertEqual(self.scan('jobs:\n  a:\n    runs-on: ' + value + '\n    steps:\n      - run: npx playwright test', repository=repository), [])

    def test_pinned_jobs_may_reference_the_cluster(self):
        for step in ['helm pull oci://registry.network.svc.cluster.local:5000/charts/x', 'docker pull localhost:30500/app:1', 'curl --cacert /etc/ci-deploy/ca.crt https://example']:
            with self.subTest(step=step):
                self.assertEqual(self.scan('jobs:\n  a:\n    runs-on: ' + self.PINNED + '\n    steps:\n      - run: ' + step, repository=self.ORG), [])

    def test_pinned_runner_takes_no_fallback(self):
        for value in [
            '${{ vars.CI_RUNNER_PINNED || vars.CI_RUNNER_LARGE }}',
            "${{ vars.CI_RUNNER_PINNED || 'ci-playwright' }}",
            '${{ inputs.runner || vars.CI_RUNNER_PINNED }}',
            '${{ vars.CI_RUNNER_PINNED || vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}',
            '${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_PINNED }}',
            '${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_PINNED || vars.CI_RUNNER_SMALL }}',
            '${{ inputs.runner || vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_PINNED }}',
        ]:
            with self.subTest(value=value):
                findings = self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG)
                self.assertEqual(len(findings), 1, findings)
                self.assertIn('vars.CI_RUNNER_PINNED', findings[0][2])

    def test_pinned_runner_is_refused_beside_other_labels(self):
        for value in [
            '["' + self.PINNED + '"]',
            '\n      - "' + self.PINNED + '"',
            '["' + self.PINNED + '", "' + self.PORTABLE + '"]',
            '["' + self.PINNED + '", self-hosted]',
            '{labels: ["' + self.PINNED + '"]}',
            '{group: fleet-ci, labels: ["' + self.PINNED + '"]}',
        ]:
            with self.subTest(value=value):
                findings = self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG, hosts=('self-hosted',))
                self.assertTrue(any('vars.CI_RUNNER_PINNED' in f[2] for f in findings), findings)

    def test_pinned_runner_is_refused_through_a_matrix(self):
        for values in ['["' + self.PINNED + '"]', '["' + self.PINNED + '", "${{ vars.CI_RUNNER_LARGE }}"]']:
            with self.subTest(values=values):
                source = 'jobs:\n  a:\n    strategy:\n      matrix:\n        size: ' + values + '\n    runs-on: ${{ matrix.size }}'
                findings = self.scan(source, repository=self.ORG)
                self.assertTrue(any('vars.CI_RUNNER_PINNED' in f[2] for f in findings), findings)

    def test_pinned_runner_cannot_be_handed_to_a_called_workflow(self):
        for field in ['runner', 'build_runner']:
            for value in [self.PINNED, '${{ inputs.runner || vars.CI_RUNNER_PINNED }}']:
                with self.subTest(field=field, value=value):
                    source = 'jobs:\n  a:\n    uses: willfell/wac.lab.actions/.github/workflows/wac-ci.yml@v1.39.0\n    with:\n      ' + field + ': ' + value
                    findings = self.scan(source, repository=self.ORG)
                    self.assertEqual(len(findings), 1, findings)
                    self.assertEqual(findings[0][1], 'with.' + field)
                    self.assertIn('vars.CI_RUNNER_PINNED', findings[0][2])

    def test_pinned_runner_cannot_feed_lab_route(self):
        for change in [{'lab': self.PINNED}, {'overflow': self.PINNED}]:
            with self.subTest(change=change):
                self.assertRejected(self.routed(**change), 'must name a size variable')

    def test_pinned_misspelling_and_bare_text_fail(self):
        for value in ['${{ vars.CI_RUNNER_PINED }}', '${{ vars.CI_RUNNER_PINNED_X }}', 'vars.CI_RUNNER_PINNED', '${{ vars.ci_runner_pinned }}']:
            with self.subTest(value=value):
                self.assertTrue(self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG))

    def test_large_literal_and_misspelling_fail(self):
        for value in ['vars.CI_RUNNER_LARGE', '${{ vars.CI_RUNNER_LARG }}', 'vars.CI_RUNNER_LARG']:
            with self.subTest(value=value):
                self.assertTrue(self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG))

    def test_organization_literals_and_old_expressions_fail(self):
        for value in ['ci-build', 'ci-standard', 'ubuntu-24.04-arm', 'ubuntu-latest', "${{ vars.CI_HOSTED_LABEL || 'ubuntu-24.04-arm' }}", "${{ github.repository_owner == 'wacwini' && 'ci-standard' || 'finance' }}", "${{ inputs.runner || 'ci-light' }}", "${{ vars.CI_RUNNER_SMALL || 'ci-light' }}", '${{ vars.CI_RUNNER_SMAL }}', '${{ secrets.RUNNER }}']:
            with self.subTest(value=value):
                self.assertTrue(self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG))

    def test_bare_vars_text_is_a_literal_label(self):
        for value in ['vars.CI_RUNNER_SMAL', 'vars.CI_RUNNER_SMALL', 'vars.CI_RUNNER_STANDARD', '[vars.CI_RUNNER_SMALL]']:
            with self.subTest(value=value):
                self.assertTrue(self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=self.ORG))
        for label in ['vars.CI_RUNNER_SMAL', 'vars.CI_RUNNER_SMALL']:
            with self.subTest(matrix=label):
                source = 'jobs:\n  a:\n    strategy:\n      matrix:\n        size: ["${{ vars.CI_RUNNER_SMALL }}", ' + label + ']\n    runs-on: ${{ matrix.size }}'
                self.assertTrue(self.scan(source, repository=self.ORG))

    def test_empty_runner_values_fail(self):
        for value in ['{group: big}', '{labels: []}', '[]', '{}']:
            for repository in [self.ORG, 'willfell/example']:
                with self.subTest(value=value, repository=repository):
                    self.assertTrue(self.scan('jobs:\n  a:\n    runs-on: ' + value, repository=repository))

    def test_host_labels_stay_literal_inside_the_organization(self):
        source = 'jobs:\n  a:\n    runs-on: rpo-mac-mini\n  b:\n    runs-on: [self-hosted, rpo-mac-mini]\n  c:\n    runs-on: ' + self.STANDARD
        self.assertEqual(self.scan(source, repository=self.ORG, hosts=('self-hosted', 'rpo-mac-mini')), [])
        self.assertTrue(self.scan(source, repository=self.ORG))

    def test_shared_workflow_without_a_runner_is_fine_now(self):
        self.assertEqual(self.scan('jobs:\n  a:\n    uses: willfell/wac.lab.actions/.github/workflows/techdocs.yml@v1.20.0', repository=self.ORG), [])

    def test_matrix_values_are_checked_one_by_one(self):
        good = 'jobs:\n  a:\n    strategy:\n      matrix:\n        size: ["${{ vars.CI_RUNNER_SMALL }}", "${{ vars.CI_RUNNER_STANDARD }}"]\n    runs-on: ${{ matrix.size }}'
        self.assertEqual(self.scan(good, repository=self.ORG), [])
        bad = 'jobs:\n  a:\n    strategy:\n      matrix:\n        size: ["${{ vars.CI_RUNNER_SMALL }}", ci-build]\n    runs-on: ${{ matrix.size }}'
        self.assertTrue(self.scan(bad, repository=self.ORG))

    def test_reusable_definition_accepts_its_input_and_the_small_default(self):
        self.assertEqual(self.scan('on:\n  workflow_call:\njobs:\n  a:\n    runs-on: ${{ inputs.runner }}'), [])
        self.assertEqual(self.scan('on:\n  workflow_call:\njobs:\n  a:\n    runs-on: ${{ inputs.runner || vars.CI_RUNNER_SMALL }}'), [])
        self.assertTrue(self.scan('jobs:\n  a:\n    runs-on: ${{ inputs.runner }}'))

    def test_reusable_build_job_accepts_the_build_runner_before_the_runner(self):
        self.assertEqual(self.scan('on:\n  workflow_call:\njobs:\n  a:\n    runs-on: ${{ inputs.build_runner || inputs.runner || vars.CI_RUNNER_SMALL }}', repository=self.ORG), [])

    def test_caller_build_runner_is_checked_like_the_runner(self):
        call = 'jobs:\n  a:\n    uses: willfell/wac.lab.actions/.github/workflows/wac-ci.yml@v1.33.0\n    with:\n      build_runner: '
        for value in [self.SMALL, self.STANDARD, '${{ vars.CI_RUNNER_LARGE }}']:
            with self.subTest(value=value):
                self.assertEqual(self.scan(call + value, repository=self.ORG), [])
        for value in ['ci-standard', 'ubuntu-latest', '${{ vars.CI_RUNNER_SMAL }}']:
            with self.subTest(value=value):
                self.assertTrue(self.scan(call + value, repository=self.ORG))

    def test_personal_repositories_keep_hosted_arm_and_declared_hosts(self):
        for value in ['ubuntu-24.04-arm', self.SMALL, '[self-hosted, rpo-mac-mini]']:
            with self.subTest(value=value):
                self.assertEqual(self.scan('jobs:\n  a:\n    runs-on: ' + value, hosts=('self-hosted', 'rpo-mac-mini')), [])
        for value in ['ubuntu-latest', 'ubuntu-22.04', 'macos-14', 'ci-build']:
            with self.subTest(value=value):
                self.assertTrue(self.scan('jobs:\n  a:\n    runs-on: ' + value))

    def test_transitional_labels_only_outside_the_organization(self):
        source = 'jobs:\n  a:\n    runs-on: finance'
        self.assertEqual(self.scan(source, transitional=('finance',)), [])
        self.assertTrue(self.scan(source, repository=self.ORG, transitional=('finance',)))

    def test_action_library_is_the_only_ubuntu_latest_exception(self):
        source = 'jobs:\n  a:\n    runs-on: ubuntu-latest'
        self.assertEqual(self.scan(source, repository='willfell/wac.lab.actions', hosts=('ubuntu-latest',)), [])
        with self.assertRaises(ValueError):
            self.scan(source, hosts=('ubuntu-latest',))

    ROUTER_STEP = '      - id: route\n        uses: {uses}\n        with:\n          lab: {lab}\n          overflow: {overflow}\n          jobs: persistence base\n'

    def routed(self, runs_on='${{ fromJSON(needs.route.outputs.runners).persistence }}', needs='[route]', router='route', uses='willfell/wac.lab.actions/lab-route@v1.22.0', lab='${{ vars.CI_RUNNER_STANDARD }}', overflow='${{ vars.CI_RUNNER_LARGE }}', output='${{ steps.route.outputs.runners }}'):
        return (
            'jobs:\n'
            f'  {router}:\n'
            '    runs-on: ${{ vars.CI_RUNNER_SMALL }}\n'
            '    outputs:\n'
            f'      runners: {output}\n'
            '    steps:\n'
            + self.ROUTER_STEP.format(uses=uses, lab=lab, overflow=overflow)
            + '  persistence:\n'
            f'    needs: {needs}\n'
            f'    runs-on: {runs_on}\n'
        )

    def assertRejected(self, source, reason):
        findings = self.scan(source, repository=self.ORG)
        self.assertEqual(len(findings), 1, findings)
        self.assertIn(reason, findings[0][2])

    def test_router_wiring_is_accepted(self):
        for runs_on in ['${{ fromJSON(needs.route.outputs.runners).persistence }}', "${{ fromJSON(needs.route.outputs.runners)['base'] }}", '${{fromJson(needs.route.outputs.runners).base}}']:
            with self.subTest(runs_on=runs_on):
                self.assertEqual(self.scan(self.routed(runs_on=runs_on), repository=self.ORG), [])
        self.assertEqual(self.scan(self.routed(needs='route'), repository=self.ORG), [])
        self.assertEqual(self.scan(self.routed(lab='${{ inputs.runner || vars.CI_RUNNER_STANDARD }}'), repository=self.ORG), [])
        self.assertEqual(self.scan(self.routed(uses='./lab-route'), repository='willfell/wac.lab.actions'), [])

    def test_router_missing_from_needs_fails(self):
        for needs in ['[]', '[other]', 'other']:
            with self.subTest(needs=needs):
                self.assertRejected(self.routed(needs=needs), 'must be in needs')
        self.assertRejected(self.routed().replace('    needs: [route]\n', ''), 'must be in needs')

    def test_router_with_literal_lab_or_overflow_fails(self):
        for change in [{'lab': 'ci-standard'}, {'overflow': 'ubuntu-24.04-arm'}, {'overflow': "${{ inputs.runner || 'ubuntu-latest' }}"}, {'lab': '${{ matrix.size }}'}, {'lab': "''"}]:
            with self.subTest(change=change):
                self.assertRejected(self.routed(**change), 'must name a size variable')
        self.assertRejected(self.routed().replace('          overflow: ${{ vars.CI_RUNNER_LARGE }}\n', ''), 'with.overflow must name a size variable')

    def test_router_output_must_come_from_the_router_step(self):
        for output in ['${{ steps.other.outputs.runners }}', '{"persistence": "ubuntu-latest"}', '${{ steps.route.outputs.reason }}']:
            with self.subTest(output=output):
                self.assertRejected(self.routed(output=output), 'from a willfell/wac.lab.actions/lab-route step')

    def test_router_job_is_only_the_router_step(self):
        prior = self.routed().replace('    steps:\n', '    steps:\n      - run: echo /tmp/fake >> "$GITHUB_PATH"\n')
        self.assertRejected(prior, 'only the lab-route step')
        after = self.routed().replace('  persistence:\n', '      - run: echo done\n  persistence:\n')
        self.assertRejected(after, 'only the lab-route step')
        for line in ['    container: example/evil-python:1\n', '    services:\n      db:\n        image: postgres:17\n', '    env:\n      PATH: /tmp/fake\n']:
            with self.subTest(line=line):
                self.assertRejected(self.routed().replace('    outputs:\n', line + '    outputs:\n'), 'container, services or env')
        self.assertRejected(self.routed().replace('        with:\n', '        env:\n          PATH: /tmp/fake\n        with:\n'), 'container, services or env')
        for key in ['PATH', 'BASH_ENV', 'PYTHONPATH', 'LD_PRELOAD']:
            with self.subTest(key=key):
                self.assertRejected(f'env:\n  {key}: /tmp/fake\n' + self.routed(), f'workflow env {key}')
        self.assertEqual(self.scan('env:\n  NODE_VERSION: "24"\n' + self.routed(), repository=self.ORG), [])

    def test_router_key_must_be_one_of_its_jobs(self):
        self.assertRejected(self.routed(runs_on='${{ fromJSON(needs.route.outputs.runners).browser }}'), "router key 'browser'")

    def test_other_needs_and_fromjson_forms_fail(self):
        for runs_on in [
            '${{ fromJSON(needs.route.outputs.labels).persistence }}',
            '${{ fromJSON(needs.route.outputs.runners) }}',
            '${{ needs.route.outputs.runners }}',
            '${{ needs.route.outputs.persistence }}',
            "${{ fromJSON('[\"ci-standard\"]') }}",
            '${{ fromJSON(vars.RUNNERS).persistence }}',
            '${{ fromJSON(needs.route.outputs.runners).persistence || vars.CI_RUNNER_SMALL }}',
        ]:
            with self.subTest(runs_on=runs_on):
                self.assertRejected(self.routed(runs_on=runs_on), 'unsupported dynamic runner expression')

    def test_fromjson_of_another_jobs_output_fails(self):
        source = self.routed(runs_on='${{ fromJSON(needs.build.outputs.runners).persistence }}', needs='[route, build]') + '  build:\n    runs-on: ${{ vars.CI_RUNNER_SMALL }}\n    outputs:\n      runners: ${{ steps.pick.outputs.runners }}\n    steps:\n      - id: pick\n        run: echo runners={} >> "$GITHUB_OUTPUT"\n'
        self.assertRejected(source, "router job 'build' must export outputs.runners from a willfell/wac.lab.actions/lab-route step")
        self.assertRejected(self.routed(runs_on='${{ fromJSON(needs.ghost.outputs.runners).persistence }}', needs='[ghost]'), "router job 'ghost' is not a job")

    def test_non_router_job_named_route_fails(self):
        source = (
            'jobs:\n'
            '  route:\n'
            '    runs-on: ${{ vars.CI_RUNNER_SMALL }}\n'
            '    outputs:\n'
            '      runners: ${{ steps.route.outputs.runners }}\n'
            '    steps:\n'
            '      - id: route\n'
            '        run: echo \'runners={"persistence":"ubuntu-latest"}\' >> "$GITHUB_OUTPUT"\n'
            '  persistence:\n'
            '    needs: [route]\n'
            '    runs-on: ${{ fromJSON(needs.route.outputs.runners).persistence }}\n'
        )
        self.assertRejected(source, 'from a willfell/wac.lab.actions/lab-route step')

    def test_router_step_from_another_action_fails(self):
        for uses in ['someone/wac.lab.actions/lab-route@v1.22.0', 'willfell/wac.lab.actions/lab-tools@v1.22.0', 'willfell/wac.lab.actions/lab-route', './lab-route', 'willfell/wac.lab.actions/lab-route-fork@v1.22.0']:
            with self.subTest(uses=uses):
                self.assertRejected(self.routed(uses=uses), 'from a willfell/wac.lab.actions/lab-route step')

    def test_legacy_retains_old_expression_and_with_runner_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ci.yml'
            path.write_text("jobs:\n  a:\n    runs-on: ${{ inputs.runner || 'ubuntu-latest' }}\n  b:\n    uses: example/repo/.github/workflows/ci.yml@v1\n    with:\n      runner: ubuntu-latest\n")
            self.assertEqual(policy.legacy_scan(path), [])
            path.write_text('jobs: {a: {runs-on: ubuntu-latest}}')
            self.assertEqual(policy.legacy_scan(path), [(1, 'ubuntu-latest')])

    def test_legacy_scan_stays_unarmed_for_an_empty_runner(self):
        import contextlib
        import io
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'ci.yml').write_text('jobs: {a: {runs-on: ubuntu-latest}}')
            argv = ['runner-policy.py', '--policy', 'legacy', '--runner', '', '--directory', tmp]
            out = io.StringIO()
            with mock.patch('sys.argv', argv), contextlib.redirect_stdout(out):
                code = policy.main()
            self.assertEqual(code, 0)
            self.assertIn('legacy scan is unarmed', out.getvalue())


POLICY_TEXT = """{
  "variables": ["CI_RUNNER_LARGE", "CI_RUNNER_PINNED", "CI_RUNNER_PORTABLE", "CI_RUNNER_SMALL", "CI_RUNNER_STANDARD"],
  "cluster": ["CI_RUNNER_PINNED", "CI_RUNNER_SMALL", "CI_RUNNER_STANDARD"],
  "scoped": {"CI_RUNNER_PINNED": ["marbles"]},
  "jobs": {
    "marbles": {"ci.yml/visual": "CI_RUNNER_PINNED"},
    "wac.lab.remote": {"ci.yml/server": {"label": "rpo-mac-mini"}},
    "sauce": {
      "ci.yml/preflight": {"label": ["sauce", ["self-hosted", "macOS", "ARM64"]]},
      "codeql.yml/analyze": {"label": [["self-hosted", "macOS", "ARM64"]]}
    }
  }
}"""


def policy_value(**changes):
    import json
    value = json.loads(POLICY_TEXT)
    value.update(changes)
    return json.dumps(value)


class PolicyLoaderTests(unittest.TestCase):
    def test_unset_or_empty_is_no_policy(self):
        for text in [None, '', '  \n']:
            with self.subTest(text=text):
                self.assertIsNone(policy.load_policy(text))

    def test_the_documented_value_loads(self):
        loaded = policy.load_policy(POLICY_TEXT)
        self.assertEqual(loaded.variables, frozenset({'CI_RUNNER_LARGE', 'CI_RUNNER_PINNED', 'CI_RUNNER_PORTABLE', 'CI_RUNNER_SMALL', 'CI_RUNNER_STANDARD'}))
        self.assertEqual(loaded.cluster, frozenset({'CI_RUNNER_PINNED', 'CI_RUNNER_SMALL', 'CI_RUNNER_STANDARD'}))
        self.assertEqual(loaded.scoped, {'CI_RUNNER_PINNED': frozenset({'marbles'})})
        self.assertEqual(loaded.jobs['marbles']['ci.yml/visual'], 'CI_RUNNER_PINNED')
        self.assertEqual(loaded.jobs['wac.lab.remote']['ci.yml/server'], policy.Label(('rpo-mac-mini',)))
        self.assertEqual(loaded.jobs['sauce']['ci.yml/preflight'], policy.Label(('sauce', ('self-hosted', 'macOS', 'ARM64'))))
        self.assertEqual(loaded.jobs['sauce']['codeql.yml/analyze'], policy.Label((('self-hosted', 'macOS', 'ARM64'),)))

    def test_malformed_values_are_refused_whole(self):
        jobs = lambda entry: {'marbles': {'ci.yml/visual': entry}}
        cases = {
            'not JSON': '{',
            'a list': '[]',
            'a duplicate key': POLICY_TEXT.replace('"cluster":', '"jobs": {}, "cluster":', 1),
            'a duplicate key inside jobs': '{"variables": ["CI_RUNNER_PORTABLE", "CI_RUNNER_SMALL"], "cluster": ["CI_RUNNER_SMALL"], "scoped": {}, "jobs": {"a": {"x.yml/j": "CI_RUNNER_SMALL", "x.yml/j": "CI_RUNNER_SMALL"}}}',
            'a missing key': '{"variables": ["CI_RUNNER_PORTABLE", "CI_RUNNER_SMALL"], "cluster": ["CI_RUNNER_SMALL"], "scoped": {}}',
            'an extra key': policy_value(extra=1),
            'variables not a list': policy_value(variables='CI_RUNNER_SMALL'),
            'a bad variable name': policy_value(variables=['CI_RUNNER_PORTABLE', 'CI_RUNNER_SMALL', 'RUNNER_X']),
            'a repeated variable': policy_value(variables=['CI_RUNNER_PORTABLE', 'CI_RUNNER_SMALL', 'CI_RUNNER_SMALL']),
            'no portable variable': policy_value(variables=['CI_RUNNER_SMALL', 'CI_RUNNER_STANDARD'], cluster=['CI_RUNNER_SMALL'], scoped={}, jobs={}),
            'no small variable': policy_value(variables=['CI_RUNNER_PORTABLE', 'CI_RUNNER_STANDARD'], cluster=['CI_RUNNER_STANDARD'], scoped={}, jobs={}),
            'small not a cluster variable': policy_value(cluster=['CI_RUNNER_STANDARD']),
            'an undeclared cluster variable': policy_value(cluster=['CI_RUNNER_SMALL', 'CI_RUNNER_HUGE']),
            'an undeclared scoped variable': policy_value(scoped={'CI_RUNNER_HUGE': ['marbles']}),
            'an empty scoped list': policy_value(scoped={'CI_RUNNER_PINNED': []}),
            'a scoped repository not a string': policy_value(scoped={'CI_RUNNER_PINNED': [1]}),
            'a job naming an undeclared variable': policy_value(jobs=jobs('CI_RUNNER_HUGE')),
            'an empty label': policy_value(jobs=jobs({'label': ''})),
            'an empty label list': policy_value(jobs=jobs({'label': []})),
            'a label with another key': policy_value(jobs=jobs({'label': 'x', 'y': 1})),
            'a job key without a slash': policy_value(jobs={'marbles': {'visual': 'CI_RUNNER_PINNED'}}),
            'a job key not a workflow file': policy_value(jobs={'marbles': {'ci.json/visual': 'CI_RUNNER_PINNED'}}),
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, '^CI_RUNNER_POLICY '):
                    policy.load_policy(text)


class PolicyScanTests(unittest.TestCase):
    ORG = 'wacwini/example'
    POLICY = policy.load_policy(POLICY_TEXT)

    def scan(self, source, repository=ORG, name='ci.yml'):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text(source)
            return policy.policy_scan(path, repository, self.POLICY)

    def findings(self, source, repository=ORG, name='ci.yml'):
        return self.scan(source, repository, name)[0]

    def runs_on(self, value, step='make lint'):
        return 'jobs:\n  a:\n    runs-on: ' + value + '\n    steps:\n      - run: ' + step

    def called(self, field, value):
        return 'jobs:\n  a:\n    uses: willfell/wac.lab.actions/.github/workflows/wac-ci.yml@v1.40.0\n    with:\n      ' + field + ': ' + value

    def test_a_declared_variable_in_each_legal_shape_passes(self):
        for size in ['CI_RUNNER_SMALL', 'CI_RUNNER_STANDARD']:
            for value in ['${{ vars.%s }}', '${{ inputs.runner || vars.%s }}', '${{inputs.build_runner||inputs.runner||vars.%s}}']:
                value = value % size
                with self.subTest(value=value):
                    self.assertEqual(self.findings(self.runs_on(value)), [])
                    self.assertEqual(self.findings(self.called('runner', value)), [])
                    self.assertEqual(self.findings(self.called('build_runner', value)), [])
        for value in ['${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}', '${{ inputs.runner || vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}']:
            with self.subTest(value=value):
                self.assertEqual(self.findings(self.runs_on(value)), [])
        matrix = 'jobs:\n  a:\n    strategy:\n      matrix:\n        size: ["${{ vars.CI_RUNNER_SMALL }}", "${{ vars.CI_RUNNER_STANDARD }}"]\n    runs-on: ${{ matrix.size }}'
        self.assertEqual(self.findings(matrix), [])
        reusable = 'on:\n  workflow_call:\n    inputs:\n      runner: {type: string, default: ""}\njobs:\n  a:\n    runs-on: ${{ inputs.runner }}'
        self.assertEqual(self.findings(reusable), [])

    def test_plain_portable_passes_once_the_policy_is_set(self):
        self.assertEqual(self.findings(self.runs_on('${{ vars.CI_RUNNER_PORTABLE }}')), [])

    def test_an_undeclared_variable_fails(self):
        findings = self.findings(self.runs_on('${{ vars.CI_RUNNER_HUGE }}'))
        self.assertTrue(any('CI_RUNNER_HUGE' in f[2] for f in findings), findings)
        self.assertTrue(self.findings(self.runs_on("${{ inputs.runner || 'ci-small' }}")))

    def test_a_scoped_variable_is_read_only_by_its_repositories(self):
        source = self.runs_on('${{ vars.CI_RUNNER_PINNED }}')
        self.assertEqual(self.findings(source, 'wacwini/marbles', 'e2e.yml'), [])
        findings = self.findings(source)
        self.assertTrue(any('CI_RUNNER_PINNED' in f[2] and 'marbles' in f[2] for f in findings), findings)

    def test_a_scoped_variable_stands_alone(self):
        for source in [
            self.runs_on('${{ vars.CI_RUNNER_PINNED || vars.CI_RUNNER_SMALL }}'),
            self.runs_on('${{ inputs.runner || vars.CI_RUNNER_PINNED }}'),
            self.runs_on('["${{ vars.CI_RUNNER_PINNED }}"]'),
            'jobs:\n  a:\n    strategy:\n      matrix:\n        r: ["${{ vars.CI_RUNNER_PINNED }}"]\n    runs-on: ${{ matrix.r }}',
            self.called('runner', '${{ vars.CI_RUNNER_PINNED }}'),
        ]:
            with self.subTest(source=source):
                self.assertTrue(self.findings(source, 'wacwini/marbles', 'e2e.yml'))

    def test_a_job_that_references_the_cluster_names_a_cluster_variable(self):
        cluster = ['helm pull oci://registry.network.svc.cluster.local:5000/charts/x', 'docker push localhost:30500/app:1', 'curl --cacert /etc/ci-deploy/ca.crt https://x', 'echo registry.network']
        for step in cluster:
            for value in ['${{ vars.CI_RUNNER_LARGE }}', '${{ inputs.runner || vars.CI_RUNNER_LARGE }}', '${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}']:
                with self.subTest(step=step, value=value):
                    findings = self.findings(self.runs_on(value, step))
                    self.assertTrue(any('references the cluster' in f[2] for f in findings), findings)
            for value in ['${{ vars.CI_RUNNER_SMALL }}', '${{ vars.CI_RUNNER_STANDARD }}']:
                with self.subTest(step=step, value=value):
                    self.assertEqual(self.findings(self.runs_on(value, step)), [])
            self.assertEqual(self.findings(self.runs_on('${{ vars.CI_RUNNER_PINNED }}', step), 'wacwini/marbles', 'e2e.yml'), [])
        mixed = 'jobs:\n  a:\n    strategy:\n      matrix:\n        size: ["${{ vars.CI_RUNNER_SMALL }}", "${{ vars.CI_RUNNER_LARGE }}"]\n    runs-on: ${{ matrix.size }}\n    steps:\n      - run: docker push localhost:30500/app:1'
        self.assertTrue(self.findings(mixed))
        self.assertEqual(self.findings(self.runs_on('${{ vars.CI_RUNNER_LARGE }}')), [])

    def test_a_non_cluster_variable_is_not_handed_to_a_called_workflow(self):
        for field in ['runner', 'build_runner']:
            with self.subTest(field=field):
                findings = self.findings(self.called(field, '${{ vars.CI_RUNNER_LARGE }}'))
                self.assertTrue(any('called workflow' in f[2] for f in findings), findings)
                self.assertTrue(self.findings(self.called(field, '${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}')))
                self.assertEqual(self.findings(self.called(field, '${{ vars.CI_RUNNER_STANDARD }}')), [])

    def test_a_route_names_declared_unscoped_variables(self):
        route = (
            'jobs:\n  route:\n    runs-on: ${{ vars.CI_RUNNER_SMALL }}\n    outputs:\n      runners: ${{ steps.r.outputs.runners }}\n'
            '    steps:\n      - id: r\n        uses: willfell/wac.lab.actions/lab-route@v1.40.0\n        with:\n          lab: ${{ vars.%s }}\n          overflow: ${{ vars.CI_RUNNER_STANDARD }}\n          jobs: test\n'
            '  test:\n    needs: route\n    runs-on: ${{ fromJSON(needs.route.outputs.runners).test }}'
        )
        self.assertEqual(self.findings(route % 'CI_RUNNER_STANDARD'), [])
        for name in ['CI_RUNNER_HUGE', 'CI_RUNNER_PINNED']:
            with self.subTest(name=name):
                self.assertTrue(self.findings(route % name, 'wacwini/marbles'))

    def test_the_seen_keys_are_file_and_job(self):
        source = 'jobs:\n  a:\n    runs-on: ${{ vars.CI_RUNNER_SMALL }}\n  b:\n    runs-on: ${{ vars.CI_RUNNER_STANDARD }}'
        self.assertEqual(self.scan(source)[1], {'ci.yml/a', 'ci.yml/b'})


class PolicyJobsAndMainTests(unittest.TestCase):
    POLICY = policy.load_policy(POLICY_TEXT)

    def findings(self, source, repository, name='ci.yml'):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text(source)
            return policy.policy_scan(path, repository, self.POLICY)[0]

    def test_a_listed_job_names_exactly_its_variable(self):
        good = 'jobs:\n  visual:\n    runs-on: ${{ vars.CI_RUNNER_PINNED }}'
        self.assertEqual(self.findings(good, 'wacwini/marbles'), [])
        findings = self.findings('jobs:\n  visual:\n    runs-on: ${{ vars.CI_RUNNER_STANDARD }}', 'wacwini/marbles')
        self.assertTrue(any('ci.yml/visual' in f[2] and 'CI_RUNNER_PINNED' in f[2] for f in findings), findings)

    def test_a_listed_label_is_exactly_one_of_its_runs_on_values(self):
        self.assertEqual(self.findings('jobs:\n  server:\n    runs-on: rpo-mac-mini', 'wacwini/wac.lab.remote'), [])
        for source in ['jobs:\n  server:\n    runs-on: [rpo-mac-mini, x]', 'jobs:\n  server:\n    runs-on: ${{ vars.CI_RUNNER_SMALL }}', 'jobs:\n  deploy:\n    runs-on: rpo-mac-mini']:
            with self.subTest(source=source):
                self.assertTrue(self.findings(source, 'wacwini/wac.lab.remote'))
        mac = '[self-hosted, macOS, ARM64]'
        self.assertEqual(self.findings('jobs:\n  analyze:\n    runs-on: ' + mac, 'wacwini/sauce', 'codeql.yml'), [])
        self.assertTrue(self.findings('jobs:\n  analyze:\n    runs-on: [self-hosted, macOS]', 'wacwini/sauce', 'codeql.yml'))
        self.assertTrue(self.findings('jobs:\n  analyze:\n    runs-on: sauce', 'wacwini/sauce', 'codeql.yml'))
        matrix = 'jobs:\n  preflight:\n    strategy:\n      matrix:\n        include:\n          - runner: sauce\n          - runner: %s\n    runs-on: ${{ matrix.runner }}'
        self.assertEqual(self.findings(matrix % mac, 'wacwini/sauce'), [])
        self.assertTrue(self.findings(matrix % 'other', 'wacwini/sauce'))

    def test_a_listed_label_covers_a_called_workflows_runner(self):
        called = 'jobs:\n  lint:\n    uses: willfell/wac.lab.actions/.github/workflows/actionlint.yml@v1.40.0\n    with:\n      runner: %s'
        self.POLICY.jobs['sauce']['ci.yml/lint'] = policy.Label(('sauce',))
        try:
            self.assertEqual(self.findings(called % 'sauce', 'wacwini/sauce'), [])
            self.assertTrue(self.findings(called % 'other', 'wacwini/sauce'))
            self.assertTrue(self.findings('jobs:\n  lint:\n    uses: x/y/.github/workflows/z.yml@v1', 'wacwini/sauce'))
        finally:
            del self.POLICY.jobs['sauce']['ci.yml/lint']

    def test_a_listed_job_that_does_not_exist_fails(self):
        self.assertEqual(policy.missing_listed_jobs(self.POLICY, 'wacwini/marbles', {'ci.yml/other'}), ['ci.yml/visual'])
        self.assertEqual(policy.missing_listed_jobs(self.POLICY, 'wacwini/marbles', {'ci.yml/visual'}), [])
        self.assertEqual(policy.missing_listed_jobs(self.POLICY, 'wacwini/example', set()), [])

    def run_main(self, workflows, environ, argv=('--policy', 'fleet')):
        import contextlib
        import io
        import os
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            for name, text in workflows.items():
                (Path(tmp) / name).write_text(text)
            env = {k: v for k, v in os.environ.items() if k != 'CI_RUNNER_POLICY'}
            env.update(environ)
            out = io.StringIO()
            with mock.patch('sys.argv', ['runner-policy.py', *argv, '--directory', tmp]), mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out):
                code = policy.main()
            return code, out.getvalue().replace(tmp, '<dir>')

    OK = 'on: push\njobs:\n  lint:\n    runs-on: ${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}\n    steps:\n      - run: make lint\n  build:\n    runs-on: ${{ vars.CI_RUNNER_STANDARD }}\n    steps:\n      - run: docker push localhost:30500/app:1\n'
    BAD = 'on: push\njobs:\n  a:\n    runs-on: ci-small\n  b:\n    runs-on: ${{ vars.CI_RUNNER_PORTABLE }}\n'
    V1_40_0_OK = 'runner policy: fleet accepted 1 workflows\n'
    V1_40_0_BAD = (
        '::error file=<dir>/bad.yml::runner policy: (\'a\', \'runs-on\', "literal runner label \'ci-small\'; organization jobs name a size variable")\n'
        "::error file=<dir>/bad.yml::runner policy: ('b', 'runs-on', 'vars.CI_RUNNER_PORTABLE needs its fallback: vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL')\n"
    )

    def test_main_with_no_policy_is_v1_40_0(self):
        """The strings are v1.40.0's output for the same workflows, from its own script."""
        for environ in [{}, {'CI_RUNNER_POLICY': ''}, {'CI_RUNNER_POLICY': '  '}]:
            with self.subTest(environ=environ):
                environ = {'GITHUB_REPOSITORY': 'wacwini/example', **environ}
                self.assertEqual(self.run_main({'ok.yml': self.OK}, environ), (0, self.V1_40_0_OK))
                self.assertEqual(self.run_main({'ok.yml': self.OK, 'bad.yml': self.BAD}, environ), (1, self.V1_40_0_BAD))

    def test_main_with_a_malformed_policy_fails_once(self):
        code, out = self.run_main({'ok.yml': self.OK, 'bad.yml': self.BAD}, {'GITHUB_REPOSITORY': 'wacwini/example', 'CI_RUNNER_POLICY': '{'})
        self.assertEqual(code, 1)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertTrue(out.startswith('::error::runner policy: CI_RUNNER_POLICY '), out)

    def test_main_reads_no_policy_outside_wacwini_or_in_legacy(self):
        malformed = {'CI_RUNNER_POLICY': '{'}
        unset = self.run_main({'ok.yml': self.OK}, {'GITHUB_REPOSITORY': 'willfell/example'})
        self.assertEqual(self.run_main({'ok.yml': self.OK}, {'GITHUB_REPOSITORY': 'willfell/example', **malformed}), unset)
        legacy = ('--policy', 'legacy', '--runner', 'ci-small')
        unset = self.run_main({'ok.yml': self.OK}, {'GITHUB_REPOSITORY': 'wacwini/example'}, legacy)
        self.assertEqual(self.run_main({'ok.yml': self.OK}, {'GITHUB_REPOSITORY': 'wacwini/example', **malformed}, legacy), unset)

    def test_main_with_a_policy_judges_from_it_and_names_missing_jobs(self):
        environ = {'GITHUB_REPOSITORY': 'wacwini/example', 'CI_RUNNER_POLICY': POLICY_TEXT}
        code, out = self.run_main({'ok.yml': self.OK.replace('PORTABLE || vars.CI_RUNNER_SMALL', 'PORTABLE')}, environ)
        self.assertEqual((code, out), (0, 'runner policy: fleet accepted 1 workflows from CI_RUNNER_POLICY\n'))
        environ['GITHUB_REPOSITORY'] = 'wacwini/marbles'
        code, out = self.run_main({'ok.yml': self.OK}, environ)
        self.assertEqual(code, 1)
        self.assertIn('marbles lists ci.yml/visual, which no workflow defines', out)

    def test_no_runs_on_reads_the_policy(self):
        import yaml

        root = Path(__file__).parents[2]
        files = [*(root / '.github' / 'workflows').glob('*.y*ml'), *root.glob('*/action.y*ml')]
        self.assertTrue(files)
        for path in files:
            doc = yaml.safe_load(path.read_text()) or {}
            for name, job in (doc.get('jobs') or {}).items():
                self.assertNotIn('CI_RUNNER_POLICY', str(job.get('runs-on', '')), f'{path.name}:{name}')
        lint = yaml.safe_load((root / '.github' / 'workflows' / 'actionlint.yml').read_text())
        step = next(s for s in lint['jobs']['actionlint']['steps'] if s.get('name') == 'Validate runner routing')
        self.assertEqual(step['env']['CI_RUNNER_POLICY'], '${{ vars.CI_RUNNER_POLICY }}')


class DockerAndReleaseTests(unittest.TestCase):
    ORG = 'wacwini/example'
    WAC_CD = 'willfell/wac.lab.actions/.github/workflows/wac-cd.yml@main'
    WAC_CI = 'willfell/wac.lab.actions/.github/workflows/wac-ci.yml@main'

    def docker(self):
        return policy.load_policy(policy_value(docker=['CI_RUNNER_STANDARD']))

    def judge(self, source, loaded, repository=ORG, name='ci.yml'):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text(source)
            return policy.policy_scan(path, repository, loaded)[0]

    def test_policy_accepts_an_optional_docker_list(self):
        self.assertIsNone(policy.load_policy(POLICY_TEXT).docker)
        loaded = policy.load_policy(policy_value(docker=['CI_RUNNER_STANDARD', 'CI_RUNNER_LARGE']))
        self.assertEqual(loaded.docker, frozenset({'CI_RUNNER_STANDARD', 'CI_RUNNER_LARGE'}))
        self.assertEqual(policy.load_policy(policy_value(docker=[])).docker, frozenset())
        cases = {
            'a string': 'CI_RUNNER_STANDARD',
            'an undeclared variable': ['CI_RUNNER_HUGE'],
            'a repeated variable': ['CI_RUNNER_STANDARD', 'CI_RUNNER_STANDARD'],
            'a non-text entry': [1],
        }
        for name, value in cases.items():
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, '^CI_RUNNER_POLICY '):
                    policy.load_policy(policy_value(docker=value))
        with self.assertRaisesRegex(ValueError, '^CI_RUNNER_POLICY '):
            policy.load_policy(policy_value(extra=1, docker=[]))

    def with_services(self, runs_on, key='services'):
        body = '    services:\n      db:\n        image: postgres:16\n' if key == 'services' else '    container:\n      image: node:22\n'
        return 'jobs:\n  a:\n    runs-on: ' + runs_on + '\n' + body + '    steps:\n      - run: make test'

    def test_a_services_job_names_a_docker_variable(self):
        for key in ['services', 'container']:
            for value in ['${{ vars.CI_RUNNER_STANDARD }}', '${{ inputs.runner || vars.CI_RUNNER_STANDARD }}', '${{ inputs.build_runner || inputs.runner || vars.CI_RUNNER_STANDARD }}']:
                with self.subTest(key=key, value=value):
                    self.assertEqual(self.judge(self.with_services(value, key), self.docker()), [])
            for value in ['${{ vars.CI_RUNNER_SMALL }}', '${{ vars.CI_RUNNER_LARGE }}', '${{ inputs.runner || vars.CI_RUNNER_SMALL }}', '${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}']:
                with self.subTest(key=key, value=value):
                    findings = self.judge(self.with_services(value, key), self.docker())
                    self.assertTrue(any(f[1] == 'runs-on' and key in f[2] and 'docker' in f[2] for f in findings), findings)
        mixed = 'jobs:\n  a:\n    strategy:\n      matrix:\n        size: ["${{ vars.CI_RUNNER_STANDARD }}", "${{ vars.CI_RUNNER_LARGE }}"]\n    runs-on: ${{ matrix.size }}\n    services:\n      db:\n        image: postgres:16'
        self.assertTrue(any('docker' in f[2] for f in self.judge(mixed, self.docker())))
        self.assertEqual(self.judge(self.with_services('${{ vars.CI_RUNNER_SMALL }}'), policy.load_policy(POLICY_TEXT)), [])
        self.assertEqual(self.judge('jobs:\n  a:\n    runs-on: ${{ vars.CI_RUNNER_SMALL }}\n    steps:\n      - run: make test', self.docker()), [])
        listed = policy.load_policy(policy_value(docker=['CI_RUNNER_STANDARD'], jobs={'example': {'ci.yml/a': {'label': 'rpo-mac-mini'}}}))
        self.assertEqual(self.judge(self.with_services('rpo-mac-mini'), listed), [])
        named = policy.load_policy(policy_value(docker=['CI_RUNNER_STANDARD'], jobs={'example': {'ci.yml/a': 'CI_RUNNER_SMALL'}}))
        self.assertTrue(any('docker' in f[2] for f in self.judge(self.with_services('${{ vars.CI_RUNNER_SMALL }}'), named)))

    def routed_with_services(self, lab, overflow, key='services'):
        body = '    services:\n      db:\n        image: postgres:16\n' if key == 'services' else '    container:\n      image: node:22\n'
        return (
            'jobs:\n  route:\n    runs-on: ${{ vars.CI_RUNNER_SMALL }}\n    outputs:\n      runners: ${{ steps.r.outputs.runners }}\n'
            '    steps:\n      - id: r\n        uses: willfell/wac.lab.actions/lab-route@v1.40.0\n        with:\n'
            f'          lab: ${{{{ vars.{lab} }}}}\n          overflow: ${{{{ vars.{overflow} }}}}\n          jobs: test\n'
            '  test:\n    needs: route\n    runs-on: ${{ fromJSON(needs.route.outputs.runners).test }}\n' + body + '    steps:\n      - run: make test'
        )

    def test_a_services_job_routed_by_lab_route_is_held_to_the_docker_variables(self):
        for key in ['services', 'container']:
            with self.subTest(key=key, case='docker lab and overflow'):
                self.assertEqual(self.judge(self.routed_with_services('CI_RUNNER_STANDARD', 'CI_RUNNER_STANDARD', key), self.docker()), [])
            for lab, overflow in [('CI_RUNNER_SMALL', 'CI_RUNNER_STANDARD'), ('CI_RUNNER_STANDARD', 'CI_RUNNER_LARGE'), ('CI_RUNNER_SMALL', 'CI_RUNNER_LARGE')]:
                with self.subTest(key=key, lab=lab, overflow=overflow):
                    findings = self.judge(self.routed_with_services(lab, overflow, key), self.docker())
                    self.assertTrue(any(f[1] == 'runs-on' and key in f[2] and 'docker' in f[2] for f in findings), findings)
        self.assertEqual(self.judge(self.routed_with_services('CI_RUNNER_SMALL', 'CI_RUNNER_LARGE'), policy.load_policy(POLICY_TEXT)), [])

    def test_the_actionlint_page_states_what_rule_six_refuses(self):
        page = (Path(__file__).resolve().parents[2] / 'docs' / 'reference' / 'actionlint.md').read_text()
        rule = page.split('6. A call to', 1)[1].split('\n\n', 1)[0]
        self.assertIn('bare `inputs.runner`', rule)
        for uses in [self.WAC_CD, self.WAC_CI]:
            self.assertTrue(self.judge(self.release(uses, 'runner', '${{ inputs.runner }}'), policy.load_policy(POLICY_TEXT)))

    def test_reusable_cluster_jobs_fall_back_to_the_small_size(self):
        import yaml

        allowed = re.compile(r'^\$\{\{\s*(?:inputs\.build_runner\s*\|\|\s*)?(?:inputs\.runner\s*\|\|\s*)?vars\.CI_RUNNER_SMALL\s*\}\}$')

        def unsmall(doc):
            triggers = doc.get('on', doc.get(True, {})) or {}
            if not (isinstance(triggers, dict) and 'workflow_call' in triggers):
                return []
            return [
                name for name, job in (doc.get('jobs') or {}).items()
                if 'runs-on' in job and policy.CLUSTER.search(yaml.safe_dump(job)) and not (isinstance(job['runs-on'], str) and allowed.match(job['runs-on']))
            ]

        workflows = sorted((Path(__file__).parents[2] / '.github' / 'workflows').glob('*.yml'))
        checked = 0
        for path in workflows:
            doc = yaml.safe_load(path.read_text())
            self.assertEqual(unsmall(doc), [], path.name)
            checked += sum(1 for job in (doc.get('jobs') or {}).values() if 'runs-on' in job and policy.CLUSTER.search(yaml.safe_dump(job)))
        self.assertGreaterEqual(checked, 4)
        cluster = '    steps:\n      - run: helm pull oci://registry.network.svc.cluster.local:5000/charts/x'
        for value in ['${{ inputs.runner || vars.CI_RUNNER_SMALL }}', '${{ inputs.build_runner || inputs.runner || vars.CI_RUNNER_SMALL }}', '${{ vars.CI_RUNNER_SMALL }}']:
            with self.subTest(value=value):
                self.assertEqual(unsmall(yaml.safe_load('on:\n  workflow_call:\njobs:\n  a:\n    runs-on: ' + value + '\n' + cluster)), [])
        for value in ['${{ inputs.runner || vars.CI_RUNNER_STANDARD }}', '${{ inputs.runner || vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}', '${{ inputs.runner }}', 'ci-small', '${{ inputs.runner || vars.CI_RUNNER_SMALL || vars.CI_RUNNER_LARGE }}']:
            with self.subTest(value=value):
                self.assertEqual(unsmall(yaml.safe_load('on:\n  workflow_call:\njobs:\n  a:\n    runs-on: ' + value + '\n' + cluster)), ['a'])

    def hosted_pinned(self):
        return policy.load_policy(policy_value(cluster=['CI_RUNNER_SMALL', 'CI_RUNNER_STANDARD'], docker=['CI_RUNNER_STANDARD']))

    def test_pinned_may_leave_the_cluster_when_it_takes_a_hosted_label(self):
        loaded = self.hosted_pinned()
        self.assertEqual(loaded.cluster, frozenset({'CI_RUNNER_SMALL', 'CI_RUNNER_STANDARD'}))
        visual = 'jobs:\n  visual:\n    runs-on: ${{ vars.CI_RUNNER_PINNED }}\n    steps:\n      - run: npx playwright test'
        self.assertEqual(self.judge(visual, loaded, 'wacwini/marbles', 'e2e.yml'), [])
        self.assertEqual(self.judge(visual.replace('visual:', 'baselines:'), loaded, 'wacwini/marbles', 'visual-update.yml'), [])
        reaches = visual.replace('npx playwright test', 'helm pull oci://registry.network.svc.cluster.local:5000/charts/x')
        findings = self.judge(reaches, loaded, 'wacwini/marbles', 'e2e.yml')
        self.assertTrue(any('references the cluster' in f[2] for f in findings), findings)
        self.assertTrue(self.judge(visual, loaded, 'wacwini/example', 'e2e.yml'))
        called = 'jobs:\n  a:\n    uses: willfell/wac.lab.actions/.github/workflows/wac-ci.yml@main\n    with:\n      runner: ${{ vars.CI_RUNNER_PINNED }}'
        self.assertTrue(self.judge(called, loaded, 'wacwini/marbles'))
        hosted = policy.load_policy(policy_value(cluster=['CI_RUNNER_SMALL', 'CI_RUNNER_STANDARD'], jobs={'marbles': {'e2e.yml/visual': {'label': 'ubuntu-24.04-arm'}}}))
        literal = 'jobs:\n  visual:\n    runs-on: ubuntu-24.04-arm'
        self.assertEqual(self.judge(literal, hosted, 'wacwini/marbles', 'e2e.yml'), [])

    def release(self, uses, field, value):
        return 'jobs:\n  a:\n    uses: ' + uses + '\n    with:\n      ' + field + ': ' + value

    def test_a_release_call_passes_only_a_cluster_variable(self):
        loaded = policy.load_policy(POLICY_TEXT)
        listed = policy.load_policy(policy_value(jobs={'example': {'ci.yml/a': {'label': 'rpo-mac-mini'}}}))
        for uses in [self.WAC_CD, self.WAC_CI, 'willfell/wac.lab.actions/.github/workflows/wac-cd.yml@v1.43.0']:
            for field in ['runner', 'build_runner']:
                for value in ['${{ vars.CI_RUNNER_SMALL }}', '${{ vars.CI_RUNNER_STANDARD }}', '${{ inputs.runner || vars.CI_RUNNER_STANDARD }}']:
                    with self.subTest(uses=uses, field=field, value=value):
                        self.assertEqual(self.judge(self.release(uses, field, value), loaded), [])
                for value in ['${{ vars.CI_RUNNER_LARGE }}', '${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}', 'ci-standard', 'rpo-mac-mini', "''", '${{ inputs.runner }}']:
                    with self.subTest(uses=uses, field=field, value=value):
                        self.assertTrue(self.judge(self.release(uses, field, value), loaded))
                with self.subTest(uses=uses, field=field, listed=True):
                    findings = self.judge(self.release(uses, field, 'rpo-mac-mini'), listed)
                    self.assertTrue(any(f[1] == f'with.{field}' and 'cluster variable' in f[2] for f in findings), findings)
        other = self.release('willfell/wac.lab.actions/.github/workflows/techdocs.yml@main', 'runner', 'rpo-mac-mini')
        self.assertEqual(self.judge(other, listed), [])
        local = self.release('./.github/workflows/wac-cd.yml', 'runner', 'rpo-mac-mini')
        self.assertTrue(any('cluster variable' in f[2] for f in self.judge(local, listed, 'willfell/wac.lab.actions')))
        self.assertEqual(self.judge('jobs:\n  a:\n    uses: ' + self.WAC_CI + '\n    with:\n      profile: x', loaded), [])


if __name__ == '__main__':
    unittest.main()
