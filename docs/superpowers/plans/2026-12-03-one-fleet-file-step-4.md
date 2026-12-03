# One fleet file, step 4: the data-driven runner policy — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `actionlint`'s fleet runner policy reads its rules from the organization variable `CI_RUNNER_POLICY` and, while that variable is unset or empty, behaves exactly as v1.40.0.

**Architecture:** `scripts/runner-policy.py` gains a `Policy` record, a strict loader for the variable's JSON, and a `policy_scan` beside the untouched `fleet_scan`. `actionlint.yml` passes `vars.CI_RUNNER_POLICY` to the script through one `env` entry; no `runs-on` reads it. `main()` picks `policy_scan` only for a `wacwini` repository with `--policy fleet` and a non-empty value.

**Tech Stack:** Python 3 standard library plus PyYAML (as today), `unittest`, GitHub Actions.

**Spec:** wacwini/wac.lab `docs/superpowers/specs/2026-12-03-one-fleet-file-design.md`, sections "wac.lab.actions", "No per-repository guard", "Order" (step 4) and "Review".

## Global Constraints

- Repository: willfell/wac.lab.actions, branch off `origin/main` (d8a3f94, tag v1.40.0).
- Unset or empty `CI_RUNNER_POLICY`: findings, messages and exit codes identical to v1.40.0 for every input. The existing tests in `scripts/tests/runner-policy.test.py` pass unedited.
- A malformed value fails lint with one `::error::` naming `CI_RUNNER_POLICY` and changes no `runs-on`: no workflow's `runs-on` reads the variable.
- `legacy` policy mode never reads the variable.
- A repository outside `wacwini` never reads the variable.
- No new `actionlint.yml` input. The spec's `CI_RUNNER_CLUSTER_VARIABLES` input is superseded by `CI_RUNNER_POLICY`, as the spec's last guard paragraph says.
- Release is minor: v1.41.0. The tag is cut only when the owner asks, after merge (AGENTS.md Boundaries).
- No comments in YAML; no emoji; the skip-ci marker nowhere in commits or the PR body.
- The PR goes to runners-orch before merge.

## The variable

Compact JSON, written by wac.lab.iac in step 5 from wac.lab's `fleet.json`. The loader accepts exactly these four keys:

```json
{
  "variables": ["CI_RUNNER_LARGE", "CI_RUNNER_PINNED", "CI_RUNNER_PORTABLE", "CI_RUNNER_SMALL", "CI_RUNNER_STANDARD"],
  "cluster": ["CI_RUNNER_PINNED", "CI_RUNNER_SMALL", "CI_RUNNER_STANDARD"],
  "scoped": {"CI_RUNNER_PINNED": ["marbles"]},
  "jobs": {
    "marbles": {"ci.yml/visual": "CI_RUNNER_PINNED"},
    "wac.lab.remote": {"rpo.yml/drill": {"label": "rpo-mac-mini"}}
  }
}
```

- `variables`: every declared variable, each matching `^CI_RUNNER_[A-Z0-9_]+$`.
- `cluster`: the cluster variables, a subset of `variables`.
- `scoped`: each variable with no organization default, to the repository names (no owner) that may read it; keys a subset of `variables`.
- `jobs`: repository name to `<workflow file>/<job id>` to a declared variable or `{"label": "<name>"}`. The file part matches `^[A-Za-z0-9._-]+\.ya?ml$`, the job id `^[A-Za-z_][A-Za-z0-9_-]*$`.

Step 5 must write this shape; this plan's tests fix it.

## Review Focus

1. A value with an extra key, a missing key, a `cluster` name not in `variables`, or a job value naming an undeclared variable: refused as malformed, never partly applied.
2. A `wacwini` repository whose workflows are all legal today and `CI_RUNNER_POLICY` unset: accepted with the same message as v1.40.0.
3. `inputs.runner || vars.CI_RUNNER_LARGE` on a job that pushes to `registry.network.svc.cluster.local`: refused once LARGE is not a cluster variable.
4. A scoped variable (no organization default) in a fallback, a list, a matrix or `with.runner`: refused as today's `CI_RUNNER_PINNED` is.
5. A listed job renamed in its workflow: the listed key no longer exists, and lint fails naming it.

