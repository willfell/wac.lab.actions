#!/usr/bin/env python3
"""Fail unless every job in a workflow's `needs` context succeeded or was skipped.

Reads RESULTS, the JSON that `toJSON(needs)` writes. Empty, unparseable or
job-less input fails, so a gate that aggregates nothing cannot pass.
"""

from __future__ import annotations

import json
import os
import sys

PASSING = {'success', 'skipped'}


def fail(message: str) -> int:
    print(f'::error::required: {message}', file=sys.stderr)
    return 1


def main() -> int:
    raw = os.environ.get('RESULTS', '')
    if not raw.strip():
        return fail('results is empty; pass ${{ toJSON(needs) }}')
    try:
        needs = json.loads(raw)
    except json.JSONDecodeError as error:
        return fail(f'results is not JSON: {error}')
    if not isinstance(needs, dict):
        return fail('results is not a JSON object; pass ${{ toJSON(needs) }}')
    if not needs:
        return fail('results names no jobs, so there is nothing to require')
    failed = []
    for name, job in sorted(needs.items()):
        result = job.get('result') if isinstance(job, dict) else None
        if not isinstance(result, str):
            return fail(f'job {name} has no result; pass ${{ toJSON(needs) }}')
        if result not in PASSING:
            failed.append(f'{name} ({result})')
    if failed:
        return fail('did not pass: ' + ', '.join(failed))
    print(f'required: {len(needs)} jobs passed or were skipped')
    return 0


if __name__ == '__main__':
    sys.exit(main())
