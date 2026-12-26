# Consumers

Every consumer pins every component at `@main`, so a merge here reaches all of
them at their next run ([consuming](docs/guides/consuming.md)). wac.lab.iac's
daily `scripts/fleet_drift.py` fails on any other pin in the `wacwini`
repositories.

This page keeps no list, since a copy goes stale. To see who calls a component
before changing it:

```sh
for owner in willfell wacwini; do
  gh search code 'willfell/wac.lab.actions' --owner "$owner" --limit 100 \
    --json repository,path
done
```

Count only `.github/` workflow and action files; the search also matches prose.
It can lag a push or miss a repository, so an empty result does not prove a
component unused: read the default branches, listed with
`gh repo list <owner> --no-archived`. Look also for an `actions/checkout` of
`willfell/wac.lab.actions`, which runs a script from here directly, as wac.lab's
`ci-deploy-denial.yml` does.

Old tags stay published for the repositories that still name one: the personal
`willfell/ero-copilot-iac` and `willfell/homebrew-sauce`, `wacwini/baton`, which
is shut down, and the archived `egnyte-mcp`.
