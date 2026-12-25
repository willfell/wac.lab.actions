# agents-md

Retired on 2026-12-25. The workflow prints a notice and checks nothing.

It compared each repository's `AGENTS.md` with a tail rendered from its
`catalog-info.yaml` and the fleet rules. The fleet rules are one file now,
wac.lab.ansible `files/claude/fleet-rules.md`, installed on both minis as
`~/.claude/fleet-rules.md`, and `AGENTS.md` is written by hand from top to
bottom, so nothing is left to compare. The `wac:agents-md` skill in wac.plugins
says what the file holds.

The workflow and the `agents_md` input of [`fleet-gates`](fleet-gates.md) stay
because callers run `main`: `check_compat.py` refuses to remove a component or
an input. A caller should delete the call.

| Input | Meaning | Default |
| --- | --- | --- |
| `runner` | `runs-on` label the job is sent to, in the caller's repo | empty: the caller's `CI_RUNNER_SMALL` |
