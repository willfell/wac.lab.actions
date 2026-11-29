#!/usr/bin/env python3
"""Package the per-app deploy chart for wac-cd and read registry state back.

The deploy chart is the app's values nested under the vendored wac-app chart.
It is pushed to registry repo deploy/<app> at tag <version>, and the release
gateway reads it back from the Helm config blob (the Chart.yaml as JSON), so the
revision and image annotations written here are the contract. A chart rendered
from hemi's copy of the settings (or released while a copy says the files are
the truth) also names that copy: `wacwini.com/revision`, the copy's revision as
a decimal string, and `wacwini.com/fleet-commit`, the wac.fleet commit the copy
was read at. The gateway holds such a chart to the copy it names.

Every CLI prints single-line key=value output for $GITHUB_OUTPUT, except
build-args, which prints the validated KEY=VALUE build args one per line, and
build-secrets, which prints one ::add-mask:: workflow command per value. Any
problem exits 1 with a one-line "wacd chart: ..." message.
"""

import argparse
import hashlib
import http.client
import importlib.util
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEPLOY_REPO = "deploy"
CHARTS_REPO = "charts"
PUSH_REGISTRY = "registry.network.svc.cluster.local:5000"
PULL_REGISTRY = "localhost:30500"
REVISION_ANNOTATION = "org.opencontainers.image.revision"
IMAGES_ANNOTATION = "wacwini.com/images"
CONTRACT_REVISION_ANNOTATION = "wacwini.com/revision"
FLEET_COMMIT_ANNOTATION = "wacwini.com/fleet-commit"
COPY_ANNOTATIONS = (CONTRACT_REVISION_ANNOTATION, FLEET_COMMIT_ANNOTATION)
HELM_CONFIG_TYPE = "application/vnd.cncf.helm.config.v1+json"
MANIFEST_ACCEPT = ", ".join(
    (
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
    )
)
MAX_BODY = 4 * 1024 * 1024
TIMEOUT = 30.0
OWNED_KEYS = ("app", "images", "global")
REPOSITORY_ID = re.compile(r"[1-9][0-9]{0,17}")

APP = re.compile(r"[a-z][a-z0-9-]{0,39}")
IMAGE_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?")
NUM = r"(0|[1-9][0-9]*)"
RELEASE_VERSION = re.compile(rf"{NUM}\.{NUM}\.{NUM}")
SHA40 = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
REGISTRY = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?")
REF = re.compile(
    re.escape(PULL_REGISTRY + "/") + r"(?P<name>[a-z0-9][a-z0-9._-]{0,63}):"
    r"(?P<tag>[A-Za-z0-9_][A-Za-z0-9._-]{0,127})@(?P<digest>sha256:[0-9a-f]{64})"
)
TOP_LEVEL_KEY = re.compile(
    r"""(?:"(?P<dq>[^"\\]*)"|'(?P<sq>[^']*)'|(?P<bare>[A-Za-z0-9_][A-Za-z0-9_. /-]*?))[ ]*:(\s|$)"""
)
TOP_LEVEL_ITEM = re.compile(r"-(\s|$)")
BUILD_ARG_KEY = re.compile(r"[A-Z_][A-Z0-9_]*")
BUILD_SECRET_KEY = re.compile(r"[A-Z][A-Z0-9_]*")
RESERVED_BUILD_SECRETS = {"NODE_AUTH_TOKEN": "wac-cd already mounts as node_auth_token from npm_token"}
DECIMAL = re.compile(r"[1-9][0-9]{0,9}", re.ASCII)
MAX_REVISION = 9999999999


class ChartError(Exception):
    """A packaging or registry problem; the message is one line."""


def check(value, pattern, what):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ChartError(f"{what} is invalid: {str(value)[:80]!r}")
    return value


def revision_annotation(revision):
    """The copy's revision (a JSON number) as the chart annotation's decimal string.

    This and revision_from_annotation are the only place the two spellings
    meet; the gateway reads the annotation back with int().
    """
    if type(revision) is not int or not 1 <= revision <= MAX_REVISION:
        raise ChartError(
            f"the copy's revision must be a whole number from 1 to {MAX_REVISION}, not {str(revision)[:20]!r}"
        )
    return str(revision)


