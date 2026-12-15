"""Validate fleet routing, retaining the pre-v1.18 legacy scanner unchanged."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys

import yaml

HOSTED = re.compile(r"^(ubuntu|macos|windows)-", re.I)
HOSTED_ARM = 'ubuntu-24.04-arm'
SIZE = re.compile(r'^vars\.CI_RUNNER_(?:SMALL|STANDARD|LARGE)$')


class Size(str):
    pass


class Pinned(str):
    pass


PORTABLE_SIZE = 'vars.CI_RUNNER_PORTABLE'
# A portable job may run on the second mini's mini2-small, which cannot reach
# the mini's cluster network; the fallback keeps it on ci-small when the
# variable is unset.
PORTABLE = re.compile(r'^(?:inputs\.runner\s*\|\|\s*)?vars\.CI_RUNNER_PORTABLE\s*\|\|\s*vars\.CI_RUNNER_SMALL$')
CLUSTER = re.compile(r'svc\.cluster\.local|localhost:30500|ci-deploy|registry\.network', re.I)
# A repository-level variable naming one mini pool by its own name, with no
# organization value: unset, runs-on resolves empty and the job fails rather
# than landing elsewhere. So it takes no fallback and stands alone as a job's
# whole runs-on, never handed to a called workflow or mixed with other labels.
# The pools it names are on the mini, so its jobs may reference the cluster.
EXPRESSION = re.compile(r'\$\{\{\s*(.*?)\s*\}\}')
PINNED = re.compile(r'^vars\.CI_RUNNER_PINNED$')
PINNED_ALONE = 'vars.CI_RUNNER_PINNED stands alone as a job\'s whole runs-on: ${{ vars.CI_RUNNER_PINNED }}, with no fallback'
INPUT_OR_SIZE = re.compile(r'^(?:inputs\.build_runner\s*\|\|\s*)?inputs\.runner\s*\|\|\s*(vars\.CI_RUNNER_(?:SMALL|STANDARD|LARGE))$')


def legacy_scan(path):
    lines = path.read_text().splitlines()
    matrix = {}
    for line in lines:
        hit = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_-]*):\s*\[(.+)\]\s*$", line)
        if hit:
            matrix.setdefault(hit[1], []).extend(v.strip().strip("'\"") for v in hit[2].split(',') if v.strip())
    found = []
    for i, line in enumerate(lines):
        for hit in re.finditer(r"runs-on:\s*(.*)$", line):
            value = hit[1].split('#')[0].strip()
            labels = []
            if not value:
                # block sequence on the following lines
                for nxt in lines[i + 1:]:
                    if not nxt.strip().startswith('-'):
                        break
                    labels.append(nxt.strip()[1:].strip().strip("'\""))
            elif value.startswith('['):
                # inline sequence; ignore anything after the closing bracket,
                # which is flow-mapping punctuation rather than a label
                end = value.find(']')
                labels = [v.strip().strip("'\"") for v in value[1:end if end != -1 else len(value)].split(',') if v.strip()]
            else:
                if not value.startswith('$'):
                    # a plain scalar picks up flow-mapping punctuation when the
                    # job is written inline, e.g. `jobs: {a: {runs-on: x}}`
                    value = value.rstrip('}').rstrip(',').strip()
                expr = re.search(r"\$\{\{(.+?)\}\}", value)
                if expr:
                    # Only matrix references resolve to labels we can see here.
                    # inputs/vars/secrets are supplied by the caller at run time
                    # and carry no literal, which is what lets a break-glass
                    # `inputs.runner || 'pool'` pass.
                    for ref in re.findall(r'matrix\.([A-Za-z0-9_-]+)', expr[1]):
                        labels.extend(matrix.get(ref, []))
                else:
                    labels = [value.strip("'\"")]
            found.extend((i + 1, label) for label in labels if HOSTED.match(label))
    return found


def labels_for(value, matrix, reusable=False):
    """Every label or size a runner value can resolve to; sizes are returned as `vars.*`."""
    if isinstance(value, list):
        if not value:
            raise ValueError('runner must resolve to a nonempty label')
        return [label for item in value for label in labels_for(item, matrix, reusable)]
    if isinstance(value, dict):
        if not value.get('labels'):
            raise ValueError('runner must resolve to a nonempty label')
        return labels_for(value['labels'], matrix, reusable)
    if not isinstance(value, str) or not value:
        raise ValueError('runner must resolve to a nonempty label')
    if '${{' not in value:
        return [value]
    expr = EXPRESSION.fullmatch(value)
    if not expr:
        raise ValueError('unsupported runner interpolation')
    body = expr[1]
    if SIZE.fullmatch(body):
        return [Size(body)]
    if PINNED.fullmatch(body):
        return [Pinned(body)]
    if 'CI_RUNNER_PINNED' in body:
        raise ValueError(PINNED_ALONE)
    if PORTABLE.fullmatch(body):
        return [Size(PORTABLE_SIZE)]
    if 'CI_RUNNER_PORTABLE' in body:
        raise ValueError('vars.CI_RUNNER_PORTABLE needs its fallback: vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL')
    size = INPUT_OR_SIZE.fullmatch(body)
    if size:
        return [Size(size[1])]
    ref = re.fullmatch(r'matrix\.([A-Za-z0-9_-]+)', body)
    if ref:
        values = matrix.get(ref[1], [])
        values += [row[ref[1]] for row in matrix.get('include', []) if ref[1] in row]
        if not values:
            raise ValueError('runner matrix must have visible values')
        return labels_for(values, {}, reusable)
    if body == 'inputs.runner' and reusable:
        return []
    raise ValueError('unsupported dynamic runner expression: name a size, vars.CI_RUNNER_SMALL, vars.CI_RUNNER_STANDARD, vars.CI_RUNNER_LARGE or vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL, or as a job\'s whole runs-on vars.CI_RUNNER_PINNED')


KEY = r'[A-Za-z_][A-Za-z0-9_-]*'
ROUTED = re.compile(
    r'\$\{\{\s*(?i:fromjson)\(\s*needs\.(' + KEY + r')\.outputs\.runners\s*\)'
    r"(?:\.(" + KEY + r")|\[\s*'(" + KEY + r")'\s*\])\s*\}\}"
)
ROUTER_ACTION = re.compile(r'^willfell/wac\.lab\.actions/lab-route@[A-Za-z0-9._/-]+$')
LOADER_ENV = re.compile(r'^(PATH|BASH_ENV|ENV|LD_.*|PYTHON.*)$', re.I)


def routed_runner(value, name, job, jobs, repository, reusable, workflow_env=None, policy=None):
    """Check `fromJSON(needs.<J>.outputs.runners).<key>`; None when value is not that form.

    The labels come from a lab-route step whose `lab` and `overflow` are sizes,
    so the job still runs on a size; anything else wired the same way is not
    admitted. The router job must be that one step with nothing around it: an
    earlier step, a container or an environment can change which python3 or
    which files the action runs, and with them the labels it prints.
    """
    hit = ROUTED.fullmatch(value) if isinstance(value, str) else None
    if not hit:
        return None
    router_name, key = hit[1], hit[2] or hit[3]
    needs = job.get('needs') or []
    if router_name not in ([needs] if isinstance(needs, str) else needs):
        return f'router job {router_name!r} must be in needs'
    router = jobs.get(router_name)
    if router_name == name or not isinstance(router, dict):
        return f'router job {router_name!r} is not a job in this workflow'
    output = re.fullmatch(r'\$\{\{\s*steps\.(' + KEY + r')\.outputs\.runners\s*\}\}', str((router.get('outputs') or {}).get('runners', '')))
    step = next((s for s in router.get('steps') or [] if isinstance(s, dict) and output and s.get('id') == output[1]), None)
    uses = (step or {}).get('uses', '')
    if not (ROUTER_ACTION.match(uses) or (uses == './lab-route' and repository == 'willfell/wac.lab.actions')):
        return f'router job {router_name!r} must export outputs.runners from a willfell/wac.lab.actions/lab-route step'
    if len(router.get('steps') or []) != 1:
        return f'router job {router_name!r} must hold only the lab-route step'
    if any(field in router for field in ('container', 'services', 'env')) or 'env' in step:
        return f'router job {router_name!r} must not set container, services or env'
    loader = sorted(key for key in (workflow_env or {}) if LOADER_ENV.match(str(key)))
    if loader:
        return f'workflow env {loader[0]} would change how lab-route runs'
    inputs = step.get('with') or {}
    for field in ('lab', 'overflow'):
        if policy is not None:
            try:
                labels = policy_labels(inputs.get(field), {}, reusable, policy)
            except ValueError:
                labels = []
            if len(labels) != 1 or not isinstance(labels[0], Variable) or labels[0] in policy.scoped:
                return f'lab-route with.{field} must name a declared variable with an organization value'
            continue
        try:
            labels = labels_for(inputs.get(field), {}, reusable)
        except ValueError:
            labels = []
        if not labels or not all(isinstance(label, Size) for label in labels):
            return f'lab-route with.{field} must name a size variable'
    if key not in str(inputs.get('jobs', '')).split():
        return f'router key {key!r} is not in the lab-route jobs input'
    return ''


def routed_variables(value, jobs, reusable, policy):
    """The variables a lab-route output can resolve to: its step's `lab` and `overflow`."""
    hit = ROUTED.fullmatch(value) if isinstance(value, str) else None
    router = jobs.get(hit[1]) if hit else None
    if not isinstance(router, dict):
        return set()
    output = re.fullmatch(r'\$\{\{\s*steps\.(' + KEY + r')\.outputs\.runners\s*\}\}', str((router.get('outputs') or {}).get('runners', '')))
    step = next((s for s in router.get('steps') or [] if isinstance(s, dict) and output and s.get('id') == output[1]), None) or {}
    found = set()
    for field in ('lab', 'overflow'):
        try:
            found |= {label for label in policy_labels((step.get('with') or {}).get(field), {}, reusable, policy) if isinstance(label, Variable)}
        except ValueError:
            continue
    return found


