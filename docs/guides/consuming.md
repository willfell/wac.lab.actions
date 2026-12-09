# Consuming a component

## Pin at main

Pin every wac.lab.actions workflow, action and checkout at `@main`. A merge to `main` reaches every consumer at its next run, so `main` stays backward compatible: inputs and outputs are only added, and a breaking change ships under a new workflow or action name. `check_compat.py` enforces this in CI.

```yaml
- uses: willfell/wac.lab.actions/lab-tools@main
```

Exception: a repo with `cd.yml` pins `wac-ci.yml` and `wac-cd.yml` at one exact tag, because the ci-deploy gateway trusts only a tagged `wac-cd.yml`. Bump that pair when the CHANGELOG lists either.

A repo that must wait out a problem may hold on an exact commit SHA. A hold is listed by wac.lab.iac's daily fleet drift audit and counts as drift after 14 days.

Nothing else is pinned to a tag or a floating major. Tags and CHANGELOG rows are a record; see [releasing](releasing.md).

## Keeping third-party pins current: the Renovate presets

Renovate, once the Mend GitHub App is installed on `wacwini`, keeps third-party actions, toolchain versions, Docker bases and npm dependencies current. A repo's `renovate.json` extends one of two presets kept here, so a policy change is one edit in this repo:

- `github>willfell/wac.lab.actions//renovate/fleet` opens no update for `willfell/wac.lab.actions`, `wacwini/*` or `@willfell/*`, groups everything else into one PR per repo opened at most once a month (the first day, UTC), and never automerges.
- `github>willfell/wac.lab.actions//renovate/fleet-automerge` is the same and automerges a green PR through Renovate's own merge (`platformAutomerge: false`). Use it only in a repo where a merge deploys nothing; a repo whose merge deploys stays on `renovate/fleet`.

A vulnerability alert opens its PR at once, outside the monthly schedule, in both presets. `python3 scripts/tests/renovate-preset.test.py` and `renovate-config-validator` guard them in CI.

## Bumping the deploy pair: the two tables

- [CHANGELOG.md](https://github.com/willfell/wac.lab.actions/blob/main/CHANGELOG.md)
  names the **components** each tag changed. A consumer pinning only components
  a tag does not list can bump without re-testing. A tag that touches only
  `scripts/` still changes the components that run those scripts; the table at
  its top maps each script to its components.
- [CONSUMERS.md](https://github.com/willfell/wac.lab.actions/blob/main/CONSUMERS.md)
  lists every pinned component, repo and file, as merged on each default branch.

Bumping a tag means reading the changelog for the components that moved, then
walking the consumers table for the repos pinning those. A consumer whose
components are untouched needs no PR; one whose components moved and is
skipped runs old code indefinitely, with nothing to say so. A tag whose row says
the fleet rules changed fails every `agents-md` consumer's gate until that
consumer re-renders its AGENTS.md tail in the bump PR; see
[agents-md](../reference/agents-md.md).

## Reusable workflows take the caller's runner

**Every reusable workflow takes an optional `runner` input. When the caller
passes none, the job runs on the caller's `CI_RUNNER_SMALL` variable; a caller
passes `runner: ${{ vars.CI_RUNNER_STANDARD }}` for a build.** A reusable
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
