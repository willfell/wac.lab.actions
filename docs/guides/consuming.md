# Consuming a component

## Pin at main

Pin every wac.lab.actions workflow, action and checkout at `@main`, `wac-ci.yml` and `wac-cd.yml`
included. A merge to `main` reaches every consumer at its next run, so `main` stays backward compatible:
inputs and outputs are only added, and a breaking change ships under a new workflow or action name.
`check_compat.py` enforces this in CI. The ci-deploy gateway admits a release only from
`wac-cd.yml@refs/heads/main`.

```yaml
- uses: willfell/wac.lab.actions/lab-tools@main
```

There is no hold and no tag pin. A problem on `main` is fixed by a revert here.

A third-party action is pinned at its major tag (`actions/checkout@v4`), never a SHA or an exact
version, unless its upstream publishes no major tag. A Dockerfile base carries a tag and no digest. An
`@willfell/*` package is at its newest release within 3 days of that release. wac.lab.iac's daily fleet
drift audit fails on anything else.

Tags and CHANGELOG rows are a record; see [releasing](releasing.md).

## A fleet-rules change

The fleet rules are wac.lab.ansible `files/claude/fleet-rules.md`, installed on both minis. A change
there reaches no repository's CI.

## Reusable workflows take the caller's runner

**Every reusable workflow takes an optional `runner` input. When the caller
passes none, the job runs on the caller's `CI_RUNNER_SMALL` variable; a caller
passes `runner: ${{ vars.CI_RUNNER_STANDARD }}` for a build.** The jobs that
reach nothing in the mini's cluster (`actionlint`, both `techdocs` jobs,
`agents-md` and `wac-ci`'s `scope`) take `CI_RUNNER_PORTABLE` first and
`CI_RUNNER_SMALL` only when that is unset. A reusable
workflow's jobs run on the *caller's* runners, billed to the caller and queued
against the caller's pools, so the label has to come from the caller. A caller
that sets neither the input nor `CI_RUNNER_SMALL` fails at once instead of
landing on a hosted runner.

```yaml
jobs:
  lint:
    uses: willfell/wac.lab.actions/.github/workflows/actionlint.yml@main
    with:
      runner: ${{ vars.CI_RUNNER_STANDARD }}
```

`runs-on` receives the value as a single label, so `runner` takes one label
rather than a list. Inside `wacwini`, the fleet runner policy accepts only the
size variables; see [actionlint](../reference/actionlint.md).