def fleet_scan(path, repository, transitional=(), hosts=()):
    if 'ubuntu-latest' in hosts and repository != 'willfell/wac.lab.actions':
        raise ValueError('ubuntu-latest exception belongs only to willfell/wac.lab.actions')
    invalid_hosts = [label for label in hosts if HOSTED.match(label) and label != 'ubuntu-latest']
    if invalid_hosts:
        raise ValueError('host exceptions cannot admit other GitHub-hosted labels')
    organization = repository.split('/')[0] == 'wacwini'
    allowed = set(hosts) | ({HOSTED_ARM} | set(transitional) if not organization else set())
    doc = yaml.safe_load(path.read_text()) or {}
    triggers = doc.get('on', doc.get(True, {})) or {}
    reusable = isinstance(triggers, dict) and 'workflow_call' in triggers
    findings = []
    jobs = doc.get('jobs') or {}
    for name, job in jobs.items():
        matrix = (job.get('strategy') or {}).get('matrix') or {}
        if not isinstance(matrix, dict):
            matrix = {}
        values = []
        if 'runs-on' in job:
            routed = routed_runner(job['runs-on'], name, job, jobs, repository, reusable, doc.get('env') if isinstance(doc.get('env'), dict) else {})
            if routed:
                findings.append((name, 'runs-on', routed))
            elif routed is None:
                values.append(('runs-on', job['runs-on']))
        for field in ('runner', 'build_runner'):
            if 'uses' in job and field in (job.get('with') or {}):
                values.append((f'with.{field}', job['with'][field]))
        for key, value in values:
            try:
                labels = labels_for(value, matrix, reusable)
            except ValueError as exc:
                findings.append((name, key, str(exc)))
                continue
            if any(isinstance(label, Pinned) for label in labels):
                if key != 'runs-on':
                    findings.append((name, key, 'a called workflow\'s jobs are not visible here, so it cannot be handed vars.CI_RUNNER_PINNED'))
                    continue
                whole = EXPRESSION.fullmatch(value) if isinstance(value, str) else None
                if not (whole and PINNED.fullmatch(whole[1])):
                    findings.append((name, key, PINNED_ALONE))
                    continue
            if PORTABLE_SIZE in labels:
                if key != 'runs-on':
                    findings.append((name, key, 'a called workflow\'s jobs are not visible here, so it cannot be handed vars.CI_RUNNER_PORTABLE'))
                elif CLUSTER.search(yaml.safe_dump(job)):
                    findings.append((name, key, 'vars.CI_RUNNER_PORTABLE jobs may run off the cluster network; this job references the cluster (svc.cluster.local, localhost:30500, ci-deploy or registry.network)'))
            for label in labels:
                if isinstance(label, (Size, Pinned)) or label in allowed:
                    continue
                if organization:
                    findings.append((name, key, f'literal runner label {label!r}; organization jobs name a size variable'))
                else:
                    findings.append((name, key, f'runner label {label!r} is not admitted'))
    return findings


