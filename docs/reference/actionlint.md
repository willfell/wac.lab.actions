# actionlint

Runs [`raven-actions/actionlint`](https://github.com/raven-actions/actionlint)
against the caller's own workflows. It provisions the action's own dependencies
first, because a self-hosted runner image does not have to carry them and
`ghcr.io/actions/actions-runner` carries none of them: `node`/`npm` for the
tool-download step, `pipx` for pyflakes, and `shellcheck` for linting `run:`
blocks. Each was a separate red job on the first ARC pool to call this workflow.
The apt step is skipped when both tools are already present, so a
GitHub-hosted caller pays nothing.

```yaml
jobs:
  lint:
    uses: willfell/wac.lab.actions/.github/workflows/actionlint.yml@vX.Y.Z
    permissions:
      contents: read
```

| Input | Meaning | Default |
| --- | --- | --- |
| `runner` | `runs-on` label the job is sent to, in the caller's repo | empty: the caller's `CI_RUNNER_SMALL` |
| `runner_policy` | `legacy`, or `fleet` for explicit fleet routing validation | `legacy` |
| `transitional_labels` | Temporary repository labels, spaces or commas | empty |
| `allowed_host_labels` | Declared host labels, spaces or commas | empty |

The runner policy itself is `scripts/runner-policy.py`, tested by
`scripts/tests/runner-policy.test.py`.

`runner_policy: legacy` remains the default: a non-`ubuntu-latest` runner
arms the original direct-label scanner, preserving existing callers.

`runner_policy: fleet` validates direct `runs-on`, matrices and reusable
`with.runner` and `with.build_runner` choices independently of where lint
runs. Inside `wacwini`, `runs-on`, `with.runner` and `with.build_runner`
accept only `${{ vars.CI_RUNNER_SMALL }}`,
`${{ vars.CI_RUNNER_STANDARD }}`, `${{ vars.CI_RUNNER_LARGE }}`,
`${{ inputs.runner || vars.CI_RUNNER_<SIZE> }}`,
`${{ inputs.build_runner || inputs.runner || vars.CI_RUNNER_<SIZE> }}`,
bare `${{ inputs.runner }}` in a `workflow_call` workflow, matrices of those,
and `allowed_host_labels`. There are three sizes: small, standard, and large;
large is for heavy test suites. A job that needs nothing from the mini's
cluster may also use `${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}`,
optionally preceded by `inputs.runner ||`. `CI_RUNNER_PORTABLE` is `lab-small`,
a label that both the mini's `ci-small` and the MacBook's `laptop-small`
(wacwini/wac.lab.laptop) carry, and the laptop cannot reach the cluster
network. So the policy refuses the portable form without its
`|| vars.CI_RUNNER_SMALL` fallback, in `with.runner` or `with.build_runner`
(a called workflow's jobs are not visible to it), and on any job whose
definition mentions `svc.cluster.local`, `localhost:30500`, `ci-deploy` or
`registry.network`. Here, actionlint, agents-md, both techdocs jobs and
wac-ci's `scope` use it. Literal `vars.*` text and empty `runs-on` values
(`[]`, or a dict without `labels`) fail. Outside the organization the literal
`ubuntu-24.04-arm` and `transitional_labels` are also accepted. `CI_HOSTED_LABEL`
and owner switches are gone.

A job may also name `runs-on: ${{ vars.CI_RUNNER_PINNED }}`, exactly that
(whitespace inside the braces aside). `CI_RUNNER_PINNED` is a repository-level
variable, set only in that repository's wac.lab.iac file, naming one mini pool
by its own name (Marbles' is `ci-playwright`), for jobs that must never run
anywhere else. It has no organization value, so in a repository without it the
job fails at once instead of landing elsewhere. The policy therefore refuses it
with any fallback (`||`, the portable form included), in a list, a `labels`
dict or a matrix, and in `with.runner` or `with.build_runner` or a `lab-route`
input. Its pools are on the mini, so unlike the portable form its jobs may
reference the cluster.

The fleet policy also accepts
`runs-on: ${{ fromJSON(needs.<route>.outputs.runners).<key> }}` and the bracket
form `['<key>']` when `<route>` is a needed job in the same workflow whose
`outputs.runners` comes from a `lab-route` step with size-variable `lab` and
`overflow` and `<key>` in its `jobs`; see [lab-route](lab-route.md). Every other
`needs.*` or `fromJSON` runner stays rejected.

Helpers bill at most two minutes per private-repository job. Tests, builds,
Docker and deployment jobs stay on our runners. Public-repository jobs are free.
Every helper has a ten-minute timeout; timeouts bound failures, not eligibility.
The library's public smoke matrix alone may request `ubuntu-latest`, explicitly
through `allowed_host_labels`; another repository cannot use that exception.
