"""The shared Renovate presets: first-party refs untouched, one monthly group, automerge only where asked, security at once."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[2]
FLEET = ROOT / 'renovate' / 'fleet.json'
AUTOMERGE = ROOT / 'renovate' / 'fleet-automerge.json'
PRESET = 'github>willfell/wac.lab.actions//renovate/fleet'
EMOJI = re.compile('[←-⯿\U0001f000-\U0001faff☀-➿]')


def load(path):
    return json.loads(path.read_text())


def flatten(config):
    if config.get('extends') == [PRESET]:
        base = flatten(load(FLEET))
        merged = {**base, **{k: v for k, v in config.items() if k != 'extends'}}
        merged['packageRules'] = base.get('packageRules', []) + config.get('packageRules', [])
        return merged
    return config


def matches(pattern, name):
    return re.fullmatch(re.escape(pattern).replace(r'\*', '.*'), name) is not None


def effective(config, name):
    merged = {k: v for k, v in config.items() if k != 'packageRules'}
    for rule in config.get('packageRules', []):
        if any(matches(p, name) for p in rule.get('matchPackageNames', [])):
            merged.update({k: v for k, v in rule.items() if not k.startswith('match')})
    return merged


class RenovatePreset(unittest.TestCase):
    def test_files_are_plain_json_without_comments_or_emoji(self):
        for path in (FLEET, AUTOMERGE):
            text = path.read_text()
            config = json.loads(text)
            self.assertNotIn('$comment', text, path.name)
            self.assertFalse(EMOJI.search(text), path.name)
            self.assertIn('$schema', config, path.name)

    def test_first_party_disabled(self):
        for config in (flatten(load(FLEET)), flatten(load(AUTOMERGE))):
            for name in ('willfell/wac.lab.actions', 'wacwini/wac.plugins', 'wacwini/anything', '@willfell/wac-ui'):
                self.assertIs(effective(config, name).get('enabled'), False, name)
            for name in ('actions/checkout', 'astral-sh/setup-uv', 'node'):
                self.assertIsNot(effective(config, name).get('enabled'), False, name)

    def test_grouped_monthly(self):
        config = flatten(load(FLEET))
        self.assertEqual(config['schedule'], ['* * 1 * *'])
        self.assertEqual(config['timezone'], 'UTC')
        self.assertIs(config['separateMajorMinor'], False)
        groups = {effective(config, n).get('groupName') for n in ('actions/checkout', 'node', 'lodash')}
        self.assertEqual(len(groups), 1)
        self.assertTrue(groups.pop())

    def test_automerge_only_in_automerge_preset(self):
        fleet = flatten(load(FLEET))
        self.assertFalse(fleet.get('automerge', False))
        for name in ('actions/checkout', 'node'):
            self.assertFalse(effective(fleet, name).get('automerge', False), name)
        raw = load(AUTOMERGE)
        self.assertEqual(raw['extends'], [PRESET])
        merged = flatten(raw)
        self.assertIs(merged['automerge'], True)
        self.assertIs(merged['platformAutomerge'], False)
        self.assertIs(effective(merged, 'actions/checkout').get('automerge'), True)

    def test_security_unscheduled(self):
        for config in (flatten(load(FLEET)), flatten(load(AUTOMERGE))):
            alerts = config['vulnerabilityAlerts']
            self.assertIs(alerts['enabled'], True)
            self.assertEqual(alerts['schedule'], ['at any time'])


if __name__ == '__main__':
    unittest.main()