POLICY_VARIABLE = 'CI_RUNNER_POLICY'
POLICY_KEYS = ('variables', 'cluster', 'scoped', 'jobs')
OPTIONAL_POLICY_KEYS = ('docker',)
VARIABLE_NAME = re.compile(r'^CI_RUNNER_[A-Z0-9_]+$')
REPOSITORY_NAME = re.compile(r'^[A-Za-z0-9._-]+$')
JOB_KEY = re.compile(r'^[A-Za-z0-9._-]+\.ya?ml/[A-Za-z_][A-Za-z0-9_-]*$')
REQUIRED_VARIABLES = ('CI_RUNNER_PORTABLE', 'CI_RUNNER_SMALL')


@dataclass(frozen=True)
class Label:
    """A listed job's literal runs-on: each alternative is one whole runs-on value, a
    label or a list of labels, and the job (or each row of its matrix) names exactly one."""

    alternatives: tuple


@dataclass(frozen=True)
class Policy:
    variables: frozenset
    cluster: frozenset
    scoped: dict
    jobs: dict
    docker: frozenset | None = None


def _refuse(message):
    raise ValueError(f'{POLICY_VARIABLE} {message}')


def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            _refuse(f'repeats the key {key!r}')
        seen[key] = value
    return seen


def _names(value, where):
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        _refuse(f'{where} must be a list of names')
    if len(set(value)) != len(value):
        _refuse(f'{where} repeats a name')
    return frozenset(value)