---

### Task 1: The policy loader

**Files:**
- Modify: `scripts/runner-policy.py`
- Test: `scripts/tests/runner-policy.test.py` (new class `PolicyLoaderTests`)

**Interfaces:**
- Produces: `Policy` (frozen dataclass: `variables: frozenset[str]`, `cluster: frozenset[str]`, `scoped: dict[str, frozenset[str]]`, `jobs: dict[str, dict[str, str | Label]]`); `Label(str)` for a literal label entry; `load_policy(text: str | None) -> Policy | None`, `None` for `None`, empty or whitespace-only text, `ValueError` with a message starting `CI_RUNNER_POLICY ` for anything malformed.

- [ ] **Step 1: Failing tests.** `test_unset_or_empty_is_no_policy` (`None`, `''`, `'  \n'` give `None`); `test_the_documented_value_loads` (the JSON above gives the expected sets, `jobs['wac.lab.remote']['rpo.yml/drill'] == 'rpo-mac-mini'` and is a `Label`); `test_malformed_values_are_refused`, subTests each expecting `ValueError` matching `^CI_RUNNER_POLICY `: not JSON, a JSON list, a missing key, an extra key, `variables` not a list, a bad variable name, a `cluster` name not declared, a `scoped` key not declared, a `scoped` repository that is not a string, a job value naming an undeclared variable, a `{"label": ""}`, a `{"label": "x", "y": 1}`, a job key without `/`, a job key whose file is not `.yml`/`.yaml`.
- [ ] **Step 2:** `python3 scripts/tests/runner-policy.test.py PolicyLoaderTests`; expect failures on the missing `load_policy`.
- [ ] **Step 3: Implement** with `json.loads`; check types before building sets.
- [ ] **Step 4:** Run the whole test file; expect pass, the old tests unedited.
- [ ] **Step 5:** Commit `feat(actionlint): load the fleet runner policy from CI_RUNNER_POLICY`.

### Task 2: Rules 1 to 3 from data

**Files:**
- Modify: `scripts/runner-policy.py`
- Test: `scripts/tests/runner-policy.test.py` (new class `PolicyScanTests`)

**Interfaces:**
- Consumes: `Policy`, `Label`, `load_policy` (Task 1).
- Produces: `policy_scan(path: Path, repository: str, policy: Policy) -> tuple[list[tuple[str, str, str]], set[str]]`, the findings in `fleet_scan`'s `(job, key, message)` shape and the `<file name>/<job id>` keys seen in that file.

Shapes accepted for a declared variable `X` (whitespace inside `${{ }}` free, as today): `vars.X`; `inputs.runner || vars.X`; `inputs.build_runner || inputs.runner || vars.X`; `vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL` with optional `inputs.runner ||`, which resolves to `CI_RUNNER_PORTABLE`; bare `inputs.runner` in a `workflow_call` workflow; a matrix of those; the `lab-route` form, whose `lab` and `overflow` must name declared variables that are not scoped. Every other expression, a `vars.*` name not declared, and a literal label fail rule 1 unless Task 3 lists the job.

