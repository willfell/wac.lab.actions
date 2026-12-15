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
    uses: willfell/wac.lab.actions/.github/workflows/actionlint.yml@main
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
a label that both the mini's `ci-portable` and the second mini's `mini2-small`
carry, and the second mini cannot reach the mini's cluster network. So the policy refuses the portable form without its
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

## The policy from `CI_RUNNER_POLICY`

Everything above is the policy while the caller's organization variable
`CI_RUNNER_POLICY` is unset or empty, and outside `wacwini` and under
`runner_policy: legacy` always. When a `wacwini` caller runs the fleet policy
and the variable holds a value, the rules come from it instead. wac.lab.iac
writes it from wacwini/wac.lab's `k8s/generated/fleet/fleet.json`, which is
rendered from `k8s/values/ci/arc-runners.pools.yaml`, so a route added to that
file reaches this check with no release here. The routing step reads it through
its `env`; no `runs-on` reads it, so a bad value can fail lint and never moves a
job.

The value is compact JSON with four keys and an optional fifth, `docker`:

```json
{
  "variables": ["CI_RUNNER_LARGE", "CI_RUNNER_PINNED", "CI_RUNNER_PORTABLE", "CI_RUNNER_SMALL", "CI_RUNNER_STANDARD"],
  "cluster": ["CI_RUNNER_PINNED", "CI_RUNNER_SMALL", "CI_RUNNER_STANDARD"],
  "scoped": {"CI_RUNNER_PINNED": ["marbles"]},
  "docker": ["CI_RUNNER_STANDARD"],
  "jobs": {
    "marbles": {"ci.yml/visual": "CI_RUNNER_PINNED"},
    "wac.lab.remote": {"ci.yml/server": {"label": "rpo-mac-mini"}},
    "sauce": {"ci.yml/preflight": {"label": ["sauce", ["self-hosted", "macOS", "ARM64"]]}}
  }
}
```

- `variables`: every variable a job may name, each `CI_RUNNER_<NAME>`, with
  `CI_RUNNER_PORTABLE` and `CI_RUNNER_SMALL` always among them, since the
  portable fallback form names both.
- `cluster`: the variables whose every lane is answered by the mini alone, a
  subset of `variables` that always holds `CI_RUNNER_SMALL`.
- `scoped`: each variable with no organization value, to the repository names
  that may read it, at least one each.
- `docker`: optional. The variables a job with `services:` or `container:` may
  name, a subset of `variables`. Without the key, rule 5 is not applied.
- `jobs`: repository name, then `<workflow file>/<job id>`, to the one variable
  that job must name, or to `{"label": ...}`: a label, or a list of whole
  `runs-on` values (a label or a list of labels), for a job outside the
  variable scheme.

A value that is not exactly that shape, including one that repeats a key, fails
lint with one error naming `CI_RUNNER_POLICY` and is applied in no part.

The six rules:

1. Every `runs-on`, `with.runner` and `with.build_runner` names a declared
   variable as `vars.X`, `inputs.runner || vars.X`,
   `inputs.build_runner || inputs.runner || vars.X`, the portable fallback
   form, a matrix of those, a `lab-route` output whose `lab` and `overflow` name
   declared variables with an organization value, or bare `inputs.runner` in a
   `workflow_call` workflow. Plain `vars.CI_RUNNER_PORTABLE` is accepted.
   A literal label, an undeclared variable and any other expression fail.
   `allowed_host_labels` admits nothing.
2. A scoped variable is read only by a repository listed under it, only as a
   job's whole `runs-on` (`${{ vars.X }}`), never in a fallback, a list, a
   matrix or a called workflow's input.
3. A job whose definition mentions `svc.cluster.local`, `localhost:30500`,
   `ci-deploy` or `registry.network` names only cluster variables. A variable
   that is not a cluster variable is never handed to a called workflow, whose
   jobs are not visible here: `CI_RUNNER_LARGE`'s repository overrides send
   jobs to the second mini or AWS, which cannot reach the registry.
4. A job listed under `jobs` names exactly its variable, or its `runs-on` (or a
   called workflow's `with.runner`), and each value its matrix gives it, is
   exactly one of its label's values. A listed job that no workflow defines
   fails, naming it.
5. With `docker` in the policy, a job with `services:` or `container:` names
   only docker variables, unless it is a listed `{"label": ...}` job. A job
   routed by `lab-route` is held to it through the router step's `lab` and
   `overflow`, both of which must be docker variables.
6. A call to `wac-cd.yml` or `wac-ci.yml` passes `runner` and `build_runner`
   only as a cluster variable, `${{ vars.X }}` or `inputs.runner || vars.X`;
   a bare `inputs.runner` fails, and so does a literal label, even for a job
   listed under `jobs`.

Helpers bill at most two minutes per private-repository job. Tests, builds,
Docker and deployment jobs stay on our runners. Public-repository jobs are free.
Every helper has a ten-minute timeout; timeouts bound failures, not eligibility.
The library's public smoke matrix alone may request `ubuntu-latest`, explicitly
through `allowed_host_labels`; another repository cannot use that exception.