def _label(value, where):
    if set(value) != {'label'}:
        _refuse(f'{where} must be a variable name or {{"label": ...}} alone')
    entry = value['label']
    alternatives = [entry] if isinstance(entry, str) else entry
    if not isinstance(alternatives, list) or not alternatives:
        _refuse(f'{where} label must be a label or a nonempty list of runs-on values')
    built = []
    for alternative in alternatives:
        if isinstance(alternative, str) and alternative:
            built.append(alternative)
        elif isinstance(alternative, list) and alternative and all(isinstance(item, str) and item for item in alternative):
            built.append(tuple(alternative))
        else:
            _refuse(f'{where} label has an empty or non-text runs-on value')
    return Label(tuple(built))


def load_policy(text):
    """The fleet policy in ``text``, the value of vars.CI_RUNNER_POLICY; None when unset or empty.

    Anything malformed is refused whole, so a bad value never applies in part.
    """
    if text is None or not text.strip():
        return None
    try:
        value = json.loads(text, object_pairs_hook=_no_duplicates)
    except json.JSONDecodeError as exc:
        _refuse(f'is not JSON: {exc}')
    if not isinstance(value, dict) or not set(POLICY_KEYS) <= set(value) <= {*POLICY_KEYS, *OPTIONAL_POLICY_KEYS}:
        _refuse(f'must be an object with the keys {", ".join(POLICY_KEYS)} and optionally {", ".join(OPTIONAL_POLICY_KEYS)}')
    variables = _names(value['variables'], 'variables')
    bad = sorted(name for name in variables if not VARIABLE_NAME.match(name))
    if bad:
        _refuse(f'declares {bad[0]!r}, which is not CI_RUNNER_<NAME>')
    for name in REQUIRED_VARIABLES:
        if name not in variables:
            _refuse(f'must declare {name}: the portable fallback form names it in every repository')
    cluster = _names(value['cluster'], 'cluster')
    if not cluster <= variables:
        _refuse(f'cluster names {sorted(cluster - variables)[0]!r}, which variables does not declare')
    if 'CI_RUNNER_SMALL' not in cluster:
        _refuse('cluster must name CI_RUNNER_SMALL')
    if not isinstance(value['scoped'], dict):
        _refuse('scoped must map a variable to its repositories')
    scoped = {}
    for name, repositories in value['scoped'].items():
        if name not in variables:
            _refuse(f'scoped names {name!r}, which variables does not declare')
        names = _names(repositories, f'scoped {name}')
        if not names or not all(REPOSITORY_NAME.match(repo) for repo in names):
            _refuse(f'scoped {name} must list at least one repository name')
        scoped[name] = names
    if not isinstance(value['jobs'], dict):
        _refuse('jobs must map a repository to its listed jobs')
    jobs = {}
    for repository, listed in value['jobs'].items():
        if not REPOSITORY_NAME.match(repository) or not isinstance(listed, dict):
            _refuse(f'jobs {repository!r} must be a repository name mapping workflow/job keys')
        entries = {}
        for key, entry in listed.items():
            where = f'jobs {repository} {key}'
            if not JOB_KEY.match(key):
                _refuse(f'{where} must be <workflow file>/<job id>')
            if isinstance(entry, str):
                if entry not in variables:
                    _refuse(f'{where} names {entry!r}, which variables does not declare')
                entries[key] = entry
            elif isinstance(entry, dict):
                entries[key] = _label(entry, where)
            else:
                _refuse(f'{where} must be a variable name or {{"label": ...}}')
        jobs[repository] = entries
    docker = None
    if 'docker' in value:
        docker = _names(value['docker'], 'docker')
        if not docker <= variables:
            _refuse(f'docker names {sorted(docker - variables)[0]!r}, which variables does not declare')
    return Policy(variables, cluster, scoped, jobs, docker)


