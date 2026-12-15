#!/usr/bin/env python3
"""Write the actionlint config a fleet lint run uses, so actionlint knows each literal runner label the fleet policy lists.

actionlint refuses a `runs-on` label it does not know, and it knows only GitHub's hosted
labels. A job the organization's `CI_RUNNER_POLICY` lists under `jobs` with a literal
`{label: ...}` (Marbles' `visual` on the Lab lane `lab-playwright`, for one) must name that
label, so without this its own lint fails on the label the policy requires. The labels come
from the policy entries of the calling repository alone, so a literal Lab label in a job the
policy does not list is still unknown to actionlint. A repository's own
`.github/actionlint.yaml` or `.yml` is kept: its keys are copied and its labels joined.

Usage: actionlint-labels.py <output path>
Reads CI_RUNNER_POLICY and GITHUB_REPOSITORY from the environment; prints the output path.
"""

import json
import os
import sys
from pathlib import Path

import yaml

REPOSITORY_CONFIGS = (Path(".github/actionlint.yaml"), Path(".github/actionlint.yml"))


def literal_labels(policy, repository):
    """Every label a literal `{label: ...}` entry of ``repository`` in ``policy`` names, in order."""
    found = []

    def add(value):
        if isinstance(value, str):
            if value not in found:
                found.append(value)
        elif isinstance(value, list):
            for item in value:
                add(item)

    for entry in ((policy or {}).get("jobs") or {}).get(repository, {}).values():
        if isinstance(entry, dict):
            add(entry.get("label"))
    return found


def config(policy, repository, existing):
    """``existing`` with the repository's literal policy labels joined to its self-hosted labels."""
    merged = dict(existing or {})
    hosted = dict(merged.get("self-hosted-runner") or {})
    labels = list(hosted.get("labels") or [])
    for label in literal_labels(policy, repository):
        if label not in labels:
            labels.append(label)
    hosted["labels"] = labels
    merged["self-hosted-runner"] = hosted
    return merged


def main(argv):
    if len(argv) != 2:
        print("usage: actionlint-labels.py <output path>", file=sys.stderr)
        return 2
    raw = os.environ.get("CI_RUNNER_POLICY", "").strip()
    try:
        policy = json.loads(raw) if raw else {}
    except ValueError:
        print("::warning::CI_RUNNER_POLICY is not JSON; actionlint gets no fleet labels", file=sys.stderr)
        policy = {}
    repository = os.environ.get("GITHUB_REPOSITORY", "").split("/")[-1]
    existing = next((yaml.safe_load(path.read_text()) for path in REPOSITORY_CONFIGS if path.is_file()), None)
    out = Path(argv[1])
    out.write_text(yaml.safe_dump(config(policy, repository, existing), sort_keys=False))
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
