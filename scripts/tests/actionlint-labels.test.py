import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

SCRIPT = Path(__file__).parents[1] / "actionlint-labels.py"
spec = importlib.util.spec_from_file_location("actionlint_labels", SCRIPT)
labels = importlib.util.module_from_spec(spec)
spec.loader.exec_module(labels)

POLICY = {
    "jobs": {
        "marbles": {
            "cd.yml/cd": "CI_RUNNER_STANDARD",
            "e2e.yml/visual": {"label": "lab-playwright"},
            "visual-update.yml/baselines": {"label": "lab-playwright"},
        },
        "sauce": {"ci.yml/preflight": {"label": ["ubuntu-latest", "macos-latest"]}},
        "wac.lab.remote": {"ci.yml/server": {"label": "rpo-mac-mini"}},
    }
}


class LiteralLabelTests(unittest.TestCase):
    def test_a_repositorys_literal_labels_are_known_and_no_other_repositorys(self):
        """Marbles #862 named `lab-playwright`, which the applied policy required, and
        actionlint refused it as unknown (run 49434856728). Only the calling repository's
        entries count, so wac.lab.remote's `rpo-mac-mini` stays unknown to Marbles."""
        self.assertEqual(["lab-playwright"], labels.literal_labels(POLICY, "marbles"))
        self.assertEqual(["ubuntu-latest", "macos-latest"], labels.literal_labels(POLICY, "sauce"))
        self.assertEqual([], labels.literal_labels(POLICY, "wac"))
        self.assertEqual([], labels.literal_labels({}, "marbles"))

    def test_a_repositorys_own_config_is_kept_and_joined(self):
        existing = {"self-hosted-runner": {"labels": ["rpo-mac-mini"]}, "config-variables": ["X"]}
        merged = labels.config(POLICY, "marbles", existing)
        self.assertEqual(["rpo-mac-mini", "lab-playwright"], merged["self-hosted-runner"]["labels"])
        self.assertEqual(["X"], merged["config-variables"])
        self.assertEqual(["rpo-mac-mini"], existing["self-hosted-runner"]["labels"])

    def test_the_command_writes_the_config_from_the_environment(self):
        with tempfile.TemporaryDirectory() as work:
            out = Path(work) / "actionlint.yaml"
            env = {**os.environ, "CI_RUNNER_POLICY": json.dumps(POLICY), "GITHUB_REPOSITORY": "wacwini/marbles"}
            done = subprocess.run([sys.executable, str(SCRIPT), str(out)], cwd=work, env=env, capture_output=True, text=True)
            self.assertEqual(0, done.returncode, done.stderr)
            self.assertEqual({"self-hosted-runner": {"labels": ["lab-playwright"]}}, yaml.safe_load(out.read_text()))

    def test_an_unset_or_broken_policy_writes_an_empty_label_list(self):
        for value in ("", "{"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as work:
                out = Path(work) / "actionlint.yaml"
                env = {**os.environ, "CI_RUNNER_POLICY": value, "GITHUB_REPOSITORY": "wacwini/marbles"}
                done = subprocess.run([sys.executable, str(SCRIPT), str(out)], cwd=work, env=env, capture_output=True, text=True)
                self.assertEqual(0, done.returncode, done.stderr)
                self.assertEqual({"self-hosted-runner": {"labels": []}}, yaml.safe_load(out.read_text()))


class WorkflowTests(unittest.TestCase):
    def test_actionlint_reads_the_written_config_and_the_gate_scripts_come_first(self):
        """The gate's scripts were checked out after actionlint, so a lint failure skipped
        the checkout and the routing gate then found no script (run 49434856728). They are
        checked out first now, and actionlint is handed the written config."""
        lint = yaml.safe_load((Path(__file__).parents[2] / ".github" / "workflows" / "actionlint.yml").read_text())
        steps = lint["jobs"]["actionlint"]["steps"]
        names = [step.get("name", "") for step in steps]
        checkout = names.index("Check out the shared scripts (actions/checkout v7)")
        written = names.index("Write actionlint's runner labels")
        run = next(i for i, step in enumerate(steps) if str(step.get("uses", "")).startswith("raven-actions/actionlint"))
        self.assertLess(checkout, written)
        self.assertLess(written, run)
        self.assertEqual("-config-file ${{ steps.labels.outputs.config }}", steps[run]["with"]["flags"])
        self.assertEqual("${{ vars.CI_RUNNER_POLICY }}", steps[written]["env"]["CI_RUNNER_POLICY"])


if __name__ == "__main__":
    unittest.main()