def revision_from_annotation(text):
    """The inverse of revision_annotation; refuses any other spelling of the number."""
    if not isinstance(text, str) or not DECIMAL.fullmatch(text):
        raise ChartError(
            f"{CONTRACT_REVISION_ANNOTATION} must be a decimal from 1 to {MAX_REVISION}, the gateway's "
            f"width, not {str(text)[:20]!r}"
        )
    return int(text)


def copy_annotations(pairs):
    """The --annotation key=value pairs: exactly the copy's two annotations, or none."""
    annotations = {}
    for pair in pairs or ():
        key, sep, value = pair.partition("=")
        if not sep:
            raise ChartError(f"--annotation must be key=value, not {pair[:60]!r}")
        if key not in COPY_ANNOTATIONS:
            raise ChartError(f"--annotation {key[:60]!r} is not one of {', '.join(COPY_ANNOTATIONS)}")
        if key in annotations:
            raise ChartError(f"--annotation {key} is given twice")
        annotations[key] = value
    if annotations and set(annotations) != set(COPY_ANNOTATIONS):
        raise ChartError(f"{' and '.join(COPY_ANNOTATIONS)} are given together or not at all")
    if annotations:
        revision_annotation(revision_from_annotation(annotations[CONTRACT_REVISION_ANNOTATION]))
        check(annotations[FLEET_COMMIT_ANNOTATION], SHA40, FLEET_COMMIT_ANNOTATION)
    return annotations


def global_values(repository_id):
    """The values wac-cd sets for every chart in the release, beside wac-app: the
    repository id, a string, from the run's own identity and never from the app's
    values. A chart that declares secrets labels each delivery object with it."""
    return {"repositoryId": check(repository_id, REPOSITORY_ID, "repository id")}


def deploy_values(app_values, app, images, repository_id):
    """The values.yaml document: the app's values nested under the wac-app subchart,
    and the release's global values beside it."""
    shared = global_values(repository_id)
    if not isinstance(app_values, dict):
        raise ChartError("the values file must be a mapping")
    for key in OWNED_KEYS:
        if key in app_values:
            raise ChartError(f"the values file may not set {key!r}; wac-cd owns it")
    return {"global": shared, "wac-app": {**app_values, "app": app, "images": images}}


def image_refs(images):
    """Space-separated repository:tag@digest refs, sorted by image name."""
    refs = []
    for name in sorted(images):
        image = images[name]
        digest = image.get("digest")
        if not digest:
            raise ChartError(f"image {name!r} has no digest")
        refs.append(f"{image['repository']}:{image['tag']}@{digest}")
    return " ".join(refs)


def parse_image_refs(text):
    """Inverse of image_refs; every ref must be localhost:30500/<name>:<tag>@sha256:<hex>."""
    images = {}
    for ref in text.split():
        match = REF.fullmatch(ref)
        if not match:
            raise ChartError(f"image ref {ref[:100]!r} is not {PULL_REGISTRY}/<name>:<tag>@sha256:<hex>")
        name = match["name"]
        images[name] = {
            "repository": f"{PULL_REGISTRY}/{name}",
            "tag": match["tag"],
            "digest": match["digest"],
        }
    return images


def chart_metadata(app, version, chart_version, source_sha, images, extra=None):
    """Chart.yaml content; images is None only for the wac-ci render.

    extra holds the copy's annotations from copy_annotations, never any other key.
    """
    annotations = {REVISION_ANNOTATION: source_sha}
    if images is not None:
        annotations[IMAGES_ANNOTATION] = image_refs(images)
    annotations.update(extra or {})
    return {
        "apiVersion": "v2",
        "name": app,
        "version": version,
        "appVersion": version,
        "type": "application",
        "annotations": annotations,
        "dependencies": [
            {
                "name": "wac-app",
                "version": chart_version,
                "repository": f"oci://{PUSH_REGISTRY}/{CHARTS_REPO}",
            }
        ],
    }


def ci_images(profile):
    """The images map wac-ci renders with: no digests, tag ci."""
    return {
        image["name"]: {"repository": f"{PULL_REGISTRY}/{image['name']}", "tag": "ci"}
        for image in profile["images"]
    }


