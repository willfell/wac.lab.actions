# required

A composite action for the one job a branch rule requires. It reads the `needs`
context as JSON and fails unless every needed job succeeded or was skipped, so a
repo gets a single status check that covers all its jobs, path-filtered ones
included, in place of a copied shell loop.

```yaml
jobs:
  required:
    if: always()
    needs: [changes, gate, gates]
    runs-on: ${{ inputs.runner || vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL }}
    timeout-minutes: 5
    permissions: {}
    steps:
      - uses: willfell/wac.lab.actions/required@main
        with:
          results: ${{ toJSON(needs) }}
```

| Input | Meaning | Default |
| --- | --- | --- |
| `results` | The `needs` context as JSON, passed as `${{ toJSON(needs) }}` | required |

The action has no outputs.

**Passing.** Every job's `result` is `success` or `skipped`.

**Failing.** Any other result fails the step. The error line names each job that
did not pass and its result, for example `did not pass: gate (failure), lint
(cancelled)`. Input the action cannot read also fails: an empty `results`, text
that is not JSON, JSON that is not an object, an object with no jobs, and a job
with no `result`. A check that aggregates nothing must not pass.

Give the job `if: always()`. Without it a failed need skips `required`, and a
skipped required check reads as passing to a branch rule.

The logic is `scripts/required.py`, tested by `scripts/tests/required.test.py`.
