"""Structural validation for every composite action in this repo.

There is no test suite here and nothing else runs before a consumer does. A
malformed `action.yml` is not caught at author time or at review time -- it is
caught when someone else's deploy job fails to start, in their repo, on their
merge. These checks are the cheapest possible stand-in for that: they run in
seconds and catch the class of mistake that breaks every consumer at once.

Shell bodies are extracted here rather than shellchecked in place because
`action.yml` is YAML: shellcheck cannot see a `run:` block until something
pulls it out and gives it a shebang.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Refs a consuming workflow must never be told to use. `@main` lets an
#: unrelated push here change how someone else builds and deploys; a floating
#: major is the same hole with a slower fuse, which is exactly how `v1` went
#: stale carrying a `gh` dependency the runner image does not have.
FLOATING_REFS = ("@main", "@master")

#: The input every reusable workflow here exposes so a caller can send the job
#: to its own runners, and the default that keeps pre-input callers unchanged.
RUNNER_INPUT = "runner"
DEFAULT_RUNNER = ""
RUNS_ON_EXPRESSION = "${{ inputs.runner || vars.CI_RUNNER_SMALL }}"
RUNNER_PASSTHROUGH = "${{ inputs.runner }}"
#: An optional second input for the one job that builds (wac-ci `checks`,
#: wac-cd `build`), so a caller can send only that job to a bigger pool and
#: leave the helpers on small runners. It falls back to `runner`, so a caller
#: that passes only `runner` keeps every job where it was.
BUILD_RUNNER_INPUT = "build_runner"
BUILD_RUNS_ON_EXPRESSION = "${{ inputs.build_runner || inputs.runner || vars.CI_RUNNER_SMALL }}"
#: A job that needs nothing from the mini's cluster may also run on the
#: laptop's pool: the caller's `CI_RUNNER_PORTABLE`, falling back to its small
#: size. scripts/runner-policy.py refuses it on a job that references the cluster.
PORTABLE_RUNS_ON_EXPRESSION = "${{ inputs.runner || vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}"

#: This repo as a checkout target, the ref a gate must use for it, and the
#: guard step that proves the ref is a full commit sha before it is trusted.
SHARED_REPOSITORY = "willfell/wac.lab.actions"
WORKFLOW_SHA_EXPRESSION = "${{ job.workflow_sha }}"
WORKFLOW_SHA_GUARD = '[[ "$SHARED_WORKFLOW_SHA" =~ ^[0-9a-f]{40}$ ]]'


def _action_files() -> list[Path]:
    return sorted(REPO_ROOT.glob("*/action.yml"))


def _check_schema(path: Path, doc: dict) -> list[str]:
    problems = []
    for key in ("name", "description", "runs"):
        if not doc.get(key):
            problems.append(f"{path}: missing top-level `{key}`")

    runs = doc.get("runs") or {}
    if runs.get("using") != "composite":
        problems.append(f"{path}: runs.using is {runs.get('using')!r}, expected 'composite'")

    for index, step in enumerate(runs.get("steps") or []):
        where = f"{path}: runs.steps[{index}]"
        if "run" in step and not step.get("shell"):
            # A composite step with `run:` and no `shell:` is rejected by the
            # Actions runner at load time, before any step executes.
            problems.append(f"{where}: has `run` but no `shell`")
        if "run" in step and "uses" in step:
            problems.append(f"{where}: has both `run` and `uses`")

    for name, spec in (doc.get("inputs") or {}).items():
        if not (spec or {}).get("description"):
            problems.append(f"{path}: input `{name}` has no description")
        if (spec or {}).get("required") and "default" in (spec or {}):
            problems.append(f"{path}: input `{name}` is required but also has a default")

    return problems


def _check_no_floating_refs(path: Path) -> list[str]:
    text = path.read_text()
    return [
        f"{path}: pins a floating ref ({ref}) -- consumers must be given an exact tag"
        for ref in FLOATING_REFS
        if ref in text
    ]


def _workflow_files() -> list[Path]:
    return sorted((REPO_ROOT / ".github/workflows").glob("*.yml"))


def _triggers(doc: dict) -> dict:
    """The workflow's triggers as a mapping, whichever form `on:` was written in.

    PyYAML resolves an unquoted `on:` key to True, so triggers live under
    doc[True] rather than doc["on"]. GitHub also accepts a single event as a
    string (`on: workflow_call`) or a list of events, neither of which carries
    configuration.
    """
    triggers = doc.get("on") or doc.get(True) or {}
    if isinstance(triggers, str):
        return {triggers: None}
    if isinstance(triggers, list):
        return {event: None for event in triggers if isinstance(event, str)}
    return triggers if isinstance(triggers, dict) else {}


def _is_reusable(doc: dict) -> bool:
    return "workflow_call" in _triggers(doc)


def _check_reusable_workflow(path: Path, doc: dict) -> list[str]:
    problems = []
    if not doc.get("name"):
        problems.append(f"{path}: reusable workflow missing top-level `name`")
    if not doc.get("jobs"):
        problems.append(f"{path}: reusable workflow has no `jobs`")
    problems.extend(_check_no_floating_refs(path))
    problems.extend(_check_runner_is_a_caller_choice(path, doc))
    problems.extend(_check_gate_identity(path, doc))
    problems.extend(_check_shared_checkouts(path, doc))
    problems.extend(_check_no_environment(path, doc))
    return problems


def _check_no_environment(path: Path, doc: dict) -> list[str]:
    """A reusable workflow job may not name an environment.

    A job that names an environment puts an `environment` claim in its OIDC
    token, and the release gateway rejects tokens that carry one. The job
    would also bind every caller to an environment it may not have.
    """
    return [
        f"{path}: job {name!r} declares `environment` -- environments belong to the "
        "caller's workflow, not to a shared one"
        for name, job in (doc.get("jobs") or {}).items()
        if "environment" in (job or {})
    ]


def _check_shared_checkouts(path: Path, doc: dict) -> list[str]:
    """Every checkout of this repo must be pinned to the defining commit.

    A reusable workflow runs this repo's scripts from a checkout. Anything but
    the commit the caller pinned (`job.workflow_sha`) would let a push to main
    change a consumer's CI, and the sha is validated first so an empty or
    malformed expression cannot fall back to the default branch. Credentials
    are not persisted because the checked-out scripts are not trusted with the
    caller's token.
    """
    problems = []
    for name, job in (doc.get("jobs") or {}).items():
        steps = (job or {}).get("steps") or []
        for index, step in enumerate(steps):
            with_ = step.get("with") or {}
            if str(with_.get("repository") or "").lower() != SHARED_REPOSITORY:
                continue
            where = f"{path}: job {name!r} steps[{index}]"
            if with_.get("ref") != WORKFLOW_SHA_EXPRESSION:
                problems.append(
                    f"{where}: shared checkout must use ref {WORKFLOW_SHA_EXPRESSION}, "
                    f"not {with_.get('ref')!r}"
                )
            if with_.get("persist-credentials") is not False:
                problems.append(f"{where}: shared checkout must set `persist-credentials: false`")
            if not any(
                (previous.get("env") or {}).get("SHARED_WORKFLOW_SHA") == WORKFLOW_SHA_EXPRESSION
                and previous.get("run") == WORKFLOW_SHA_GUARD
                for previous in steps[:index]
            ):
                problems.append(f"{where}: no SHA validation step before the shared checkout")
    return problems


def _check_gate_identity(path: Path, doc: dict) -> list[str]:
    if path.name not in ("agents-md.yml", "techdocs.yml", "actionlint.yml"):
        return []
    steps = (doc.get("jobs", {}).get("actionlint" if path.name == "actionlint.yml" else "gate") or {}).get("steps", [])
    shared = [(index, step) for index, step in enumerate(steps)
              if step.get("with", {}).get("repository") == "willfell/wac.lab.actions"]
    if len(shared) != 1:
        return [f"{path}: gate must check out exactly one shared source"]
    index, step = shared[0]
    problems = []
    if step["with"].get("ref") != "${{ job.workflow_sha }}":
        problems.append(f"{path}: shared gate source must use the defining job.workflow_sha")
    if not any(previous.get("env", {}).get("SHARED_WORKFLOW_SHA") == "${{ job.workflow_sha }}"
               and previous.get("run") == '[[ "$SHARED_WORKFLOW_SHA" =~ ^[0-9a-f]{40}$ ]]'
               for previous in steps[:index]):
        problems.append(f"{path}: missing SHA validation before shared checkout could select main")
    return problems


def _check_runner_is_a_caller_choice(path: Path, doc: dict) -> list[str]:
    """A reusable workflow must let the caller pick the runner.

    A reusable-workflow job runs on the CALLER's runners, billed to the caller
    and queued against the caller's pools. The caller's `CI_RUNNER_SMALL`
    variable chooses the runner unless the caller passes `runner`. The input
    defaults to an empty string, so a caller with neither fails at once
    instead of silently landing on a hosted runner.
    """
    call = _triggers(doc).get("workflow_call") or {}
    declared = (call.get("inputs") or {}) if isinstance(call, dict) else {}

    problems = []
    if RUNNER_INPUT not in declared:
        problems.append(
            f"{path}: reusable workflow declares no `{RUNNER_INPUT}` input -- its jobs "
            "run on the caller's runners, so the caller has to be able to choose them"
        )
    elif declared[RUNNER_INPUT].get("default") != DEFAULT_RUNNER:
        problems.append(
            f"{path}: `{RUNNER_INPUT}` defaults to "
            f"{declared[RUNNER_INPUT].get('default')!r}, not {DEFAULT_RUNNER!r} -- "
            "changing the default changes every existing caller's runner silently"
        )

    for name, job in (doc.get("jobs") or {}).items():
        job = job or {}
        if "uses" in job:
            # A nested call has no runner of its own: the callee picks one from
            # the `runner` input, so the only thing to hold is the pass-through.
            if "runs-on" in job:
                problems.append(
                    f"{path}: job {name!r} calls a reusable workflow and must not set "
                    "`runs-on`; the called workflow chooses its runner"
                )
            if (job.get("with") or {}).get(RUNNER_INPUT) != RUNNER_PASSTHROUGH:
                problems.append(
                    f"{path}: job {name!r} calls a reusable workflow without "
                    f"`with.{RUNNER_INPUT}: {RUNNER_PASSTHROUGH}`, so the caller's runner "
                    "choice would not reach it"
                )
            continue
        runs_on = job.get("runs-on")
        if runs_on == BUILD_RUNS_ON_EXPRESSION:
            build = declared.get(BUILD_RUNNER_INPUT)
            if not isinstance(build, dict) or build.get("type") != "string" or build.get("default") != DEFAULT_RUNNER:
                problems.append(
                    f"{path}: job {name!r} reads `{BUILD_RUNNER_INPUT}`, which the workflow "
                    f"must declare as a string input defaulting to {DEFAULT_RUNNER!r}"
                )
            continue
        if runs_on not in (RUNS_ON_EXPRESSION, PORTABLE_RUNS_ON_EXPRESSION):
            problems.append(
                f"{path}: job {name!r} has `runs-on: {runs_on}` instead of "
                f"{RUNS_ON_EXPRESSION} -- a hardcoded label here lands in every "
                "consumer's pipeline and cannot be overridden from the caller"
            )
    return problems


def _shellcheck(path: Path, doc: dict) -> list[str]:
    problems = []
    steps = (doc.get("runs") or {}).get("steps") or []
    with tempfile.TemporaryDirectory() as tmp:
        for index, step in enumerate(steps):
            body = step.get("run")
            if not body or step.get("shell") != "bash":
                continue
            # GitHub expands ${{ ... }} before bash ever sees it. Left in place
            # it is a syntax error, so substitute a harmless placeholder and
            # check the shape of the script around it.
            scrubbed = _strip_expressions(body)
            script = Path(tmp) / f"step_{index}.sh"
            script.write_text("#!/usr/bin/env bash\n" + scrubbed)
            result = subprocess.run(
                ["shellcheck", "--severity=warning", "--shell=bash", str(script)],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                label = step.get("name") or f"steps[{index}]"
                problems.append(f"{path}: shellcheck failed for {label!r}\n{result.stdout}")
    return problems


def _strip_expressions(body: str) -> str:
    out = []
    rest = body
    while "${{" in rest:
        head, _, tail = rest.partition("${{")
        _, _, tail = tail.partition("}}")
        out.append(head)
        out.append("GHA_EXPR")
        rest = tail
    out.append(rest)
    return "".join(out)


def main() -> int:
    actions = _action_files()
    if not actions:
        print("::error::no */action.yml found -- this check would pass vacuously")
        return 1

    problems: list[str] = []
    for path in actions:
        try:
            doc = yaml.safe_load(path.read_text())
        except yaml.YAMLError as exc:
            problems.append(f"{path}: does not parse as YAML: {exc}")
            continue
        problems.extend(_check_schema(path, doc))
        problems.extend(_check_no_floating_refs(path))
        problems.extend(_shellcheck(path, doc))

    reusable = []
    for path in _workflow_files():
        try:
            doc = yaml.safe_load(path.read_text())
        except yaml.YAMLError as exc:
            problems.append(f"{path}: does not parse as YAML: {exc}")
            continue
        if _is_reusable(doc):
            reusable.append(path)
            problems.extend(_check_reusable_workflow(path, doc))
    if not reusable:
        problems.append(
            ".github/workflows: no reusable workflow found -- the reusable-workflow "
            "checks would pass vacuously"
        )

    for problem in problems:
        print(f"::error::{problem}")
    print(
        f"checked {len(actions)} composite action(s) and {len(reusable)} reusable "
        f"workflow(s); {len(problems)} problem(s)"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