def nest_values_text(text, app, images, repository_id):
    """Nest a block-YAML values file under wac-app without a YAML parser.

    Every line moves two spaces right, then app and images are appended at the
    new top level. Inside a block mapping every line at column 0 is a plain or
    quoted key or a sequence item, so an allowlist over those lines is enough to
    refuse the owned keys however YAML spells them (merge keys, complex keys,
    tags, anchors and escapes all fall outside the allowlist).
    """
    shared = global_values(repository_id)
    lines = text.splitlines()
    significant = [
        i for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith("#")
    ]
    if significant and lines[significant[0]].rstrip() == "---":
        del lines[significant[0]]
        significant = [
            i for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith("#")
        ]
    if significant:
        first = lines[significant[0]]
        if first[0] in " \t":
            raise ChartError("the values file must be a mapping starting at column 0")
        if first.startswith("{"):
            raise ChartError("the values file must be block YAML or a JSON object")
        if TOP_LEVEL_ITEM.match(first) or first.startswith("["):
            raise ChartError("the values file must be a mapping")
    for line in lines:
        if not line.strip() or line[0] in " \t#":
            continue
        if TOP_LEVEL_ITEM.match(line):
            continue
        found = TOP_LEVEL_KEY.match(line)
        if not found:
            raise ChartError(
                f"unsupported top-level line in the values file: {line[:40]!r}; "
                "use plain or quoted keys, sequence items and one document"
            )
        key = next(group for group in found.group("dq", "sq", "bare") if group is not None)
        if key.strip() in OWNED_KEYS:
            raise ChartError(f"the values file may not set {key.strip()!r}; wac-cd owns it")
    nested = ["global:", f"  repositoryId: {json.dumps(shared['repositoryId'])}", "wac-app:"] + [f"  {line}" if line.strip() else "" for line in lines]
    nested.append(f"  app: {json.dumps(app)}")
    nested.append(f"  images: {json.dumps(images, sort_keys=True)}")
    return "\n".join(nested) + "\n"


def render_values(text, app, images, repository_id):
    try:
        parsed = json.loads(text)
    except ValueError:
        return nest_values_text(text, app, images, repository_id)
    return json.dumps(deploy_values(parsed, app, images, repository_id), indent=2) + "\n"