DECLARED = re.compile(r'^(?:(?:inputs\.build_runner\s*\|\|\s*)?inputs\.runner\s*\|\|\s*)?vars\.(CI_RUNNER_[A-Z0-9_]+)$')
ALONE = re.compile(r'^vars\.(CI_RUNNER_[A-Z0-9_]+)$')
ANY_VARIABLE = re.compile(r'vars\.(CI_RUNNER_[A-Z0-9_]+)')


class Variable(str):
    pass


def policy_labels(value, matrix, reusable, policy):
    """Every variable or literal label a runner value can resolve to under ``policy``."""
    if isinstance(value, list):
        if not value:
            raise ValueError('runner must resolve to a nonempty label')
        return [label for item in value for label in policy_labels(item, matrix, reusable, policy)]
    if isinstance(value, dict):
        if not value.get('labels'):
            raise ValueError('runner must resolve to a nonempty label')
        return policy_labels(value['labels'], matrix, reusable, policy)
    if not isinstance(value, str) or not value:
        raise ValueError('runner must resolve to a nonempty label')
    if '${{' not in value:
        return [value]
    expr = EXPRESSION.fullmatch(value)
    if not expr:
        raise ValueError('unsupported runner interpolation')
    body = expr[1]
    if PORTABLE.fullmatch(body):
        return [Variable('CI_RUNNER_PORTABLE')]
    declared = DECLARED.fullmatch(body)
    if declared:
        name = declared[1]
        if name not in policy.variables:
            raise ValueError(f'vars.{name} is not a variable the fleet file declares ({", ".join(sorted(policy.variables))})')
        if name in policy.scoped and not ALONE.fullmatch(body):
            raise ValueError(f'vars.{name} has no organization value, so it stands alone as a job\'s whole runs-on, with no fallback')
        return [Variable(name)]
    for name in ANY_VARIABLE.findall(body):
        if name in policy.scoped:
            raise ValueError(f'vars.{name} has no organization value, so it stands alone as a job\'s whole runs-on, with no fallback')
    ref = re.fullmatch(r'matrix\.([A-Za-z0-9_-]+)', body)
    if ref:
        values = list(matrix.get(ref[1], []))
        values += [row[ref[1]] for row in matrix.get('include', []) if ref[1] in row]
        if not values:
            raise ValueError('runner matrix must have visible values')
        return policy_labels(values, {}, reusable, policy)
    if body == 'inputs.runner' and reusable:
        return []
    raise ValueError('unsupported dynamic runner expression: name a declared variable, with an optional inputs.runner || or inputs.build_runner || inputs.runner || before it, or vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_SMALL')


def _runs_on_values(value, matrix):
    """The whole runs-on values a job can take: its own, or each its matrix gives it."""
    if isinstance(value, str):
        expr = EXPRESSION.fullmatch(value)
        ref = re.fullmatch(r'matrix\.([A-Za-z0-9_-]+)', expr[1]) if expr else None
        if ref:
            values = list(matrix.get(ref[1], []))
            values += [row[ref[1]] for row in matrix.get('include', []) if ref[1] in row]
            return values
    return [value]


