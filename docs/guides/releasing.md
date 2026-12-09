# Changing and releasing a component

A merge to `main` is live for every consumer at its next run, so a change is
shipped when it merges. Tags and CHANGELOG rows are a record. No consumer pins a tag.
Only the `wac-ci.yml` and `wac-cd.yml` pair of a `cd.yml` repo stays on one exact tag, and
its bump is its own task, driven by `CHANGELOG.md` and `CONSUMERS.md` (see
[Consuming a component](consuming.md)).

## What a change carries

A pull request that changes a component's behaviour carries, in the same PR:

- the code, under `lab-*/action.yml`, `.github/workflows/` or `scripts/`;
- a test that fails without it: the scenario tests under `scripts/tests/`, or
  `.github/scripts/` for the structural checks;
- the component's reference page under `docs/reference/`, kept in step with its
  inputs, secrets and outputs (`.github/scripts/test_docs.py` fails when a table
  and the component disagree);
- a `CHANGELOG.md` row naming the **components** it changed, never paths. A
  change under `scripts/` changes every component that runs that script; the
  table at the top of `CHANGELOG.md` says which, and the docs test fails when a
  script is missing from it.

A new component also gets a reference page filed in `mkdocs.yml`'s nav, a row
in `README.md`'s component table, and a row in `docs/index.md`'s. README-only,
docs-only and CI-only changes are not releases and get no row.

Write the row in the PR, not at tag time. A changelog written at tag time is
written from memory, and the components column is the part consumers rely on.

## Which number to move

All components share one tag, so the version describes the repo, not any one
component:

- **patch**: a fix inside a component that does not change its inputs, outputs,
  or what a caller must pass.
- **minor**: a new component, a new optional input, or a behaviour change a
  caller could notice. A removed component or input, or a new *required* input,
  is refused by `check_compat.py` because consumers run `main`; it ships under a
  new component name.
- **major**: reserved. Nothing has needed one; `v1` is deliberately not
  maintained as a floating pointer, so a major bump would buy only the label.

## Cutting the tag

Tags are created by hand, after the PR has merged, and only by or at the
request of the repo's owner. Nothing computes them, and merging publishes
nothing.

```sh
git tag vX.Y.Z && git push origin vX.Y.Z
```

Never move, delete or re-point a published tag: the deploy pair pins one, and a
bad release is fixed by a new tag.

## A fleet-rules change

`agents-md/fleet-rules.md` is rendered verbatim into every fleet repo's
AGENTS.md tail. A merge that changes it fails every `agents-md` consumer's gate
on its next PR until that consumer re-renders, which is intended: a stale tail
cannot go unnoticed. The CHANGELOG row must say so. Re-render this repo's own AGENTS.md in the same PR with
`uv run scripts/agents-md.py render`.