def write_chart(
    out, profile, values_path, version, source_sha, images, wac_app_tgz, ci=False,
    values_json=False, annotations=None, *, repository_id,
):
    """Write out/<app>/{Chart.yaml,values.yaml,charts/wac-app-<chart_version>.tgz}.

    values_json reads values_path as a JSON object only (hemi's runtime, which
    plan wrote), never falling back to the YAML reading a repository file gets.
    """
    app = check(profile["app"], APP, "app")
    chart_version = check(profile["chart_version"], VERSION, "chart_version")
    check(version, RELEASE_VERSION, "version")
    check(source_sha, SHA40, "source sha")
    wanted = {image["name"] for image in profile["images"]}
    if set(images) != wanted:
        raise ChartError(
            f"images {sorted(images)} do not match the profile images {sorted(wanted)}"
        )
    for name, image in images.items():
        if not isinstance(image, dict):
            raise ChartError(f"image {name!r} must be an object")
        if image.get("repository") != f"{PULL_REGISTRY}/{name}":
            raise ChartError(
                f"image {name!r} repository is {image.get('repository')!r}, not {PULL_REGISTRY}/{name}"
            )
    if not ci:
        for name, image in images.items():
            if image.get("tag") != version:
                raise ChartError(f"image {name!r} is tagged {image.get('tag')!r}, not {version}")
            check(image.get("digest"), DIGEST, f"image {name!r} digest")
    tgz = Path(wac_app_tgz)
    if not tgz.is_file():
        raise ChartError(f"wac-app package {tgz} does not exist")
    try:
        text = Path(values_path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as err:
        raise ChartError(f"cannot read the values file {values_path}: {err}") from err
    if values_json:
        try:
            parsed = json.loads(text)
        except ValueError as err:
            raise ChartError(f"the values file {values_path} is not JSON") from err
        if not isinstance(parsed, dict):
            raise ChartError(f"the values file {values_path} must be a JSON object")
        values = json.dumps(deploy_values(parsed, app, images, repository_id), indent=2) + "\n"
    else:
        values = render_values(text, app, images, repository_id)
    meta = chart_metadata(
        app, version, chart_version, source_sha, None if ci else images, copy_annotations(annotations)
    )
    chart_dir = Path(out) / app
    try:
        if chart_dir.exists():
            shutil.rmtree(chart_dir)
        (chart_dir / "charts").mkdir(parents=True)
        (chart_dir / "Chart.yaml").write_text(json.dumps(meta, indent=2) + "\n")
        (chart_dir / "values.yaml").write_text(values)
        shutil.copyfile(tgz, chart_dir / "charts" / f"wac-app-{chart_version}.tgz")
    except OSError as err:
        raise ChartError(f"cannot write the chart under {chart_dir}: {err.strerror}") from err
    return chart_dir


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(url, accept, timeout):
    """GET url; returns (200, body) or (404, b""). Any other outcome is a ChartError."""
    request = urllib.request.Request(url, headers={"Accept": accept})
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            status = response.status
            body = response.read(MAX_BODY + 1) if status == 200 else b""
    except urllib.error.HTTPError as err:
        err.close()
        status, body = err.code, b""
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as err:
        raise ChartError(f"cannot reach the registry at {url}: {getattr(err, 'reason', err)}") from err
    if status not in (200, 404):
        raise ChartError(f"the registry answered HTTP {status} for {url}")
    if len(body) > MAX_BODY:
        raise ChartError(f"the registry response for {url} exceeds {MAX_BODY} bytes")
    return status, body


def parse_json(body, what):
    try:
        parsed = json.loads(body)
    except ValueError as err:
        raise ChartError(f"{what} is not valid JSON") from err
    if not isinstance(parsed, dict):
        raise ChartError(f"{what} is not a JSON object")
    return parsed


def manifest_state(registry, repo, ref, timeout=TIMEOUT):
    """The parsed manifest, or None when the registry has no such reference."""
    found = manifest_with_digest(registry, repo, ref, timeout)
    return None if found is None else found[1]


def manifest_with_digest(registry, repo, ref, timeout=TIMEOUT):
    """(sha256 digest of the manifest bytes, parsed manifest), or None when absent."""
    check(registry, REGISTRY, "registry")
    url = f"http://{registry}/v2/{repo}/manifests/{ref}"
    status, body = http_get(url, MANIFEST_ACCEPT, timeout)
    if status == 404:
        return None
    if status != 200:
        raise ChartError(f"the registry answered HTTP {status} for {repo}:{ref}")
    return "sha256:" + hashlib.sha256(body).hexdigest(), parse_json(body, f"the manifest of {repo}:{ref}")


def blob(registry, repo, digest, timeout=TIMEOUT):
    check(digest, DIGEST, "blob digest")
    status, body = http_get(
        f"http://{registry}/v2/{repo}/blobs/{digest}", "application/octet-stream", timeout
    )
    if status != 200:
        raise ChartError(f"the registry answered HTTP {status} for blob {digest[:19]} of {repo}")
    if "sha256:" + hashlib.sha256(body).hexdigest() != digest:
        raise ChartError(f"blob {digest[:19]} of {repo} does not match its digest")
    return body


def config_digest(manifest, repo, ref):
    config = manifest.get("config")
    if not isinstance(config, dict) or not isinstance(config.get("digest"), str):
        raise ChartError(f"the manifest of {repo}:{ref} has no config")
    return config


def chart_config(registry, app, version, timeout=TIMEOUT):
    """The Helm config blob (Chart.yaml as JSON) of deploy/<app>:<version>, or None."""
    found = chart_with_digest(registry, app, version, timeout)
    return None if found is None else found[1]


def chart_with_digest(registry, app, version, timeout=TIMEOUT):
    """(manifest digest, Helm config blob) of deploy/<app>:<version>, or None."""
    check(app, APP, "app")
    check(version, RELEASE_VERSION, "version")
    repo = f"{DEPLOY_REPO}/{app}"
    found = manifest_with_digest(registry, repo, version, timeout)
    if found is None:
        return None
    digest, manifest = found
    config = config_digest(manifest, repo, version)
    if config.get("mediaType") != HELM_CONFIG_TYPE:
        raise ChartError(
            f"{repo}:{version} config media type is {config.get('mediaType')!r}, not {HELM_CONFIG_TYPE}"
        )
    parsed = parse_json(
        blob(registry, repo, config["digest"], timeout), f"the chart config of {repo}:{version}"
    )
    if parsed.get("name") != app or parsed.get("version") != version:
        raise ChartError(
            f"{repo}:{version} holds chart {parsed.get('name')!r} {parsed.get('version')!r}, "
            f"not {app!r} {version!r}"
        )
    return digest, parsed


def chart_annotations(config):
    annotations = config.get("annotations")
    return annotations if isinstance(annotations, dict) else {}


def chart_revision(registry, app, version):
    config = chart_config(registry, app, version)
    if config is None:
        return None
    revision = chart_annotations(config).get(REVISION_ANNOTATION)
    if not isinstance(revision, str) or not SHA40.fullmatch(revision):
        raise ChartError(
            f"{DEPLOY_REPO}/{app}:{version} has no 40-hex {REVISION_ANNOTATION} annotation"
        )
    return revision


def chart_images(registry, app, version):
    config = chart_config(registry, app, version)
    if config is None:
        return None
    text = chart_annotations(config).get(IMAGES_ANNOTATION)
    if not isinstance(text, str):
        raise ChartError(f"{DEPLOY_REPO}/{app}:{version} has no {IMAGES_ANNOTATION} annotation")
    return parse_image_refs(text)


def chart_release(registry, app, version, timeout=TIMEOUT):
    """What the gateway released as <version>: manifest digest, source revision and images.

    None when deploy/<app>:<version> is not in the registry. wac-cd's settings
    plan holds the gateway's status to it: the status's chart_digest must be
    this digest, and every running image one of these. copy is the copy
    revision the chart ships, as chart_copy_revision reports it.
    """
    found = chart_with_digest(registry, app, version, timeout)
    if found is None:
        return None
    digest, config = found
    annotations = chart_annotations(config)
    revision = annotations.get(REVISION_ANNOTATION)
    if not isinstance(revision, str) or not SHA40.fullmatch(revision):
        raise ChartError(f"{DEPLOY_REPO}/{app}:{version} has no 40-hex {REVISION_ANNOTATION} annotation")
    text = annotations.get(IMAGES_ANNOTATION)
    if not isinstance(text, str):
        raise ChartError(f"{DEPLOY_REPO}/{app}:{version} has no {IMAGES_ANNOTATION} annotation")
    return {
        "digest": digest,
        "revision": revision,
        "images": parse_image_refs(text),
        "copy": copy_of(annotations),
    }


def copy_of(annotations):
    """The copy revision a chart ships, as chart-copy-revision prints it: "none" or the decimal."""
    text = annotations.get(CONTRACT_REVISION_ANNOTATION)
    if text is None:
        return "none"
    return revision_annotation(revision_from_annotation(text))


def chart_copy_revision(registry, app, version):
    """deploy/<app>:<version>'s copy revision: "absent" (no chart), "none" (no copy) or the decimal.

    wac-cd's settings plan uses it to tell whether a version already ships the
    revision it was dispatched for.
    """
    config = chart_config(registry, app, version)
    if config is None:
        return "absent"
    return copy_of(chart_annotations(config))


def runnable_manifest(registry, name, manifest):
    """Follow an image index to its first real platform manifest."""
    for entry in manifest.get("manifests") or []:
        platform = entry.get("platform") or {}
        if platform.get("os") == "unknown" or platform.get("architecture") == "unknown":
            continue
        digest = check(entry.get("digest"), DIGEST, "index entry digest")
        inner = manifest_state(registry, name, digest)
        if inner is None:
            raise ChartError(f"{name} index entry {digest[:19]} is missing from the registry")
        return inner
    raise ChartError(f"{name} index has no runnable manifest")


def image_revision(registry, name, tag):
    """The revision label of <name>:<tag>, or None when the tag is absent."""
    check(name, IMAGE_NAME, "image name")
    check(tag, re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}"), "image tag")
    manifest = manifest_state(registry, name, tag)
    if manifest is None:
        return None
    if "manifests" in manifest:
        manifest = runnable_manifest(registry, name, manifest)
    config = config_digest(manifest, name, tag)
    parsed = parse_json(blob(registry, name, config["digest"]), f"the image config of {name}:{tag}")
    inner = parsed.get("config")
    labels = inner.get("Labels") if isinstance(inner, dict) else None
    revision = labels.get(REVISION_ANNOTATION) if isinstance(labels, dict) else None
    if not isinstance(revision, str) or not SHA40.fullmatch(revision):
        raise ChartError(f"{name}:{tag} has no 40-hex {REVISION_ANNOTATION} label")
    return revision


def load_profile(path):
    spec = importlib.util.spec_from_file_location(
        "wacd_profile", Path(__file__).resolve().with_name("wacd-profile.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        return module.load(path)
    except module.ProfileError as err:
        raise ChartError(f"profile: {err}") from err


def state_line(found, wanted, what):
    if found is None:
        return "state=absent"
    if found != wanted:
        raise ChartError(f"{what} is at revision {found}, not this run's {wanted}")
    return "state=present"


def parse_images_arg(text):
    try:
        images = json.loads(text)
    except ValueError as err:
        raise ChartError("--images is not valid JSON") from err
    if not isinstance(images, dict):
        raise ChartError("--images must be a JSON object keyed by image name")
    return images


def build_args(text):
    """Validate wac-cd's newline-separated KEY=VALUE build args.

    A trailing carriage return is dropped from each line (a CRLF caller
    string), blank lines are skipped, and every other line must be KEY=VALUE with an
    upper-case shell-style KEY. The value is passed through unchanged, so the
    lines returned are exactly what reaches `docker build --build-arg`.
    """
    accepted = []
    for number, line in enumerate(text.split("\n"), start=1):
        line = line.removesuffix("\r")
        if not line.strip():
            continue
        key, sep, _ = line.partition("=")
        if not sep or not BUILD_ARG_KEY.fullmatch(key):
            raise ChartError(
                f"build_args line {number} must be KEY=VALUE with KEY matching "
                f"^[A-Z_][A-Z0-9_]*$: {line[:80]!r}"
            )
        accepted.append(line)
    return accepted


def build_secrets(text):
    """Validate wac-cd's newline-separated KEY=VALUE build secrets.

    Blank lines are skipped and a trailing carriage return is dropped, as for
    build args. Every refusal names the line number, and the KEY only once the
    KEY is known to be a name, so no sentence can carry a value. An empty
    value is refused: a secret the caller never set reaches here as KEY=, and
    mounting it empty would build without it. A value is one line; the
    sentences for a line that is not KEY=VALUE, or whose KEY is not a name,
    say so, since that is what the second line of a multi-line value becomes.
    Returns (KEY, VALUE) pairs in the order given.
    """
    accepted, seen = [], {}
    for number, line in enumerate(text.split("\n"), start=1):
        line = line.removesuffix("\r")
        if not line.strip():
            continue
        key, sep, value = line.partition("=")
        if not sep:
            raise ChartError(f"build_secrets line {number} is not KEY=VALUE; a value must not span lines.")
        if not key:
            raise ChartError(f"build_secrets line {number} has an empty KEY.")
        if not BUILD_SECRET_KEY.fullmatch(key):
            raise ChartError(
                f"build_secrets line {number} has a KEY that does not match ^[A-Z][A-Z0-9_]*$; "
                "a value must not span lines."
            )
        if key in RESERVED_BUILD_SECRETS:
            raise ChartError(
                f"build_secrets line {number} names {key}, which {RESERVED_BUILD_SECRETS[key]}; remove the line."
            )
        if key in seen:
            raise ChartError(f"build_secrets line {number} repeats {key} from line {seen[key]}; give each KEY once.")
        if not value:
            raise ChartError(
                f"build_secrets line {number} gives {key} an empty value; set the secret it is read from, "
                "or remove the line."
            )
        seen[key] = number
        accepted.append((key, value))
    return accepted


def mask_command(value):
    """The ::add-mask:: workflow command for one value, escaped as the runner unescapes command data."""
    escaped = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::add-mask::{escaped}\n"


def write_build_secrets(text, directory):
    """Write each secret to <directory>/<lowercased KEY>, mode 0600, and return the mask commands.

    The whole set is validated before the first file is written. A value of
    only whitespace gets no mask: the runner refuses to mask one.
    """
    secrets = build_secrets(text)
    masks = []
    for key, value in secrets:
        path = os.path.join(directory, key.lower())
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as err:
            raise ChartError(f"build_secrets: cannot create the file for {key}: {err.strerror}") from err
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(value.encode("utf-8", "surrogateescape"))
        if value.strip():
            masks.append(mask_command(value))
    return "".join(masks)


def build_parser():
    parser = argparse.ArgumentParser(prog="wacd-chart.py")
    sub = parser.add_subparsers(dest="command", required=True)
    package = sub.add_parser("package")
    package.add_argument("--profile", required=True)
    package.add_argument("--version", required=True)
    package.add_argument("--source-sha", required=True)
    package.add_argument("--images", required=True)
    package.add_argument("--wac-app-tgz", required=True)
    package.add_argument("--out", required=True)
    package.add_argument("--ci", action="store_true")
    package.add_argument("--values-json")
    package.add_argument("--annotation", action="append", default=[])
    package.add_argument("--repository-id", required=True)
    for command in ("chart-revision", "chart-images", "chart-state", "chart-copy-revision"):
        one = sub.add_parser(command)
        one.add_argument("--registry", required=True)
        one.add_argument("--app", required=True)
        one.add_argument("--version", required=True)
        if command == "chart-state":
            one.add_argument("--source-sha", required=True)
    image = sub.add_parser("image-state")
    image.add_argument("--registry", required=True)
    image.add_argument("--name", required=True)
    image.add_argument("--tag", required=True)
    image.add_argument("--source-sha", required=True)
    ci = sub.add_parser("ci-images")
    ci.add_argument("--profile", required=True)
    args = sub.add_parser("build-args")
    args.add_argument("--text", required=True)
    secrets = sub.add_parser("build-secrets")
    secrets.add_argument("--dir", required=True)
    return parser


def run(args):
    if args.command == "package":
        profile = load_profile(args.profile)
        if args.values_json is not None:
            values_path = Path(args.values_json)
        else:
            values_path = Path(args.profile).parent.parent / profile["values_file"]
        chart_dir = write_chart(
            Path(args.out),
            profile,
            values_path,
            args.version,
            args.source_sha,
            parse_images_arg(args.images),
            Path(args.wac_app_tgz),
            ci=args.ci,
            values_json=args.values_json is not None,
            annotations=args.annotation,
            repository_id=args.repository_id,
        )
        return f"chart_dir={chart_dir}"
    if args.command == "build-args":
        return "".join(line + "\n" for line in build_args(args.text))
    if args.command == "build-secrets":
        return write_build_secrets(os.environ.get("BUILD_SECRETS", ""), args.dir)
    if args.command == "ci-images":
        compact = json.dumps(ci_images(load_profile(args.profile)), separators=(",", ":"))
        return f"images={compact}"
    if args.command == "chart-revision":
        revision = chart_revision(args.registry, args.app, args.version)
        if revision is None:
            raise ChartError(f"{DEPLOY_REPO}/{args.app}:{args.version} is not in the registry")
        return f"revision={revision}"
    if args.command == "chart-copy-revision":
        return "copy_revision=" + chart_copy_revision(args.registry, args.app, args.version)
    if args.command == "chart-images":
        images = chart_images(args.registry, args.app, args.version)
        if images is None:
            raise ChartError(f"{DEPLOY_REPO}/{args.app}:{args.version} is not in the registry")
        return "images=" + json.dumps(images, separators=(",", ":"), sort_keys=True)
    check(args.source_sha, SHA40, "--source-sha")
    if args.command == "chart-state":
        found = chart_revision(args.registry, args.app, args.version)
        return state_line(found, args.source_sha, f"{DEPLOY_REPO}/{args.app}:{args.version}")
    found = image_revision(args.registry, args.name, args.tag)
    return state_line(found, args.source_sha, f"{args.name}:{args.tag}")


def main(argv):
    args = build_parser().parse_args(argv[1:])
    try:
        line = run(args)
    except ChartError as err:
        print("wacd chart: " + " ".join(str(err).split()), file=sys.stderr)
        return 1
    print(line, end="" if args.command in ("build-args", "build-secrets") else "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