def _is_alternative(value, label):
    for alternative in label.alternatives:
        if isinstance(alternative, str) and value == alternative:
            return True
        if isinstance(alternative, tuple) and isinstance(value, list) and tuple(value) == alternative:
            return True
    return False


RELEASE_CALL = re.compile(r'^(?:(?:willfell|wacwini)/wac\.lab\.actions/)?(?:\./)?\.github/workflows/(wac-(?:cd|ci)\.yml)(?:@.*)?$')
RELEASE_FIELDS = ('runner', 'build_runner')


def release_findings(job, repository, reusable, policy):
    """The runner values a call to wac-cd.yml or wac-ci.yml passes that are not a cluster variable, as (field, message)."""
    uses = job.get('uses')
    hit = RELEASE_CALL.match(uses) if isinstance(uses, str) else None
    if not hit or (uses.startswith('./') and repository.split('/', 1)[-1] != 'wac.lab.actions'):
        return []
    found = []
    for field in RELEASE_FIELDS:
        if field not in (job.get('with') or {}):
            continue
        try:
            labels = policy_labels(job['with'][field], {}, reusable, policy)
        except ValueError:
            labels = None
        if not labels or not all(isinstance(label, Variable) and label in policy.cluster for label in labels):
            found.append((f'with.{field}', f'a called workflow, {hit[1]}, reaches the cluster, so {field} must be a cluster variable: one of {", ".join(sorted(policy.cluster))}'))
    return found


def docker_message(container, variables, policy):
    undocked = sorted(set(variables) - policy.docker)[0]
    return f'a job with {container}: needs Docker, and vars.{undocked} is not a docker variable; name one of {", ".join(sorted(policy.docker)) or "none, since the fleet file lists no docker variable"}'


def policy_scan(path, repository, policy):
    """Judge one workflow under ``policy``; the findings and the ``<file>/<job>`` keys seen."""
    repo = repository.split('/', 1)[-1]
    listed = policy.jobs.get(repo, {})
    doc = yaml.safe_load(path.read_text()) or {}
    triggers = doc.get('on', doc.get(True, {})) or {}
    reusable = isinstance(triggers, dict) and 'workflow_call' in triggers
    findings = []
    seen = set()
    jobs = doc.get('jobs') or {}
    workflow_env = doc.get('env') if isinstance(doc.get('env'), dict) else {}
    for name, job in jobs.items():
        key = f'{path.name}/{name}'
        seen.add(key)
        matrix = (job.get('strategy') or {}).get('matrix') or {}
        if not isinstance(matrix, dict):
            matrix = {}
        stated = listed.get(key)
        release = release_findings(job, repository, reusable, policy)
        findings.extend((name, field, message) for field, message in release)
        refused = {field for field, _ in release}
        if isinstance(stated, Label):
            if 'runs-on' in job:
                given = [('runs-on', job['runs-on'])]
            else:
                given = [(f'with.{field}', (job.get('with') or {})[field]) for field in ('runner', 'build_runner') if 'uses' in job and field in (job.get('with') or {})]
            if not given:
                findings.append((name, 'runs-on', f'{repo} lists {key} to run on {list(stated.alternatives)!r}, but the job names no runner'))
            for field, value in given:
                if not all(_is_alternative(each, stated) for each in _runs_on_values(value, matrix)):
                    findings.append((name, field, f'{repo} lists {key} to run on {list(stated.alternatives)!r}; its {field} must be exactly one of those'))
            continue
        values = []
        if 'runs-on' in job:
            routed = routed_runner(job['runs-on'], name, job, jobs, repository, reusable, workflow_env, policy=policy)
            if routed:
                findings.append((name, 'runs-on', routed))
            elif routed == '' and policy.docker is not None:
                container = next((kind for kind in ('services', 'container') if kind in job), None)
                undocked = routed_variables(job['runs-on'], jobs, reusable, policy) - policy.docker
                if container and undocked:
                    findings.append((name, 'runs-on', docker_message(container, undocked, policy)))
            elif routed is None:
                values.append(('runs-on', job['runs-on']))
        for field in ('runner', 'build_runner'):
            if 'uses' in job and field in (job.get('with') or {}):
                values.append((f'with.{field}', job['with'][field]))
        named = set()
        for field, value in values:
            if field in refused:
                continue
            try:
                labels = policy_labels(value, matrix, reusable, policy)
            except ValueError as exc:
                findings.append((name, field, str(exc)))
                continue
            variables = {label for label in labels if isinstance(label, Variable)}
            named |= variables
            container = next((kind for kind in ('services', 'container') if kind in job), None)
            if policy.docker is not None and container and field == 'runs-on' and variables - policy.docker:
                findings.append((name, field, docker_message(container, variables, policy)))
            for label in labels:
                if not isinstance(label, Variable):
                    findings.append((name, field, f'literal runner label {label!r}; name a declared variable, or list {key} under jobs in the fleet file'))
            for variable in sorted(variables & set(policy.scoped)):
                if field != 'runs-on':
                    findings.append((name, field, f'a called workflow\'s jobs are not visible here, so it cannot be handed vars.{variable}'))
                elif repo not in policy.scoped[variable]:
                    findings.append((name, field, f'vars.{variable} is read only by {", ".join(sorted(policy.scoped[variable]))}'))
                else:
                    whole = EXPRESSION.fullmatch(value) if isinstance(value, str) else None
                    if not (whole and ALONE.fullmatch(whole[1])):
                        findings.append((name, field, f'vars.{variable} has no organization value, so it stands alone as a job\'s whole runs-on: ${{{{ vars.{variable} }}}}'))
            outside = sorted(variables - policy.cluster)
            if outside and field != 'runs-on':
                findings.append((name, field, f'a called workflow\'s jobs are not visible here, so it cannot be handed vars.{outside[0]}, which may run off the cluster network'))
            elif outside and CLUSTER.search(yaml.safe_dump(job)):
                findings.append((name, field, f'vars.{outside[0]} may run off the cluster network; this job references the cluster (svc.cluster.local, localhost:30500, ci-deploy or registry.network), so it names one of {", ".join(sorted(policy.cluster))}'))
        if isinstance(stated, str) and named != {stated}:
            findings.append((name, 'runs-on', f'{repo} lists {key} on vars.{stated}; it names {", ".join(sorted(named)) or "no variable"}'))
    return findings, seen


