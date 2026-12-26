# fleet-gates

One reusable workflow that runs the fleet's two repository gates, `actionlint`
and `techdocs`, so a repo calls one job instead of two and a gate
added later reaches every caller from this repository alone. It calls the
workflows by local path, so each gate runs at the same ref as `fleet-gates`
itself, and a hold on `fleet-gates` holds the gates inside it.

```yaml
jobs:
  gates:
    uses: willfell/wac.lab.actions/.github/workflows/fleet-gates.yml@main
    permissions:
      contents: read
    with:
      runner: ${{ inputs.runner }}
```

| Input | Meaning | Default |
| --- | --- | --- |
| `runner` | `runs-on` label every gate is sent to, in the caller's repo | empty: the caller's runner variables |
| `runner_policy` | Runner policy mode passed to `actionlint`, `legacy` or `fleet` | `fleet` |
| `transitional_labels` | Temporary repository labels passed to `actionlint`, spaces or commas | empty |
| `allowed_host_labels` | Declared host labels passed to `actionlint`, spaces or commas | empty |
| `actionlint` | Run the `actionlint` gate | `true` |
| `techdocs` | Run the `techdocs` gate | `true` |
| `agents_md` | Ignored; the [`agents-md`](#agents-md) gate is retired | `false` |

The workflow declares no secrets and no outputs. No input is required: a caller
that passes none runs both gates on its own runner variables under the
fleet runner policy.

**Switches.** A caller that filters each gate by the paths a change touched
passes the filter's result as the matching input, for example
`techdocs: ${{ needs.changes.outputs.docs == 'true' }}`. A gate switched off is
skipped, and a skipped job counts as passing for [`required`](required.md).

**Runner.** `runner` goes to every gate unchanged. The `actionlint` gate
also validates every caller's `with.runner` expression under the fleet policy,
so the expression a caller passes here is held to the same rules as any other
(`docs/reference/actionlint.md`).

**Jobs.** The two jobs are named `lint` and `techdocs`, the names
`wac-ci` already uses, so a caller's `needs` list names `gates` and not the
inner jobs.

## agents-md

A retired reusable workflow that prints a notice and checks nothing. It and the
`agents_md` input above stay only because `check_compat.py` refuses to remove a
component or an input that callers on `main` may name. Delete any call to it.

| Input | Meaning | Default |
| --- | --- | --- |
| `runner` | `runs-on` label the job is sent to, in the caller's repo | empty: the caller's `CI_RUNNER_PORTABLE`, then `CI_RUNNER_SMALL` |