- [ ] **Step 1: Failing tests**, with `POLICY` the documented value and `ORG = 'wacwini/example'`:
  - `test_a_declared_variable_in_each_legal_shape_passes` (every shape above, `runs-on` and `with.runner`, for SMALL and STANDARD).
  - `test_plain_portable_passes_once_the_policy_is_set` (`${{ vars.CI_RUNNER_PORTABLE }}` on a job with `run: make lint`).
  - `test_an_undeclared_variable_fails` (`vars.CI_RUNNER_HUGE`, finding names it).
  - `test_a_scoped_variable_is_read_only_by_its_repositories` (`CI_RUNNER_PINNED` as a whole `runs-on`: `wacwini/marbles` passes, `wacwini/example` fails naming the variable and `marbles`).
  - `test_a_scoped_variable_stands_alone` (in a fallback, a list, a matrix and `with.runner`: each fails, in `wacwini/marbles`).
  - `test_a_job_that_references_the_cluster_names_a_cluster_variable` (each of today's four cluster strings with `vars.CI_RUNNER_LARGE`, `inputs.runner || vars.CI_RUNNER_LARGE` and the portable form fails; with SMALL, STANDARD and PINNED in marbles passes; a matrix of SMALL and LARGE on a cluster job fails).
  - `test_a_non_cluster_variable_is_not_handed_to_a_called_workflow` (`with.runner: ${{ vars.CI_RUNNER_LARGE }}` fails; `${{ vars.CI_RUNNER_STANDARD }}` passes).
  - `test_the_seen_keys_are_file_and_job` (a file `ci.yml` with jobs `a` and `b` gives `{'ci.yml/a', 'ci.yml/b'}`).
- [ ] **Step 2:** Run `PolicyScanTests`; expect failures on the missing function.
- [ ] **Step 3: Implement** `policy_scan` beside `fleet_scan`, sharing `labels_for`'s matrix walking and `routed_runner`, without changing either's behaviour when no policy is given (add a keyword-only `policy: Policy | None = None` to each if they need one, defaulting to today's path).
- [ ] **Step 4:** Run the whole file; expect pass.
- [ ] **Step 5:** Commit `feat(actionlint): judge runs-on from the fleet runner policy`.

### Task 3: Listed jobs, the wiring and the fallback

**Files:**
- Modify: `scripts/runner-policy.py` (`main`), `.github/workflows/actionlint.yml` (the `Validate runner routing` step's `env`)
- Test: `scripts/tests/runner-policy.test.py` (new class `PolicyJobsAndMainTests`); `.github/scripts/test_reusable_workflows.py` or `check_actions.py`, whichever already walks `runs-on`, for the no-reader rule

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces: `missing_listed_jobs(policy: Policy, repository: str, seen: set[str]) -> list[str]`; `main()` reads `CI_RUNNER_POLICY` from the environment only in `fleet` mode and only when `GITHUB_REPOSITORY` starts with `wacwini/`.

- [ ] **Step 1: Failing tests.**
  - `test_a_listed_job_names_exactly_its_variable` (`marbles` `ci.yml/visual: CI_RUNNER_PINNED`: `${{ vars.CI_RUNNER_PINNED }}` passes, `${{ vars.CI_RUNNER_STANDARD }}` fails naming `ci.yml/visual` and `CI_RUNNER_PINNED`).
  - `test_a_listed_label_is_the_whole_runs_on` (`runs-on: rpo-mac-mini` passes in `wacwini/wac.lab.remote`; `runs-on: [rpo-mac-mini, x]` and the same label on an unlisted job fail).
  - `test_a_listed_job_that_does_not_exist_fails` (`missing_listed_jobs` returns `['ci.yml/visual']` when `seen` lacks it, `[]` for a repository with no entry).
  - `test_main_with_no_policy_is_v1_40_0` (a temp directory of workflows legal today and one illegal today, run through `main()` with the variable unset and set to `''`: stdout and exit code equal those with the variable absent from the environment, and equal the strings v1.40.0 prints; copy them from a run of v1.40.0's script once).
  - `test_main_with_a_malformed_policy_fails_once` (`CI_RUNNER_POLICY='{'`: exit 1, exactly one line starting `::error::runner policy: CI_RUNNER_POLICY `, no per-file findings).
  - `test_main_reads_no_policy_outside_wacwini_or_in_legacy` (a malformed value with `GITHUB_REPOSITORY=willfell/x`, and with `--policy legacy`: same output as unset).
  - `test_no_runs_on_reads_the_policy` (every `runs-on` under `.github/workflows/` and every action; none contains `CI_RUNNER_POLICY`; `actionlint.yml`'s routing step's `env` has `CI_RUNNER_POLICY: ${{ vars.CI_RUNNER_POLICY }}`).
- [ ] **Step 2:** Run them; expect failures.
- [ ] **Step 3: Implement.** In `main`, load once before the file loop; a `ValueError` prints one `::error::runner policy: <message>` and returns 1. With a policy, collect seen keys across files and report each missing listed job as `::error::runner policy: <repo> lists <key>, which no workflow defines`. The accepted line stays `runner policy: fleet accepted N workflows`, with ` from CI_RUNNER_POLICY` appended only when a policy was used. Add the one `env` entry to `actionlint.yml`.
- [ ] **Step 4:** Run the whole file and `uv run --with pyyaml python .github/scripts/check_actions.py`, `test_reusable_workflows.py`, `test_workflow_identity.py`, `actionlint`.
- [ ] **Step 5:** Commit `feat(actionlint): CI_RUNNER_POLICY drives the fleet policy and falls back while unset`.

### Task 4: Documents and the PR

**Files:**
- Modify: `docs/reference/actionlint.md`, `AGENTS.md` (invariant 4 and a new invariant), `CHANGELOG.md`
- Create: `docs/superpowers/plans/2026-12-03-one-fleet-file-step-4.md` (this plan)

- [ ] **Step 1:** `docs/reference/actionlint.md`: a section "The policy from `CI_RUNNER_POLICY`" with the variable's shape, the four rules, the fallback, and that wac.lab.iac writes it from wac.lab's `fleet.json` (step 5), so a route edit reaches lint with no release here. The existing fallback text stays as the description of the unset case, with the MacBook's `laptop-small` replaced by the second mini's `mini2-small` (retired 2026-12-02).
- [ ] **Step 2:** AGENTS.md invariant 4: add that with `CI_RUNNER_POLICY` set the accepted variables, cluster variables, scoped variables and listed jobs come from it. New invariant: a release never changes which variable a helper job here names unless that job's need changed.
- [ ] **Step 3:** CHANGELOG row: `v1.41.0`, `actionlint`, "the fleet runner policy reads `CI_RUNNER_POLICY` when the caller's organization sets it; unset, it is v1.40.0's. Set, a non-cluster variable (LARGE included) is refused on a job that references the cluster and in `with.runner`, a literal label passes only when listed under `jobs`, and `allowed_host_labels` admits nothing inside `wacwini`."
- [ ] **Step 4:** Every command in AGENTS.md's Commands that this touches; `uv run --with pyyaml python .github/scripts/test_docs.py`; `uv run scripts/agents-md.py check`.
- [ ] **Step 5:** Commit `docs(actionlint): CI_RUNNER_POLICY, the four rules and the fallback`. Grep branch commits and the body for the skip-ci marker. Open the PR; send the link to runners-orch; merge only on their yes and green checks. Tag v1.41.0 only when the owner asks.

## What this does not decide

- When `CI_RUNNER_POLICY` is first set: step 5, wac.lab.iac, after this tag exists.
- Which repositories' LARGE jobs move to STANDARD: step 6, per repository, as each bumps to v1.41.0. A repository that bumps for another reason after step 5 meets the new rules at that bump.

## Amendments after runners-orch's review (2026-12-03)

runners-orch accepted the three calls (a non-cluster variable is never handed to a called workflow; `allowed_host_labels` admits nothing inside `wacwini` once the variable is set; the four-key shape) and added:

- The loader refuses a repeated JSON key (`object_pairs_hook`), a `variables` list without `CI_RUNNER_PORTABLE` or `CI_RUNNER_SMALL`, a `cluster` list without `CI_RUNNER_SMALL`, a `scoped` key not declared, and an empty `scoped` list.
- The PR body lists every `with.runner` or `with.build_runner` naming `CI_RUNNER_LARGE` across `wacwini` (step 6's checklist) and every literal-label job (step 5's gate).

Found while building: three literal-label jobs in sauce run on `[self-hosted, macOS, ARM64]`, one (`ci.yml/preflight`) on a matrix over that list and `sauce`, and one (`ci.yml/lint`) hands `sauce` to a called workflow. So `{"label": ...}` takes a label or a list of whole `runs-on` values, each a label or a list of labels, and covers a called workflow's `with.runner`. `Label` is a frozen dataclass of those alternatives, not a `str`.