def missing_listed_jobs(policy, repository, seen):
    """The jobs ``policy`` lists for ``repository`` that no scanned workflow defines."""
    return sorted(set(policy.jobs.get(repository.split('/', 1)[-1], {})) - set(seen))


def split_labels(value):
    return tuple(part for part in re.split(r'[\s,]+', value) if part)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--policy', choices=['legacy', 'fleet'], default='legacy')
    parser.add_argument('--runner', default='ubuntu-latest')
    parser.add_argument('--transitional-labels', default='')
    parser.add_argument('--allowed-host-labels', default='')
    parser.add_argument('--directory', type=Path, default=Path('.github/workflows'))
    args = parser.parse_args()
    if args.policy == 'legacy' and (not args.runner or args.runner == 'ubuntu-latest'):
        print('runner policy: legacy scan is unarmed')
        return 0
    repository = os.environ.get('GITHUB_REPOSITORY', '')
    data = None
    if args.policy == 'fleet' and repository.startswith('wacwini/'):
        try:
            data = load_policy(os.environ.get(POLICY_VARIABLE))
        except ValueError as exc:
            print(f'::error::runner policy: {exc}')
            return 1
    paths = sorted([*args.directory.glob('*.yml'), *args.directory.glob('*.yaml')])
    failed = False
    seen = set()
    for path in paths:
        try:
            if args.policy == 'legacy':
                findings = legacy_scan(path)
            elif data is not None:
                findings, keys = policy_scan(path, repository, data)
                seen |= keys
            else:
                findings = fleet_scan(path, repository, split_labels(args.transitional_labels), split_labels(args.allowed_host_labels))
        except (ValueError, yaml.YAMLError) as exc:
            print(f'::error file={path}::runner policy: {exc}')
            failed = True
            continue
        for finding in findings:
            print(f'::error file={path}::runner policy: {finding}')
            failed = True
    if not paths:
        print('::error::runner policy found no workflows')
        failed = True
    if data is not None and paths:
        for key in missing_listed_jobs(data, repository, seen):
            print(f'::error::runner policy: {repository.split("/", 1)[-1]} lists {key}, which no workflow defines')
            failed = True
    if not failed:
        source = f' from {POLICY_VARIABLE}' if data is not None else ''
        print(f'runner policy: {args.policy} accepted {len(paths)} workflows{source}')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
