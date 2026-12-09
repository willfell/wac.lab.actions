"""Fail a change to a component that could break a consumer pinned at main.

Compares the components in the working tree with the same components at the merge base with --base.
A component is a reusable workflow (a workflow file with a workflow_call trigger, named by its file
name, so a .yml to .yaml rename is a removal) or a composite action (a top-level directory with an
action.yml). Inputs, secrets and outputs may only be added, a new input must be optional and an
input keeps its type. Each finding is printed on its own line; the exit code is 1 when
there is one.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    if os.environ.get("CHECK_COMPAT_REEXEC"):
        raise
    os.environ["CHECK_COMPAT_REEXEC"] = "1"
    os.execvp("uv", ["uv", "run", "--quiet", "--with", "pyyaml", "python", __file__, *sys.argv[1:]])

WORKFLOWS = ".github/workflows"


def run(root: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, env=env)
    if done.returncode != 0:
        raise SystemExit(f"check_compat: git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def interface(doc: object, kind: str) -> dict[str, dict[str, dict]] | None:
    if not isinstance(doc, dict):
        return None
    if kind == "workflow":
        on = doc.get(True, doc.get("on"))
        if not isinstance(on, dict) or "workflow_call" not in on:
            return None
        section = on["workflow_call"] or {}
        return {
            "input": dict(section.get("inputs") or {}),
            "secret": dict(section.get("secrets") or {}),
            "output": dict(section.get("outputs") or {}),
        }
    return {
        "input": dict(doc.get("inputs") or {}),
        "secret": {},
        "output": dict(doc.get("outputs") or {}),
    }


def is_required(spec: object) -> bool:
    if not isinstance(spec, dict):
        return False
    return bool(spec.get("required")) and "default" not in spec


def input_type(spec: object) -> str | None:
    if isinstance(spec, dict) and isinstance(spec.get("type"), str):
        return spec["type"]
    return None


def collect(read, paths: list[str]) -> dict[str, dict[str, dict[str, dict]]]:
    found: dict[str, dict[str, dict[str, dict]]] = {}
    for path in paths:
        parts = path.split("/")
        if path.startswith(WORKFLOWS + "/") and len(parts) == 3 and path.endswith((".yml", ".yaml")):
            name, kind = parts[2], "workflow"
        elif len(parts) == 2 and parts[1] == "action.yml":
            name, kind = parts[0] + "/", "action"
        else:
            continue
        shape = interface(yaml.safe_load(read(path)), kind)
        if shape is not None:
            found[name] = shape
    return found


def findings(before: dict, after: dict) -> list[str]:
    problems = []
    for name, old in sorted(before.items()):
        new = after.get(name)
        if new is None:
            problems.append(f"{name}: component removed or no longer callable")
            continue
        for kind in ("input", "secret", "output"):
            for item in sorted(set(old[kind]) - set(new[kind])):
                problems.append(f"{name}: {kind} {item} removed")
        for kind in ("input", "secret"):
            for item in sorted(new[kind]):
                if not is_required(new[kind][item]):
                    continue
                if item not in old[kind]:
                    problems.append(f"{name}: new {kind} {item} is required")
                elif not is_required(old[kind][item]):
                    problems.append(f"{name}: {kind} {item} made required")
        for item in sorted(set(old["input"]) & set(new["input"])):
            before_type = input_type(old["input"][item])
            after_type = input_type(new["input"][item])
            if before_type is not None and before_type != after_type:
                problems.append(f"{name}: input {item} type changed from {before_type} to {after_type}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="the ref the change merges into, such as origin/main")
    parser.add_argument("--root", default=".", help="the repository root")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    base = run(root, "merge-base", args.base, "HEAD").strip()
    old_paths = run(root, "ls-tree", "-r", "--name-only", base).split("\n")
    before = collect(lambda path: run(root, "show", f"{base}:{path}"), [p for p in old_paths if p])
    new_paths = [
        str(path.relative_to(root)) for path in [*(root / WORKFLOWS).glob("*.y*ml"), *root.glob("*/action.yml")]
    ]
    after = collect(lambda path: (root / path).read_text(), new_paths)
    problems = findings(before, after)
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
